import sqlite3
import unittest

from repairdesk_app.coordinator import change_status, classify, incidents, ingest, init_db, needs_attention


class UrgencyTest(unittest.TestCase):
    def test_emergencies_are_flagged(self):
        for report in (
                "There is a fire in the kitchen", "Gas smell in kitchen", "I can smell gas", "The gas pipe is leaking gas",
                "I got an electric shock", "Sparks from the socket", "The socket is sparking", "Bathroom flooded",
                "Water is flooding the hall", "Burning smell from the switchboard", "Someone is inside the stuck lift",
                "My father is stuck in the lift", "The lift is stuck with someone inside",
                "No power and smoke in the corridor", "No water, smoke from the pump", "No smoke but the socket is sparking",
                "No fire extinguisher here and the kitchen is on fire", "Smoke that will not stop"):
            with self.subTest(report):
                self.assertTrue(needs_attention(report))

    def test_routine_reports_are_not_flagged(self):
        for report in (
                "No smoke, just a dripping tap", "There is no fire or smoke, only a broken bulb", "No gas leak",
                "The hall is not flooding any more, please check the drain", "Nobody is trapped, but the lift is broken",
                "Fire extinguisher needs a refill", "The flood light is broken", "The gas stove knob is loose",
                "The lift is stuck on the ground floor", "Bathroom tap is dripping"):
            with self.subTest(report):
                self.assertFalse(needs_attention(report))


class TradeTest(unittest.TestCase):
    def test_reports_are_sorted(self):
        for report, trade in (
                ("No electricity since morning", "Electrical"), ("Electricity is gone", "Electrical"),
                ("The fan has stopped", "Electrical"), ("Toilet blocked", "Plumbing"), ("Kitchen sink is clogged", "Plumbing"),
                ("Both taps are loose", "Plumbing"), ("Bathroom flooded", "Plumbing"),
                ("Toilet light flickers", "Electrical"), ("Electric geyser is leaking", "Plumbing"),
                ("The lift is stuck", "Lift service"),
                ("The tap leaks near the light switch", "Review"), ("Front door is jammed", "Review")):
            with self.subTest(report):
                self.assertEqual(classify(report, None), trade)

    def test_electricity_outage_is_shared(self):
        rows = [(1, "B-201", "Electrical", "Open", "No electricity since morning"),
                (2, "B-305", "Electrical", "Open", "Power cut again")]
        self.assertEqual(list(incidents(rows)), [("B", "Power outage")])


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        init_db(self.db)
        ingest(self.db, "B-204: Tap dripping\nA-101: Lift stuck")

    def statuses(self):
        return [row[0] for row in self.db.execute("SELECT status FROM reports ORDER BY id")]

    def test_reopen_only_affects_resolved_tickets(self):
        change_status(self.db, [1], "Resolved")
        change_status(self.db, [2], "In progress")
        change_status(self.db, [1], "In progress")
        self.assertEqual(self.statuses(), ["Resolved", "In progress"])
        change_status(self.db, ["1", "2"], "Open")
        self.assertEqual(self.statuses(), ["Open", "In progress"])
        history = self.db.execute("SELECT status FROM status_history WHERE report_id=1 ORDER BY rowid").fetchall()
        self.assertEqual(history, [("Open",), ("Resolved",), ("Open",)])
