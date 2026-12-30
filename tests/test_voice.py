"""Voice checks. Set REPAIRDESK_VOICE_TEST=1 on Windows to also run the real Whisper model."""
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from repairdesk_app import voice
from repairdesk_app.mobile import app_for
from tests.test_mobile import card_path

voice.load_libraries()
HAS_AV = importlib.util.find_spec("av") is not None


def recording(seconds, rate=8000):
    data = io.BytesIO()
    with wave.open(data, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"\x00\x10" * int(seconds * rate))
    return data.getvalue()


class VoiceIntakeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = str(Path(folder.name) / "test.sqlite")
        self.voice = mock.Mock(return_value=("नळ गळत आहे", "The tap is leaking", "mr"))
        self.app = app_for(self.database, ["B-204"], "https://desk.test", self.voice)
        self.app.logger.disabled = True
        self.client = self.app.test_client()
        self.card = card_path(self.database, "B-204")

    def record(self, data=b"sound", language="mr"):
        response = self.client.post(self.card + "/transcribe",
                                    data={"audio": (io.BytesIO(data), "recording"), "language": language})
        return response.status_code, response.get_json()

    def test_spoken_report_becomes_a_ticket(self):
        status, heard = self.record()
        self.assertEqual((status, heard["original"], heard["text"]), (200, "नळ गळत आहे", "The tap is leaking"))
        self.voice.assert_called_once_with(b"sound", "mr")
        form = self.client.get(self.card).get_data(as_text=True)
        token = re.search(r'name=token value="([^"]+)"', form)[1]
        sent = self.client.post(self.card, data={"token": token, "trade": "Plumbing", "details": heard["text"]},
                                follow_redirects=True)
        self.assertIn("Request received", sent.get_data(as_text=True))
        self.assertIn("The tap is leaking", self.client.get(self.card).get_data(as_text=True))

    def test_bad_requests_never_reach_the_model(self):
        self.assertEqual(self.record(b"")[0], 400)
        self.assertEqual(self.record(language="xx")[0], 400)
        self.assertEqual(self.client.post(self.card + "/transcribe").status_code, 400)
        self.voice.assert_not_called()

    def test_problems_are_explained(self):
        for outcome, status, message in (
                (voice.VoiceError("The recording is empty."), 400, "empty"),
                (RuntimeError("private detail"), 503, "unavailable"),
                ([("", "", "en")], 400, "No speech"),
                ([("x", "y" * 701, "mr")], 400, "too long")):
            with self.subTest(message):
                self.voice.side_effect = outcome
                code, answer = self.record()
                self.assertEqual(code, status)
                self.assertIn(message, answer["error"])


class WhisperTest(unittest.TestCase):
    def listen(self, spoken, language):
        engine = voice.Whisper()
        engine.model = mock.Mock()
        engine.model.transcribe.side_effect = lambda audio, task, **options: (
            [SimpleNamespace(text=f" {task} "), SimpleNamespace(text=" done")], SimpleNamespace(language=spoken))
        with mock.patch.object(voice, "decode", return_value="audio"):
            result = engine(b"sound", language)
        return result, [(call.kwargs["task"], call.kwargs["language"]) for call in engine.model.transcribe.call_args_list]

    def test_other_languages_are_translated(self):
        self.assertEqual(self.listen("mr", "auto"),
                         (("transcribe done", "translate done", "mr"), [("transcribe", None), ("translate", "mr")]))

    def test_english_is_not_translated(self):
        self.assertEqual(self.listen("en", "en"), (("transcribe done", "transcribe done", "en"), [("transcribe", "en")]))

    def test_unknown_formats_are_rejected(self):
        for data in (b"", b"not audio", b"#EXTM3U\nhttp://192.168.1.1/"):
            with self.assertRaises(voice.VoiceError):
                voice.decode(data)

    @unittest.skipUnless(HAS_AV, "speech dependencies are not installed")
    def test_decoding_is_bounded(self):
        self.assertAlmostEqual(len(voice.decode(recording(2))) / voice.RATE, 2, places=1)
        for data, message in ((recording(voice.MAX_SECONDS + 5), "too long"), (recording(0), "empty"),
                              (b"\x1aE\xdf\xa3" + b"broken" * 20, "could not be read")):
            with self.subTest(message), self.assertRaisesRegex(voice.VoiceError, message):
                voice.decode(data)


@unittest.skipUnless(os.name == "nt" and os.getenv("REPAIRDESK_VOICE_TEST"), "set REPAIRDESK_VOICE_TEST=1 on Windows to run")
class RealModelTest(unittest.TestCase):
    def test_spoken_english_is_understood(self):
        with tempfile.TemporaryDirectory() as folder:
            sound = Path(folder) / "report.wav"
            script = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                      "$s.SetOutputToWaveFile($env:REPORT_WAV); $s.Speak('The kitchen tap is leaking.'); $s.Dispose()")
            subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=True, timeout=60,
                           env={**os.environ, "REPORT_WAV": str(sound)})
            original, text, spoken = voice.Whisper()(sound.read_bytes(), "en")
        self.assertEqual(spoken, "en")
        self.assertRegex(text.lower(), r"kitchen tap.*leaking")
