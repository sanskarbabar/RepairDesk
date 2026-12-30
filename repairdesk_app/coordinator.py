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


def issue_summary(report):
    text = re.sub(r"\s*\[Room QR · #\d+\]\s*$", "", report).strip()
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

    ttk.Button(panel, text="Save resident and generate QR", command=save).pack(fill="x")
    name.focus_set()
    dialog.grab_set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Optional locally installed Ollama model name")
    parser.add_argument("--db", type=Path, default=Path("repairs.sqlite"))
    args = parser.parse_args()
    import tkinter as tk
    db = sqlite3.connect(args.db)
    init_db(db)
    root = tk.Tk()
    build_window(root, db, args.model)
    root.mainloop()
    db.close()


def build_window(root, db, model=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    root.title("RepairDesk | Maintenance intake")
    root.geometry("1100x700")
    root.minsize(760, 500)
    root.configure(bg="#f1f5ef")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TFrame", background="#f1f5ef")
    style.configure("TLabel", background="#f1f5ef", foreground="#173e31", font=("Segoe UI", 10))
    style.configure("Title.TLabel", font=("Segoe UI", 22, "bold"))
    style.configure("Sub.TLabel", foreground="#687c70")
    style.configure("TButton", font=("Segoe UI", 10), padding=(12, 8))
    style.configure("Primary.TButton", background="#1a6348", foreground="white")
    style.map("Primary.TButton", background=[("active", "#287b59"), ("disabled", "#c3d2c5")],
              foreground=[("disabled", "#73887a")])
    style.configure("Treeview", rowheight=34, font=("Segoe UI", 10), background="white",
                    fieldbackground="white", foreground="#173e31")
    style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), padding=8)
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    header = ttk.Frame(panel)
    header.pack(fill="x")
    ttk.Label(header, text="RepairDesk", style="Title.TLabel").pack(side="left")
    ttk.Label(panel, text="Manage resident requests and track repairs", style="Sub.TLabel").pack(anchor="w")
    info = tk.StringVar()
    ttk.Label(panel, textvariable=info, font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(18, 8))
    status_bar = ttk.Frame(panel)
    status_bar.pack(fill="x", pady=(0, 10))
    status_filter = tk.StringVar(value="Open")
    for label, value in (("New", "Open"), ("In progress", "In progress"), ("Resolved", "Resolved"), ("All", "All")):
        ttk.Radiobutton(status_bar, text=label, value=value, variable=status_filter,
                        command=lambda: refresh()).pack(side="left", padx=(0, 18))
    filters_bar = ttk.Frame(panel)
    filters_bar.pack(fill="x", pady=(0, 8))
    ttk.Label(filters_bar, text="Shared issues").pack(side="left", padx=(0, 8))
    incident_filter = tk.StringVar(value="All reports")
    chooser = ttk.Combobox(filters_bar, textvariable=incident_filter, state="readonly", width=45)
    chooser.pack(side="left", fill="x", expand=True)
    ttk.Label(filters_bar, text="Resident").pack(side="left", padx=8)
    resident_filter = ttk.Combobox(filters_bar, state="readonly", width=24)
    resident_filter.pack(side="left")
    list_frame = ttk.Frame(panel)
    list_frame.pack(fill="both", expand=True)
    queue = ttk.Treeview(list_frame, columns=("Ticket", "Unit", "Resident", "Trade", "Status", "Attention", "Report"),
                         show="tree headings", selectmode="extended")
    queue.heading("#0", text="Date received")
    queue.column("#0", width=145, minwidth=120, stretch=False)
    queue.tag_configure("priority", background="#ffebd6")
    for col, width in zip(queue["columns"], (60, 65, 130, 100, 95, 95, 340)):
        queue.heading(col, text="Main issue" if col == "Report" else col)
        queue.column(col, width=width, minwidth=60, stretch=(col == "Report"))
    scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=queue.yview)
    queue.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    queue.pack(fill="both", expand=True)
    selection_text = tk.StringVar(value="Select a request to see its full description.")
    details_label = ttk.Label(panel, textvariable=selection_text, wraplength=980, justify="left")
    details_label.pack(anchor="w", fill="x", pady=(12, 4))
    actions = ttk.Frame(panel)
    actions.pack(fill="x", pady=(8, 0))
    tools = ttk.Frame(panel)
    tools.pack(fill="x", pady=(12, 0))

    visible = []

    def refresh(event=None):
        queue.delete(*queue.get_children())
        dated = db.execute("""
            SELECT r.id,r.unit,r.trade,r.status,r.text,
                CASE WHEN h.status='Open' THEN date(h.changed_at,'localtime') END,p.resident_id,p.name
            FROM reports r LEFT JOIN status_history h
              ON h.rowid=(SELECT MIN(h2.rowid) FROM status_history h2 WHERE h2.report_id=r.id)
            LEFT JOIN report_residents p ON p.report_id=r.id
        """).fetchall()
        rows = [row[:5] for row in dated]
        dates = {row[0]: row[5] for row in dated}
        owners = {row[0]: (row[6], row[7]) for row in dated}
        resident_options = {f"{name} · {room}": key for key,name,room in
                            db.execute("SELECT id,name,room FROM resident_cards ORDER BY name,room")}
        resident_filter["values"] = ["All residents", "Unlinked requests", *resident_options]
        if resident_filter.get() not in resident_filter["values"]:
            resident_filter.current(0)
        selection = resident_filter.get()
        groups = incidents(rows)
        filters = {}
        shared = set()
        for (block, label), items in groups.items():
            units = {unit for _, unit, _ in items}
            ids = {key for key, _, _ in items}
            filters[f"Block {block} / {label} / {len(units)} flats"] = ids
            shared.update(ids)
        chooser["values"] = ["All reports", *filters]
        if incident_filter.get() not in filters:
            incident_filter.set("All reports")
        selected_ids = filters.get(incident_filter.get())

        def rank(row):
            if row[3] == "Resolved":
                return 3
            if needs_attention(row[4]):
                return 0
            return 1 if row[0] in shared else 2

        visible[:] = sorted((row for row in rows
                             if (selected_ids is None or row[0] in selected_ids)
                             and (selection == "All residents" or owners[row[0]][0] == resident_options.get(selection))
                             and (status_filter.get() == "All" or row[3] == status_filter.get())),
                            key=lambda row: (dates[row[0]] or "", -rank(row), row[0]), reverse=True)
        date_groups = {}
        for row in visible:
            key, *values = row
            level = rank(row)
            attention = ("Check first", "Shared issue?", "Routine", "Closed")[level]
            unit, trade, status, report = values
            date = dates[key] or "Date unknown"
            if date not in date_groups:
                date_groups[date] = queue.insert("", "end", text=date, open=True)
            queue.insert(date_groups[date], "end", iid=str(key), values=[f"#{key}", unit, owners[key][1] or "Unlinked", trade, status, attention, issue_summary(report)],
                         tags=("priority",) if level == 0 else ())
        total, active = db.execute("SELECT count(*),count(CASE WHEN status!='Resolved' THEN 1 END) FROM reports").fetchone()
        info.set(f"{active} active requests     ·     {total} total     ·     {len(groups)} possible shared issues")
        update_selection()

    def update_selection(event=None):
        selected = [item for item in queue.selection() if item.isdecimal()]
        if len(selected) == 1:
            row = next((row for row in visible if str(row[0]) == selected[0]), None)
            selection_text.set(f"#{row[0]}  ·  {row[1]}  ·  {row[2]}\n{row[4]}" if row else "Select a request to see its full description.")
        elif selected:
            selection_text.set(f"{len(selected)} requests selected.")
        else:
            selection_text.set("Select a request to see its full description.")
        statuses = {str(row[0]): row[3] for row in visible}
        active = any(statuses.get(item) != "Resolved" for item in selected)
        closed = any(statuses.get(item) == "Resolved" for item in selected)
        for button in (start_button, resolve_button):
            button.state(["!disabled"] if active else ["disabled"])
        reopen_button.state(["!disabled"] if closed else ["disabled"])
        photo_button.state(["!disabled"] if len(selected) == 1 else ["disabled"])

    def export():
        if not visible:
            messagebox.showinfo("Technician handoff", "Add reports to prepare a handoff.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="technician-handoff.txt")
        if path:
            try:
                Path(path).write_text(work_order(visible), encoding="utf-8")
            except OSError as error:
                messagebox.showerror("Export failed", str(error))

    chooser.bind("<<ComboboxSelected>>", refresh)
    resident_filter.bind("<<ComboboxSelected>>", refresh)

    def add_reports():
        dialog = tk.Toplevel(root)
        dialog.title("Add reports")
        dialog.geometry("600x380")
        frame = ttk.Frame(dialog, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Paste one resident report per line").pack(anchor="w")
        intake = tk.Text(frame, height=9, wrap="word", font=("Segoe UI", 10))
        intake.pack(fill="both", expand=True, pady=10)
        controls = ttk.Frame(frame)
        controls.pack(fill="x")
        def process():
            try:
                ingest(db, intake.get("1.0", "end"), model)
            except Exception as error:
                messagebox.showerror("Intake failed", str(error), parent=dialog)
                return
            dialog.destroy()
            refresh()
        ttk.Button(controls, text="Add reports", command=process, style="Primary.TButton").pack(side="left")
        ttk.Button(controls, text="Load example", command=lambda: intake.insert("end", "\n" + SAMPLE + "\n")).pack(side="left", padx=5)
        ttk.Button(controls, text="Load outage demo", command=lambda: intake.insert("end", "\n" + OUTAGE_SAMPLE + "\n")).pack(side="left")

    def set_status(status):
        change_status(db, [item for item in queue.selection() if item.isdecimal()], status)
        refresh()

    def save_photo():
        selected = [item for item in queue.selection() if item.isdecimal()]
        photo = db.execute("SELECT mime,photo FROM attachments WHERE report_id=?",
                           (selected[0],)).fetchone() if len(selected) == 1 else None
        if not photo:
            messagebox.showinfo("Resident photo", "Select one report with a resident photo.")
            return
        ext = ".png" if photo[0] == "image/png" else ".jpg"
        path = filedialog.asksaveasfilename(initialfile=f"repair-{selected[0]}{ext}", defaultextension=ext)
        if path:
            try:
                Path(path).write_bytes(photo[1])
            except OSError as error:
                messagebox.showerror("Save failed", str(error))

    ttk.Button(header, text="↻  Refresh", command=refresh).pack(side="right")
    ttk.Button(header, text="Add resident", command=lambda: resident_dialog(root, db)).pack(side="right", padx=8)
    start_button = ttk.Button(actions, text="Start work", command=lambda: set_status("In progress"), style="Primary.TButton")
    start_button.pack(side="left", padx=(0, 8))
    resolve_button = ttk.Button(actions, text="Mark resolved", command=lambda: set_status("Resolved"))
    resolve_button.pack(side="left", padx=(0, 8))
    reopen_button = ttk.Button(actions, text="Reopen", command=lambda: set_status("Open"))
    reopen_button.pack(side="left", padx=(0, 8))
    photo_button = ttk.Button(actions, text="Save photo", command=save_photo)
    photo_button.pack(side="left")
    ttk.Button(tools, text="＋  Add reports", command=add_reports).pack(side="left")
    ttk.Button(tools, text="Export technician handoff", command=export).pack(side="left", padx=8)
    queue.bind("<<TreeviewSelect>>", update_selection)
    refresh()


if __name__ == "__main__":
    main()
