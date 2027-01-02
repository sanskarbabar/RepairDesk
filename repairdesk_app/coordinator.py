"""RepairDesk — a local maintenance intake desk for apartment managers."""

import argparse
import hashlib
import json
import re
import secrets
import sqlite3
from collections import defaultdict
from pathlib import Path
from urllib.request import Request, urlopen


SAMPLE = """Flat B-204: The bathroom tap has been dripping since Monday.
B-204: Following up on the dripping bathroom tap.
A-102: The lift is stuck on the ground floor.
C-301: Corridor light flickers outside our door."""

OUTAGE_SAMPLE = """B-201: No water in the kitchen this morning.
B-305: Water supply is off again.
B-402: Paani nahi aa raha since breakfast.
A-101: The lift is stuck with someone inside."""

# Each pattern describes a symptom, so a dripping tap and a supply outage
# in the same block do not become one incident.
SIGNALS = (
    ("Water supply outage", "Plumbing", r"\b(no water|water (?:supply )?(?:is )?(?:off|out)|paani nahi|pani nahi)\b"),
    ("Power outage", "Electrical", r"\b(no power|power (?:cut|outage|is out)|no electricity|electricity (?:is )?(?:off|out|gone)|bijli nahi)\b"),
    ("Lift unavailable", "Lift service", r"\b(?:lift|elevator)\b.{0,40}\b(?:stuck|broken|not working)\b"),
)


def symptom(report):
    return next(((label, trade) for label, trade, pattern in SIGNALS
                 if re.search(pattern, report, re.I)), (None, None))


def incidents(rows):
    groups = defaultdict(list)
    for key, unit, trade, status, report in rows:
        label, _ = symptom(report)
        if status != "Resolved" and label and unit != "Unknown":
            groups[(unit.split("-")[0], label)].append((key, unit, report))
    return {group: items for group, items in groups.items()
            if len({unit for _, unit, _ in items}) >= 2}


# When wording is ambiguous, prefer flagging a routine report over missing an emergency.
HAZARD = (r"\b(?:trapped|someone (?:is )?(?:stuck )?inside|stuck in(?:side)? (?:the )?(?:lift|elevator)"
          r"|spark(?:s|ed|ing)?|smok(?:e|ing|y)|burning|burnt smell"
          r"|fires?(?! (?:extinguisher|exit|door|drill|escape))"
          r"|flood(?:s|ed|ing)?(?! ?lights?)"
          r"|gas (?:\w+ )?(?:smell\w*|leak\w*)|(?:smell\w*|leak\w*) (?:of |like )?(?:\w+ )?gas"
          r"|shocks?|electrocut\w+|short[- ]circuit\w*)\b")
# Only a negation directly before the hazard counts, so "no power and smoke" stays urgent.
NO_HAZARD = (r"\b(?:no|not|without|isn['’]t|(?:nobody|no one)(?: is)?) (?:(?:any|visible|signs? of) )*"
             + HAZARD + r"(?: (?:or|nor) (?:any )?" + HAZARD + r")*")


def needs_attention(report):
    text = re.sub(NO_HAZARD, " ", " ".join(report.split()), flags=re.I)
    return bool(re.search(HAZARD, text, re.I))


def work_order(rows):
    lines = ["RepairDesk | Technician handoff", ""]
    for (block, label), items in incidents(rows).items():
        units = sorted({unit for _, unit, _ in items})
        lines.append(f"Possible shared issue: Block {block} / {label} / {', '.join(units)}")
    for key, unit, trade, status, report in rows:
        attention = " | Check first" if needs_attention(report) and status != "Resolved" else ""
        lines.extend(["", f"#{key} | {unit} | {trade} | {status}{attention}", report])
    return "\n".join(lines)

TRADES = {
    "Plumbing": r"\b(tap|leak\w*|pipe|drain|water|flush)\b",
    "Electrical": r"\b(light\w*|power|socket|wir\w*|spark\w*)\b",
    "Lift service": r"\b(lift|elevator)\b",
}
# Weaker clues, used only when nothing above matches: "toilet light flickers" stays electrical.
TRADE_HINTS = {
    "Plumbing": r"\b(taps|pipes|drains|toilets?|sinks?|(?:wash)?basins?|showers?|flood(?:s|ed|ing)?(?! ?lights?))\b",
    "Electrical": r"\b(electric\w*|sockets|switch(?:es)?|bulbs?|fuses?|mcb|fans?)\b",
}
UNIT = re.compile(r"\b([A-Za-z])[- ]?(\d{2,4})\b")


def resident_words(report):
    """The report without the source note that intake adds."""
    return re.sub(r"\s*\[(?:Room QR|WhatsApp photo) · #\d+\]\s*$", "", report).strip()


def issue_summary(report):
    text = resident_words(report)
    sentences = re.split(r"(?<=[.!?।])\s+|[\r\n]+", text)
    def relevance(sentence):
        if needs_attention(sentence):
            return 2
        return int(any(re.search(pattern, sentence, re.I) for pattern in (*TRADES.values(), *TRADE_HINTS.values())))

    main = max(sentences, key=relevance)
    main = " ".join(main.split())
    if len(main) <= 95:
        return main
    return (main[:94].rsplit(" ", 1)[0] or main[:94]).rstrip() + "…"


def classify(report, model):
    trades = [name for name, pattern in TRADES.items()
              if re.search(pattern, report, re.I)]
    if model:
        choices = [*TRADES, "Review"]
        payload = {"model": model, "stream": False, "format": "json",
                   "prompt": f"Classify the maintenance report into {choices}. "
                   'Return JSON with one key "trade". Report data: ' + json.dumps(report)}
        request = Request("http://localhost:11434/api/generate",
                          data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=45) as response:
            trade = json.loads(json.load(response)["response"])["trade"]
        if trade not in choices:
            raise ValueError("Model returned an unknown trade")
        return trade
    _, signal_trade = symptom(report)
    if signal_trade and signal_trade not in trades:
        trades.append(signal_trade)
    if not trades:
        trades = [name for name, pattern in TRADE_HINTS.items() if re.search(pattern, report, re.I)]
    return trades[0] if len(trades) == 1 else "Review"


def ingest(db, batch, model=None):
    with db:
        for line in batch.splitlines():
            report = line.strip()
            if not report or db.execute("SELECT 1 FROM reports WHERE text=?", (report,)).fetchone():
                continue
            match = UNIT.search(report)
            unit = "-".join(match.groups()).upper() if match else "Unknown"
            trade = classify(report, model)
            db.execute("INSERT INTO reports(unit,trade,text) VALUES(?,?,?)",
                       (unit, trade, report))


def init_db(db):
    # Older coordinator builds used the WhatsApp ticket-owner table name for QR cards.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if "card" in {row[1] for row in db.execute("PRAGMA table_info(residents)")}:
            db.execute("ALTER TABLE residents RENAME TO resident_cards")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS resident_cards(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE,
            room TEXT NOT NULL, card TEXT NOT NULL UNIQUE, UNIQUE(room,name));
        CREATE TABLE IF NOT EXISTS intake_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS mobile_receipts(token TEXT PRIMARY KEY, report_id INTEGER UNIQUE);
        CREATE TABLE IF NOT EXISTS receipt_history(
            token TEXT PRIMARY KEY REFERENCES mobile_receipts(token), owner TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS receipt_owner ON receipt_history(owner);
        CREATE TABLE IF NOT EXISTS resident_owners(
            resident_id INTEGER PRIMARY KEY REFERENCES resident_cards(id), owner TEXT NOT NULL UNIQUE);
        CREATE VIEW IF NOT EXISTS report_residents AS
            SELECT m.report_id,c.id AS resident_id,c.name,c.room
            FROM mobile_receipts m JOIN receipt_history h ON h.token=m.token
            JOIN resident_owners o ON o.owner=h.owner JOIN resident_cards c ON c.id=o.resident_id;
        CREATE TABLE IF NOT EXISTS reports(
            id INTEGER PRIMARY KEY, unit TEXT, trade TEXT, text TEXT UNIQUE,
            status TEXT DEFAULT 'Open');
        CREATE TABLE IF NOT EXISTS attachments(
            report_id INTEGER PRIMARY KEY REFERENCES reports(id), mime TEXT, photo BLOB);
        CREATE TABLE IF NOT EXISTS status_history(
            report_id INTEGER, status TEXT, changed_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS history_ticket ON status_history(report_id);
        CREATE TRIGGER IF NOT EXISTS record_creation AFTER INSERT ON reports BEGIN
            INSERT INTO status_history(report_id,status) VALUES(NEW.id,NEW.status);
        END;
        CREATE TRIGGER IF NOT EXISTS record_status AFTER UPDATE OF status ON reports
        WHEN OLD.status != NEW.status BEGIN
            INSERT INTO status_history(report_id,status) VALUES(NEW.id,NEW.status);
        END;
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        missing = db.execute("""SELECT id,card FROM resident_cards
            WHERE id NOT IN (SELECT resident_id FROM resident_owners)""").fetchall()
        db.executemany("INSERT INTO resident_owners(resident_id,owner) VALUES(?,?)",
                       ((key, card_owner(card)) for key, card in missing))


def change_status(db, tickets, status):
    """Move tickets to a status. Resolved tickets only change by being reopened."""
    condition = "status='Resolved'" if status == "Open" else "status!='Resolved'"
    with db:
        db.executemany(f"UPDATE reports SET status=? WHERE id=? AND {condition}",
                       [(status, ticket) for ticket in tickets])


def card_owner(card):
    return hashlib.sha256(("card:" + card).encode()).hexdigest()


def register_resident(db, name, room):
    name = " ".join(name.split())
    match = UNIT.fullmatch(room.strip())
    if not name or len(name) > 100 or not match:
        raise ValueError("Enter a name (up to 100 characters) and a flat such as B-204.")
    room = f"{match[1].upper()}-{match[2]}"
    with db:
        db.execute("""INSERT INTO resident_cards(name,room,card) VALUES(?,?,?)
                      ON CONFLICT(room,name) DO NOTHING""", (name, room, secrets.token_urlsafe(20)))
        key, card = db.execute("SELECT id,card FROM resident_cards WHERE room=? AND name=?", (room, name)).fetchone()
        db.execute("INSERT INTO resident_owners VALUES(?,?) ON CONFLICT(resident_id) DO NOTHING",
                   (key, card_owner(card)))
        return room, card


def resident_dialog(root, db):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from reportlab.graphics.barcode import createBarcodeDrawing

    dialog = tk.Toplevel(root)
    dialog.title("Add resident")
    dialog.transient(root)
    panel = ttk.Frame(dialog, padding=20)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Resident name").pack(anchor="w")
    name = ttk.Entry(panel, width=38)
    name.pack(fill="x", pady=(4, 12))
    ttk.Label(panel, text="Flat number (e.g. B-204)").pack(anchor="w")
    room = ttk.Entry(panel)
    room.pack(fill="x", pady=(4, 16))

    def save():
        try:
            setting = db.execute("SELECT value FROM intake_settings WHERE key='base_url'").fetchone()
            if not setting:
                raise ValueError("Start the updated mobile server with the same database, then try again.")
            flat, card = register_resident(db, name.get(), room.get())
            filename = filedialog.asksaveasfilename(parent=dialog, title="Save resident QR code",
                initialfile=f"RepairDesk-{flat}.pdf", defaultextension=".pdf", filetypes=[("PDF", "*.pdf")])
            if not filename:
                return
            drawing = createBarcodeDrawing("QR", value=f"{setting[0]}/resident/{card}", width=240, height=240)
            Path(filename).write_bytes(drawing.asString("pdf"))
        except (ValueError, OSError, sqlite3.Error) as exc:
            messagebox.showerror("Resident QR", str(exc), parent=dialog)
            return
        messagebox.showinfo("Resident QR", f"QR code for flat {flat} saved. Open the PDF to scan or print it.", parent=dialog)
        dialog.destroy()

    ttk.Button(panel, text="Save resident and generate QR", command=save, style="Primary.TButton").pack(fill="x")
    name.focus_set()
    dialog.grab_set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Optional locally installed Ollama model name")
    parser.add_argument("--db", type=Path, default=Path("repairs.sqlite"))
    args = parser.parse_args()
    import tkinter as tk
    from .window import build_window, enable_sharp_text
    db = sqlite3.connect(args.db)
    init_db(db)
    enable_sharp_text()
    root = tk.Tk()
    build_window(root, db, args.model)
    root.mainloop()
    db.close()


if __name__ == "__main__":
    main()
