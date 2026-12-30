"""Drive the real coordinator window, with file dialogs answered by the test."""
import re
import sqlite3
import tempfile
import tkinter as tk
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

from PIL import Image

from repairdesk_app.coordinator import build_window, ingest
from repairdesk_app.mobile import app_for
from tests.test_mobile import card_path


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class CoordinatorWindowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.database = str(self.folder / "test.sqlite")
        self.phone = app_for(self.database, ["A-101", "B-204"], "https://desk.test").test_client()
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"no display: {error}")
        self.addCleanup(self.root.destroy)
        build_window(self.root, self.db)
        self.queue = next(w for w in widgets(self.root) if w.winfo_class() == "Treeview")

    def button(self, text):
        return next(w for w in widgets(self.root)
                    if w.winfo_class() in ("TButton", "TRadiobutton") and w.cget("text") == text)

    def click(self, text):
        self.assertFalse(self.button(text).instate(["disabled"]), f"{text} is disabled")
        self.button(text).invoke()
        self.root.update()

    def select(self, *tickets):
        self.queue.selection_set([str(ticket) for ticket in tickets])
        self.root.update()

    def rows(self):
        return [self.queue.set(item) for group in self.queue.get_children() for item in self.queue.get_children(group)]

    def tickets(self):
        return [row["Ticket"] for row in self.rows()]

    def report(self, path, details, photo=None):
        form = self.phone.get(path + "?new=1").get_data(as_text=True)
        data = {"token": re.search(r'name=token value="([^"]+)"', form)[1], "trade": "Plumbing", "details": details}
        if photo:
            data["photo"] = (BytesIO(photo), "tap.png")
        response = self.phone.post(path, data=data)
        self.assertEqual(response.status_code, 303)
        return response.headers["Location"]

    def test_repair_from_phone_to_resolved_and_back(self):
        ticket = self.report(card_path(self.database, "B-204"), "Tap leaking")

        def resident_sees(text):
            self.assertIn(text, self.phone.get(ticket).get_data(as_text=True).replace("&#39;", "'"))

        self.assertEqual(self.tickets(), [])
        self.click("↻  Refresh")
        self.assertEqual(self.tickets(), ["#1"])
        resident_sees("We've got it.")
        self.select(1)
        self.click("Start work")
        self.assertEqual(self.tickets(), [], "the New tab no longer lists it")
        resident_sees("We're on it.")
        self.click("In progress")
        self.select(1)
        self.click("Mark resolved")
        resident_sees("All fixed.")
        self.phone.post(ticket + "/reopen")
        self.click("New")
        self.assertEqual(self.tickets(), ["#1"])

    def test_buttons_follow_the_selection(self):
        ingest(self.db, "B-204: Tap dripping\nA-101: Light flickers")
        self.db.execute("UPDATE reports SET status='Resolved' WHERE id=1")
        self.db.commit()
        self.click("All")

        def enabled():
            return [name for name in ("Start work", "Mark resolved", "Reopen", "Save photo")
                    if not self.button(name).instate(["disabled"])]

        self.assertEqual(enabled(), [])
        self.select(2)
        self.assertEqual(enabled(), ["Start work", "Mark resolved", "Save photo"])
        self.select(1)
        self.assertEqual(enabled(), ["Reopen", "Save photo"])
        self.click("Reopen")
        self.assertEqual([row["Status"] for row in self.rows()], ["Open", "Open"])

    def test_urgent_and_shared_issues_come_first(self):
        ingest(self.db, "C-301: Tap dripping\nB-201: No water today\nB-305: Water is off\nA-101: Gas smell in kitchen")
        self.click("↻  Refresh")
        self.assertEqual([row["Attention"] for row in self.rows()], ["Check first", "Shared issue?", "Shared issue?", "Routine"])
        self.assertEqual(self.rows()[0]["Unit"], "A-101")
        chooser = next(w for w in widgets(self.root) if w.winfo_class() == "TCombobox")
        chooser.set("Block B / Water supply outage / 2 flats")
        chooser.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual({row["Unit"] for row in self.rows()}, {"B-201", "B-305"})

    def test_photo_and_handoff_are_saved(self):
        image = BytesIO()
        Image.new("RGB", (4, 4), "blue").save(image, "PNG")
        self.report(card_path(self.database, "B-204"), "Tap leaking", image.getvalue())
        self.click("↻  Refresh")
        self.select(1)
        photo, handoff = self.folder / "photo.png", self.folder / "handoff.txt"
        with mock.patch("tkinter.filedialog.asksaveasfilename", side_effect=[str(photo), str(handoff)]):
            self.click("Save photo")
            self.click("Export technician handoff")
        self.assertEqual(photo.read_bytes(), image.getvalue())
        self.assertIn("#1 | B-204 | Plumbing | Open\nTap leaking", handoff.read_text(encoding="utf-8"))

    def test_reports_can_be_pasted(self):
        self.click("＋  Add reports")
        next(w for w in widgets(self.root) if w.winfo_class() == "Text").insert("end", "B-204: Toilet blocked\nA-101: Lift is stuck")
        self.click("Add reports")
        self.assertEqual({(row["Unit"], row["Trade"]) for row in self.rows()}, {("B-204", "Plumbing"), ("A-101", "Lift service")})

    def test_registered_resident_card_reaches_the_queue(self):
        self.click("Add resident")
        name, room = [w for w in widgets(self.root) if w.winfo_class() == "TEntry"]
        name.insert(0, "Maya Joshi")
        room.insert(0, "b204")
        pdf = self.folder / "card.pdf"
        with mock.patch("tkinter.filedialog.asksaveasfilename", return_value=str(pdf)), \
                mock.patch("tkinter.messagebox.showinfo"):
            self.click("Save resident and generate QR")
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        card = self.db.execute("SELECT card FROM resident_cards").fetchone()[0]
        self.report("/resident/" + card, "Tap leaking")
        self.click("↻  Refresh")
        self.assertEqual([(row["Resident"], row["Unit"]) for row in self.rows()], [("Maya Joshi", "B-204")])


if __name__ == "__main__":
    unittest.main()
