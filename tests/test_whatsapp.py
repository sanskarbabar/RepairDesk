import sqlite3
import unittest

from repairdesk_app.whatsapp import handle, setup


class ResidentIntakeTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        setup(self.db)
        self.replies = []

    def deliver(self, mid, kind, content, sender="resident", send=None):
        handle(self.db, {"id": str(mid), "from": sender, "type": kind, kind: content},
               ["B-204"], send or self.replies.append, lambda _: ("image/jpeg", b"photo fixture"))

    def choose(self, mid, choice, send=None):
        self.deliver(mid, "interactive", {"list_reply": {"id": choice}}, send=send)

    def test_submission_survives_reply_failure(self):
        self.deliver(1, "image", {"id": "123"})
        self.choose(2, "B-204")
        self.choose(3, "Plumbing")
        self.deliver(4, "text", {"body": "Bathroom tap leaking"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM reports").fetchone()[0], 0)
        def offline(_):
            raise OSError("offline")
        with self.assertRaises(OSError):
            self.choose(5, "Submit", offline)
        self.choose(5, "Submit")
        self.choose(5, "Submit")
        self.assertEqual(len(self.replies), 5)
        self.assertIn("#1", self.replies[-1]["text"]["body"])
        self.assertEqual(self.db.execute("SELECT unit,trade,photo FROM reports JOIN attachments "
                                         "ON reports.id=attachments.report_id").fetchall(),
                         [("B-204", "Plumbing", b"photo fixture")])
        self.assertEqual(self.db.execute("SELECT count(*) FROM draft_photos").fetchone()[0], 0)

    def test_cancel_is_scoped_to_resident(self):
        self.deliver(1, "image", {"id": "123"})
        self.deliver(2, "image", {"id": "456"}, sender="neighbor")
        self.deliver(3, "text", {"body": "Cancel"})
        self.assertEqual(self.db.execute("SELECT sender FROM draft_photos").fetchall(), [("neighbor",)])

    def test_private_timeline_and_reopen(self):
        self.deliver(1, "image", {"id": "123"})
        self.choose(2, "B-204")
        self.choose(3, "Plumbing")
        self.deliver(4, "text", {"body": "Leaking tap"})
        self.choose(5, "Submit")
        for status in ("In progress", "Resolved"):
            self.db.execute("UPDATE reports SET status=? WHERE id=1", (status,))
        self.db.commit()
        self.deliver(6, "text", {"body": "Status #1"})
        self.assertIn("UTC · In progress", self.replies[-1]["text"]["body"])
        self.deliver(7, "text", {"body": "Reopen #1"}, sender="neighbor")
        self.assertEqual(self.db.execute("SELECT status FROM reports").fetchone()[0], "Resolved")
        self.deliver(8, "text", {"body": "Reopen #1"})
        self.deliver(8, "text", {"body": "Reopen #1"})
        self.deliver(9, "text", {"body": "Tickets"})
        self.assertIn("#1 · B-204 · Open", self.replies[-1]["text"]["body"])
        self.assertEqual(self.db.execute("SELECT status FROM status_history ORDER BY rowid").fetchall(),
                         [("Open",), ("In progress",), ("Resolved",), ("Open",)])
