import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from repairdesk_app.coordinator import change_status
from repairdesk_app.mobile import app_for


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = str(Path(folder.name) / "test.sqlite")
        self.client = app_for(self.database, ["B-204"], "https://desk.test").test_client()
        form = self.client.get("/room/B-204").get_data(as_text=True)
        token = re.search(r'name=token value="([^"]+)"', form)[1]
        response = self.client.post("/room/B-204", data={"token": token, "trade": "Plumbing", "details": "Tap leaking"})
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
