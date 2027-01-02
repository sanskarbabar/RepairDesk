import http.client
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from io import BytesIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest import mock

from repairdesk_app import mobile, server
from repairdesk_app.limits import RateLimiter, Slots
from tests.test_mobile import card_path


class LimiterTest(unittest.TestCase):
    def test_window_slides_per_key(self):
        now = [0]
        limiter = RateLimiter(2, 60, clock=lambda: now[0])
        self.assertEqual([limiter.allow("a") for _ in range(3)], [True, True, False])
        self.assertTrue(limiter.allow("b"))
        now[0] = 60
        self.assertTrue(limiter.allow("a"))

    def test_slots_are_shared_fairly_and_released(self):
        slots = Slots(2)
        with slots.take("a") as first, slots.take("a") as repeat, slots.take("b") as second, slots.take("c") as third:
            self.assertEqual((first, repeat, second, third), (True, False, True, False))
        with self.assertRaises(RuntimeError), slots.take("a"):
            raise RuntimeError
        with slots.take("a") as free:
            self.assertTrue(free)


class IntakeLimitTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = str(Path(folder.name) / "test.sqlite")

    def app(self, voice=None):
        return mobile.app_for(self.database, ["A-101", "B-204", "C-301", "D-401"], "https://desk.test", voice)

    def report(self, client, room, number):
        return client.post(card_path(self.database, room), data={
            "token": f"{number:043d}", "trade": "Plumbing", "details": "Tap leaking"}).status_code

    def record(self, client, room):
        return client.post(card_path(self.database, room) + "/transcribe", data={"audio": (BytesIO(b"sound"), "recording")})

    def test_one_flat_cannot_flood_the_queue(self):
        client = self.app().test_client()
        for number in range(mobile.REPORTS_PER_DAY):
            self.assertEqual(self.report(client, "B-204", number), 303)
        self.assertEqual(self.report(client, "B-204", 99), 429)
        self.assertEqual(self.report(client, "B-204", 0), 303, "a retried request still reaches its ticket")
        self.assertEqual(self.report(client, "A-101", 100), 303, "other flats are not affected")

    def test_one_device_cannot_flood_requests(self):
        client = self.app().test_client()
        codes = [client.get("/room/B-204").status_code for _ in range(mobile.REQUESTS_PER_MINUTE + 1)]
        self.assertEqual(codes[-2:], [403, 429])
        other = client.get("/room/B-204", environ_base={"REMOTE_ADDR": "192.168.1.9"})
        self.assertEqual(other.status_code, 403)

    def test_recordings_per_card_are_limited(self):
        client = self.app(lambda data, language: ("tap", "tap", "en")).test_client()
        codes = [self.record(client, "B-204").status_code for _ in range(mobile.RECORDINGS_PER_10_MINUTES + 1)]
        self.assertEqual(codes, [200] * mobile.RECORDINGS_PER_10_MINUTES + [429])
        self.assertEqual(self.record(client, "A-101").status_code, 200)

    def test_voice_queue_is_bounded(self):
        started, release = threading.Semaphore(0), threading.Event()
        self.addCleanup(release.set)

        def slow(data, language):
            started.release()
            release.wait(10)
            return "tap", "tap", "en"

        app = self.app(slow)
        results = []
        threads = [threading.Thread(target=lambda room=room: results.append(self.record(app.test_client(), room).status_code))
                   for room in ("A-101", "B-204", "C-301")]
        for thread in threads:
            thread.start()
        for _ in threads:
            self.assertTrue(started.acquire(timeout=10))
        busy = self.record(app.test_client(), "D-401")
        self.assertEqual(busy.status_code, 503)
        self.assertIn("busy", busy.get_json()["error"])
        release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(results, [200, 200, 200])


class HttpsServerTest(unittest.TestCase):
    """Run the real HTTPS server and open silent connections to it."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.dict(os.environ, LOCALAPPDATA=folder.name):
            _, chain, key = server.credentials(IPv4Address("127.0.0.1"))
        app = mobile.app_for(str(Path(folder.name) / "test.sqlite"), ["B-204"], "https://desk.test")
        self.server = server.https_server(("127.0.0.1", 0), app, chain, key)
        self.errors = []
        self.server.error_log = lambda message='', *args, **kwargs: self.errors.append(message)
        self.server.prepare()
        thread = threading.Thread(target=self.server.serve)
        thread.start()
        self.addCleanup(thread.join, 20)
        self.addCleanup(self.server.stop)
        self.port = self.server.bind_addr[1]

    def get(self, path="/room/B-204"):
        context = ssl._create_unverified_context()
        connection = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=5, context=context)
        self.addCleanup(connection.close)
        connection.request("GET", path)
        return connection.getresponse().status

    def silent(self, count):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for _ in range(count):
            stack.enter_context(socket.create_connection(("127.0.0.1", self.port)))
        time.sleep(0.5)

    def test_silent_client_does_not_block_others(self):
        self.silent(3)
        start = time.monotonic()
        self.assertEqual(self.get(), 403)
        self.assertLess(time.monotonic() - start, 3)

    def test_phones_that_reject_the_certificate_do_no_harm(self):
        workers = list(self.server.requests._threads)
        for _ in range(server.WORKERS * 2):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
                with self.assertRaises(ssl.SSLCertVerificationError):
                    ssl.create_default_context().wrap_socket(raw, server_hostname="127.0.0.1")
        time.sleep(0.5)
        self.assertEqual(self.get(), 403)
        self.assertEqual([worker.is_alive() for worker in workers], [True] * server.WORKERS)
        self.assertEqual(self.errors, [])

    def test_one_device_cannot_hold_every_worker(self):
        # Loopback is normally exempt, so report the silent connections as another device.
        original = server.FairConnection.communicate

        def as_phone(connection):
            connection.remote_addr = "192.168.1.9" if flooding else "127.0.0.1"
            return original(connection)

        flooding = True
        with mock.patch.object(server.FairConnection, "communicate", as_phone):
            self.silent(server.WORKERS * 2)
            flooding = False
            start = time.monotonic()
            self.assertEqual(self.get("/cards"), 200)
            self.assertLess(time.monotonic() - start, 3)
