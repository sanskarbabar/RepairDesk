import hashlib
import hmac
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from repairdesk_app.coordinator import change_status, register_resident
from repairdesk_app.mobile import app_for


def card_path(database, room):
    with closing(sqlite3.connect(database)) as db:
        secret = db.execute("SELECT value FROM intake_settings WHERE key='card_secret'").fetchone()[0]
    return f"/room/{room}/" + hmac.new(secret.encode(), room.encode(), hashlib.sha256).hexdigest()[:32]


class CardAccessTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = str(Path(folder.name) / "test.sqlite")
        self.client = app_for(self.database, ["A-101", "B-204"], "https://desk.test").test_client()
        self.form = {"token": "A" * 43, "trade": "Plumbing", "details": "Tap leaking"}

    def reports(self):
        with closing(sqlite3.connect(self.database)) as db:
            return db.execute("SELECT count(*) FROM reports").fetchone()[0]

    def test_knowing_the_flat_number_is_not_enough(self):
        other_flat = card_path(self.database, "A-101").replace("A-101", "B-204")
        for path, status in (("/room/B-204", 403), ("/room/B-204/" + "0" * 32, 404), (other_flat, 404), ("/resident/guess", 404)):
            with self.subTest(path):
                self.assertEqual(self.client.get(path).status_code, status)
                self.assertEqual(self.client.post(path, data=self.form).status_code, status)
        self.assertEqual(self.reports(), 0)

    def test_voice_needs_a_card(self):
        for path in ("/transcribe", "/room/B-204/" + "0" * 32 + "/transcribe", "/resident/guess/transcribe"):
            self.assertEqual(self.client.post(path).status_code, 404)

    def test_card_works_and_survives_restart(self):
        path = card_path(self.database, "B-204")
        again = app_for(self.database, ["B-204"], "https://desk.test").test_client()
        self.assertEqual(again.get(path).status_code, 200)
        self.assertEqual(again.post(path, data=self.form).status_code, 303)
        self.assertEqual(self.reports(), 1)

    def test_cards_are_only_shown_on_the_laptop(self):
        for path in ("/cards", "/qr/B-204"):
            with self.subTest(path):
                self.assertEqual(self.client.get(path).status_code, 200)
                self.assertEqual(self.client.get(path, environ_base={"REMOTE_ADDR": "192.168.1.9"}).status_code, 403)
                self.assertEqual(self.client.get(path, headers={"Host": "desk.example.com"}).status_code, 403)

    def test_cards_page_shows_every_flat_in_a_large_building(self):
        flats = [f"A-{number}" for number in range(101, 251)]
        client = app_for(self.database, flats, "https://desk.test").test_client()
        page = client.get("/cards").get_data(as_text=True)
        images = re.findall(r'src="(/qr/[^"]+)"', page)
        self.assertEqual(images, [f"/qr/{flat}" for flat in flats])
        self.assertEqual({client.get(image).status_code for image in images}, {200})

    def test_personal_card_links_the_resident(self):
        with closing(sqlite3.connect(self.database)) as db:
            _, card = register_resident(db, "Maya", "B-204")
        self.assertEqual(self.client.post("/resident/" + card, data=self.form).status_code, 303)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT name,room FROM report_residents").fetchall(), [("Maya", "B-204")])


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = str(Path(folder.name) / "test.sqlite")
        self.client = app_for(self.database, ["B-204"], "https://desk.test").test_client()
        self.card = card_path(self.database, "B-204")
        form = self.client.get(self.card).get_data(as_text=True)
        token = re.search(r'name=token value="([^"]+)"', form)[1]
        response = self.client.post(self.card, data={"token": token, "trade": "Plumbing", "details": "Tap leaking"})
        self.assertEqual(response.status_code, 303)
        self.ticket = response.headers["Location"]

    def set_status(self, status):
        with closing(sqlite3.connect(self.database)) as db:
            change_status(db, [1], status)

    def history(self):
        with closing(sqlite3.connect(self.database)) as db:
            return [row[0] for row in db.execute("SELECT status FROM status_history ORDER BY rowid")]

    def page(self):
        return self.client.get(self.ticket).get_data(as_text=True)

    def test_heading_follows_status(self):
        headings = {"Open": "We've got it.", "In progress": "We're on it.", "Resolved": "All fixed."}
        for status, heading in headings.items():
            with self.subTest(status):
                if status != "Open":
                    self.set_status(status)
                page = self.page().replace("&#39;", "'")
                self.assertEqual([text for text in headings.values() if text in page], [heading])
                self.assertEqual("Reopen this request" in page, status == "Resolved")

    def test_resident_reopens_resolved_ticket_once(self):
        self.set_status("Resolved")
        for _ in range(2):
            response = self.client.post(self.ticket + "/reopen")
            self.assertEqual((response.status_code, response.headers["Location"]), (303, self.ticket))
        self.assertEqual(self.history(), ["Open", "Resolved", "Open"])

    def test_reopen_leaves_active_ticket_alone(self):
        self.set_status("In progress")
        self.client.post(self.ticket + "/reopen")
        self.assertEqual(self.history(), ["Open", "In progress"])

    def test_reopen_needs_a_valid_link(self):
        self.set_status("Resolved")
        self.assertEqual(self.client.post("/ticket/unknown/reopen").status_code, 404)
        self.assertEqual(self.client.get(self.ticket + "/reopen").status_code, 405)
        self.assertEqual(self.history(), ["Open", "Resolved"])
