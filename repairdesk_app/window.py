"""The coordinator window: request list on the left, the selected request on the right."""

import re
import sqlite3
import tkinter as tk
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from .coordinator import (OUTAGE_SAMPLE, SAMPLE, change_status, incidents, ingest, issue_summary,
                          needs_attention, resident_dialog, resident_words, work_order)

PAGE, CARD, LINE = "#f3f6f2", "#ffffff", "#dce5dd"
INK, MUTED = "#17352a", "#5d7166"
GREEN, GREEN_DARK, GREEN_SOFT = "#1a6348", "#124a35", "#dcece2"
AMBER, AMBER_SOFT = "#8a4b08", "#fff0dc"
STATUS_NAMES = {"Open": "New", "In progress": "In progress", "Resolved": "Resolved"}
ATTENTION = ("Check first", "Shared issue?", "Routine", "Closed")
EMPTY = {
    "Open": ("No new requests", "New requests appear here on their own."),
    "In progress": ("Nothing in progress", "Select a new request and choose Start work."),
    "Resolved": ("Nothing resolved yet", "Finished repairs are kept here."),
    "All": ("No requests yet", "Print a flat's QR card so residents can send one."),
}
POLL_MS = 2000


def enable_sharp_text():
    """Without this Windows stretches the window on scaled displays, which blurs the text."""
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except (ImportError, AttributeError, OSError):
        pass


def friendly_date(value, today=None):
    if not value:
        return "Date unknown"
    day, today = date.fromisoformat(value), today or date.today()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return f"{day.day} {day:%b %Y}"


def problem(unit, report):
    """A one-line summary that doesn't repeat the flat shown beside it."""
    summary = issue_summary(report)
    return re.sub(rf"^(?:flat\s+)?{re.escape(unit)}\s*[:,-]\s*", "", summary, flags=re.I) or summary


def apply_style(root, px):
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=PAGE)
    style.configure(".", font=("Segoe UI", 10), background=PAGE, foreground=INK)
    style.configure("Card.TFrame", background=CARD)
    style.configure("Alert.TFrame", background=AMBER_SOFT)
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 20))
    style.configure("Sub.TLabel", foreground=MUTED)
    style.configure("Alert.TLabel", background=AMBER_SOFT, foreground=AMBER, font=("Segoe UI Semibold", 10))
    style.configure("Card.TLabel", background=CARD)
    style.configure("CardSub.TLabel", background=CARD, foreground=MUTED)
    style.configure("CardTitle.TLabel", background=CARD, font=("Segoe UI Semibold", 20))
    style.configure("Empty.TLabel", background=CARD, font=("Segoe UI Semibold", 14))

    def button(name, background, hover, foreground, border):
        style.configure(name, background=background, foreground=foreground, padding=(px(14), px(8)),
                        bordercolor=border, lightcolor=background, darkcolor=background, relief="raised", borderwidth=1)
        style.map(name, background=[("disabled", PAGE), ("active", hover)],
                  lightcolor=[("active", hover)], darkcolor=[("active", hover)],
                  foreground=[("disabled", MUTED)], bordercolor=[("focus", GREEN)])

    button("TButton", CARD, GREEN_SOFT, INK, LINE)
    button("Primary.TButton", GREEN, GREEN_DARK, "white", GREEN)
    style.configure("Primary.TButton", font=("Segoe UI Semibold", 10))
    style.map("Primary.TButton", bordercolor=[("focus", INK)])
    style.configure("Tab.Toolbutton", background=PAGE, foreground=MUTED, padding=(px(14), px(7)),
                    font=("Segoe UI Semibold", 10), relief="flat", borderwidth=0)
    style.map("Tab.Toolbutton", background=[("selected", GREEN), ("active", GREEN_SOFT)],
              foreground=[("selected", "white"), ("active", INK)], relief=[("selected", "flat")])
    style.configure("TCombobox", fieldbackground=CARD, background=CARD, bordercolor=LINE, lightcolor=CARD,
                    darkcolor=CARD, arrowcolor=MUTED, padding=px(6), arrowsize=px(14))
    style.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", INK)],
              selectbackground=[("readonly", CARD)], selectforeground=[("readonly", INK)],
              bordercolor=[("focus", GREEN)])
    style.configure("TEntry", fieldbackground=CARD, bordercolor=LINE, lightcolor=CARD, padding=px(6))
    style.map("TEntry", bordercolor=[("focus", GREEN)])
    style.configure("Treeview", rowheight=px(38), background=CARD, fieldbackground=CARD, foreground=INK,
                    borderwidth=0, relief="flat", bordercolor=CARD, lightcolor=CARD, darkcolor=CARD)
    style.map("Treeview", background=[("selected", GREEN_SOFT)], foreground=[("selected", INK)])
    style.configure("Treeview.Heading", font=("Segoe UI Semibold", 9), background=CARD, foreground=MUTED,
                    padding=(px(8), px(9)), relief="flat", borderwidth=0)
    style.map("Treeview.Heading", background=[("active", CARD)])
    style.configure("Vertical.TScrollbar", background=LINE, troughcolor=CARD, bordercolor=CARD,
                    lightcolor=LINE, darkcolor=LINE, arrowcolor=MUTED, relief="flat")
    style.map("Vertical.TScrollbar", background=[("disabled", CARD)], lightcolor=[("disabled", CARD)],
              darkcolor=[("disabled", CARD)], arrowcolor=[("disabled", CARD)])


def build_window(root, db, model=None):
    scale = max(1, root.winfo_fpixels("1i") / 96)

    def px(size):
        return round(size * scale)

    def card(parent):
        return tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE)

    root.title("RepairDesk | Maintenance intake")
    root.geometry(f"{min(px(1180), root.winfo_screenwidth() - px(40))}x"
                  f"{min(px(720), root.winfo_screenheight() - px(100))}")
    root.minsize(px(1000), px(560))
    apply_style(root, px)
    page = ttk.Frame(root, padding=px(24))
    page.pack(fill="both", expand=True)

    header = ttk.Frame(page)
    header.pack(fill="x", pady=(0, px(18)))
    brand = ttk.Frame(header)
    brand.pack(side="left")
    ttk.Label(brand, text="RepairDesk", style="Title.TLabel").pack(anchor="w")
    ttk.Label(brand, text="Updates on its own as residents send requests", style="Sub.TLabel").pack(anchor="w")

    # Only shown when several flats in a block report the same problem.
    alert = ttk.Frame(page, style="Alert.TFrame", padding=(px(14), px(8)))
    alert_label = ttk.Label(alert, style="Alert.TLabel")
    alert_label.pack(side="left", padx=(0, px(12)))
    incident_filter = tk.StringVar(root, value="All reports")
    chooser = ttk.Combobox(alert, textvariable=incident_filter, state="readonly")
    chooser.pack(side="left", fill="x", expand=True)

    filters_bar = ttk.Frame(page)
    filters_bar.pack(fill="x", pady=(0, px(12)))
    status_filter = tk.StringVar(root, value="Open")
    tabs = {}
    for label, value in (("New", "Open"), ("In progress", "In progress"), ("Resolved", "Resolved"), ("All", "All")):
        tabs[value] = label, ttk.Radiobutton(filters_bar, text=label, value=value, variable=status_filter,
                                             style="Tab.Toolbutton", command=lambda: show_tab())
        tabs[value][1].pack(side="left", padx=(0, px(6)))
    resident_filter = ttk.Combobox(filters_bar, state="readonly", width=26)
    resident_filter.pack(side="right")

    body = ttk.Frame(page)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(0, weight=1)

    list_card = card(body)
    list_card.grid(row=0, column=0, sticky="nsew", padx=(0, px(16)))
    queue = ttk.Treeview(list_card, columns=("Ticket", "Unit", "Report", "Resident", "Trade", "Status", "Attention"),
                         show="tree headings", selectmode="extended")
    queue.heading("#0", text="Ticket", anchor="w")
    queue.column("#0", width=px(120), minwidth=px(110), stretch=False)
    for name, title, width in (("Ticket", "Ticket", 60), ("Unit", "Flat", 70), ("Report", "Problem", 130),
                               ("Resident", "Resident", 110), ("Trade", "Trade", 90), ("Status", "Status", 90),
                               ("Attention", "Priority", 105)):
        queue.heading(name, text=title, anchor="w")
        queue.column(name, width=px(width), minwidth=px(60), stretch=False, anchor="w")
    queue.tag_configure("priority", background=AMBER_SOFT, foreground=AMBER)
    queue.tag_configure("date", font=("Segoe UI Semibold", 10), foreground=MUTED)
    scrollbar = ttk.Scrollbar(list_card, orient="vertical", command=queue.yview)
    queue.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    queue.pack(fill="both", expand=True, padx=(px(6), 0), pady=px(4))
    empty = ttk.Frame(list_card, style="Card.TFrame")
    empty_title = ttk.Label(empty, style="Empty.TLabel")
    empty_title.pack()
    empty_hint = ttk.Label(empty, style="CardSub.TLabel")
    empty_hint.pack(pady=(px(4), 0))

    side = card(body)
    side.configure(width=px(320))
    side.grid(row=0, column=1, sticky="ns")
    side.pack_propagate(False)
    hint = tk.StringVar(root)
    hint_label = ttk.Label(side, textvariable=hint, style="CardSub.TLabel", wraplength=px(240), justify="center")
    detail = ttk.Frame(side, style="Card.TFrame", padding=px(20))
    actions = ttk.Frame(detail, style="Card.TFrame")
    actions.pack(side="bottom", fill="x", pady=(px(8), 0))
    actions.columnconfigure((0, 1), weight=1, uniform="actions")
    badge = tk.Label(detail, font=("Segoe UI Semibold", 9), padx=px(9), pady=px(3))
    badge.pack(anchor="w")
    heading = ttk.Label(detail, style="CardTitle.TLabel", wraplength=px(280))
    heading.pack(anchor="w", pady=(px(8), 0))
    facts = ttk.Label(detail, style="CardSub.TLabel", wraplength=px(280), justify="left")
    facts.pack(anchor="w", pady=(px(2), px(14)))
    story_box = ttk.Frame(detail, style="Card.TFrame")
    story_box.pack(fill="both", expand=True)
    story = tk.Text(story_box, wrap="word", font=("Segoe UI", 11), bg=CARD, fg=INK, bd=0, highlightthickness=0,
                    width=1, height=3, spacing2=px(3), state="disabled", cursor="arrow")
    story.pack(fill="both", expand=True, padx=(0, px(18)))
    story_bar = ttk.Scrollbar(story_box, orient="vertical", command=story.yview)

    def scroll_story(first, last):
        story_bar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            story_bar.place_forget()
        else:
            story_bar.place(relx=1, relheight=1, anchor="ne")

    story.configure(yscrollcommand=scroll_story)
    picture = tk.Label(detail, bg=CARD, bd=0)  # packed last, so a small window trims the photo, not the words

    visible, facts_by_id, columns = [], {}, []
    notice = ""

    def chosen():
        return [item for item in queue.selection() if item.isdecimal()]

    def fit_columns(event=None):
        """Give the problem the spare width; drop columns the details repeat when there isn't any."""
        shown = list(columns)
        for extra in ("Resident", "Trade", None):
            spare = queue.winfo_width() - sum(queue.column(name, "width") for name in ("#0", *shown) if name != "Report")
            if spare >= px(170) or extra is None:
                break
            shown = [name for name in shown if name != extra]
        queue["displaycolumns"] = shown
        queue.column("Report", width=max(spare, px(120)))

    def refresh():
        keep, position = chosen(), queue.yview()[0]
        dated = db.execute("""
            SELECT r.id,r.unit,r.trade,r.status,r.text,
                CASE WHEN h.status='Open' THEN date(h.changed_at,'localtime') END,p.resident_id,p.name
            FROM reports r LEFT JOIN status_history h
              ON h.rowid=(SELECT MIN(h2.rowid) FROM status_history h2 WHERE h2.report_id=r.id)
            LEFT JOIN report_residents p ON p.report_id=r.id
        """).fetchall()
        residents = db.execute("SELECT id,name,room FROM resident_cards ORDER BY name,room").fetchall()
        queue.delete(*queue.get_children())
        rows = [row[:5] for row in dated]
        dates = {row[0]: row[5] for row in dated}
        owners = {row[0]: (row[6], row[7]) for row in dated}
        resident_options = {f"{name} · {room}": key for key, name, room in residents}
        resident_filter["values"] = ["All residents", "Unlinked requests", *resident_options]
        if resident_filter.get() not in resident_filter["values"]:
            resident_filter.current(0)
        resident = resident_filter.get()

        filters, shared = {}, set()
        for (block, label), items in incidents(rows).items():
            ids = {key for key, _, _ in items}
            filters[f"Block {block} / {label} / {len({unit for _, unit, _ in items})} flats"] = ids
            shared.update(ids)
        chooser["values"] = ["All reports", *filters]
        if incident_filter.get() not in filters:
            incident_filter.set("All reports")
        if filters:
            alert_label.configure(text=f"{len(filters)} possible shared issue{'s' if len(filters) > 1 else ''}")
            alert.pack(fill="x", pady=(0, px(12)), before=filters_bar)
        else:
            alert.pack_forget()
        shared_ids = filters.get(incident_filter.get())
        tab = status_filter.get()

        def rank(row):
            if row[3] == "Resolved":
                return 3
            if needs_attention(row[4]):
                return 0
            return 1 if row[0] in shared else 2

        visible[:] = sorted((row for row in rows
                             if (shared_ids is None or row[0] in shared_ids)
                             and (resident == "All residents" or owners[row[0]][0] == resident_options.get(resident))
                             and (tab == "All" or row[3] == tab)),
                            key=lambda row: (dates[row[0]] or "", -rank(row), row[0]), reverse=True)
        columns[:] = [name for name in queue["columns"] if name != "Ticket"
                      and (name != "Status" or tab == "All")
                      and (name != "Resident" or any(owners[row[0]][1] for row in visible))]
        fit_columns()
        date_groups = {}
        facts_by_id.clear()
        for row in visible:
            key, unit, trade, status, report = row
            level, received = rank(row), friendly_date(dates[key])
            facts_by_id[key] = level, received, owners[key][1]
            if received not in date_groups:
                date_groups[received] = queue.insert("", "end", text=received, open=True, tags=("date",))
            queue.insert(date_groups[received], "end", iid=str(key), text=f"#{key}", tags=("priority",) if level == 0 else (),
                         values=[f"#{key}", unit, problem(unit, report), owners[key][1] or "Unlinked", trade,
                                 STATUS_NAMES[status], ATTENTION[level]])

        statuses = [row[3] for row in rows]
        for value, (label, tab_button) in tabs.items():
            tab_button.configure(text=f"{label}  {len(rows) if value == 'All' else statuses.count(value)}")
        if visible:
            empty.place_forget()
        else:
            filtered = resident != "All residents" or shared_ids is not None
            title, text = ("No matching requests", "Try another tab or clear the filter.") if filtered else EMPTY[tab]
            empty_title.configure(text=title)
            empty_hint.configure(text=text)
            empty.place(relx=.5, rely=.45, anchor="center")
        queue.selection_set([item for item in keep if queue.exists(item)])
        queue.yview_moveto(position)
        show_selection()

    def show_selection(event=None):
        nonlocal notice
        selected = chosen()
        rows = [row for row in visible if str(row[0]) in selected]
        statuses = {row[3] for row in rows}
        photo = None
        if not rows:
            detail.pack_forget()
            hint.set(notice or ("Select a request to see the details." if visible else "Request details appear here."))
            hint_label.place(relx=.5, rely=.45, anchor="center")
        else:
            notice = ""
            hint_label.place_forget()
            detail.pack(fill="both", expand=True)
            if len(rows) == 1:
                key, unit, trade, status, report = rows[0]
                level, received, resident = facts_by_id[key]
                badge.configure(text=ATTENTION[level], bg=AMBER_SOFT if level < 2 else GREEN_SOFT,
                                fg=AMBER if level < 2 else GREEN_DARK)
                heading.configure(text=unit)
                facts.configure(text=f"{resident or 'No resident linked'}\n"
                                     f"{trade}  ·  {STATUS_NAMES[status]}  ·  #{key}  ·  {received}")
                photo = db.execute("SELECT photo FROM attachments WHERE report_id=?", (key,)).fetchone()
                words = resident_words(report)
            else:
                badge.configure(text="Several selected", bg=GREEN_SOFT, fg=GREEN_DARK)
                heading.configure(text=f"{len(rows)} requests")
                facts.configure(text="The buttons below apply to all of them.")
                words = "\n".join(f"{row[1]}: {problem(row[1], row[4])}" for row in rows)
            if story.get("1.0", "end-1c") != words:
                story.configure(state="normal")
                story.delete("1.0", "end")
                story.insert("1.0", words)
                story.configure(state="disabled")
        show_photo(photo and photo[0])
        shown = []
        for button, usable in ((start_button, "Open" in statuses),
                               (resolve_button, bool(statuses & {"Open", "In progress"})),
                               (reopen_button, "Resolved" in statuses), (photo_button, bool(photo))):
            button.state(["!disabled" if usable else "disabled"])
            button.grid_forget()
            if usable:
                shown.append(button)
        for index, button in enumerate(shown):
            alone = index == len(shown) - 1 and index % 2 == 0
            button.grid(row=index // 2, column=index % 2, columnspan=2 if alone else 1, sticky="ew",
                        padx=(0 if index % 2 == 0 else px(4), 0 if alone or index % 2 else px(4)), pady=(px(8), 0))
        resolve_button.configure(style="TButton" if "Open" in statuses else "Primary.TButton")

    def show_photo(data):
        picture.pack_forget()
        picture.image = None
        if not data:
            return
        try:
            with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as image:
                image.draft("RGB", (px(560), px(360)))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((px(280), px(140)))
                picture.image = ImageTk.PhotoImage(image.convert("RGB"), master=root)
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            return  # the original can still be saved
        picture.configure(image=picture.image)
        picture.pack(anchor="w", pady=(px(8), 0))

    def show_tab():
        nonlocal notice
        notice = ""
        queue.selection_set([])
        refresh()

    def set_status(status):
        nonlocal notice
        tickets = chosen()
        change_status(db, tickets, status)
        names = f"#{tickets[0]}" if len(tickets) == 1 else f"{len(tickets)} requests"
        notice = f"{names} moved to {STATUS_NAMES[status]}."
        refresh()

    seen = timer = None

    def watch():
        """Reload when the phone server changes the database."""
        nonlocal seen, timer
        try:
            version = db.execute("PRAGMA data_version").fetchone()[0]
            if version != seen:
                refresh()
                seen = version
        except sqlite3.OperationalError:
            pass  # the server is writing; the next check catches up
        timer = root.after(POLL_MS, watch)

    def stop_watching(event):
        if event.widget is root and timer:
            root.after_cancel(timer)

    def export():
        if not visible:
            messagebox.showinfo("Technician handoff", "There are no requests in this view to export.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="technician-handoff.txt")
        if path:
            try:
                Path(path).write_text(work_order(visible), encoding="utf-8")
            except OSError as error:
                messagebox.showerror("Export failed", str(error))

    def paste_reports():
        dialog = tk.Toplevel(root, bg=PAGE)
        dialog.title("Paste reports")
        dialog.geometry(f"{px(600)}x{px(380)}")
        dialog.transient(root)
        frame = ttk.Frame(dialog, padding=px(20))
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Paste one resident report per line, starting with the flat").pack(anchor="w")
        controls = ttk.Frame(frame)
        controls.pack(side="bottom", fill="x")
        intake = tk.Text(frame, height=9, wrap="word", font=("Segoe UI", 10), bg=CARD, fg=INK, relief="flat",
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
                         padx=px(10), pady=px(8))
        intake.pack(fill="both", expand=True, pady=px(12))
        intake.focus_set()

        def process():
            try:
                ingest(db, intake.get("1.0", "end"), model)
            except Exception as error:
                messagebox.showerror("Intake failed", str(error), parent=dialog)
                return
            dialog.destroy()
            refresh()

        ttk.Button(controls, text="Add reports", command=process, style="Primary.TButton").pack(side="left")
        for label, sample in (("Load example", SAMPLE), ("Load outage demo", OUTAGE_SAMPLE)):
            ttk.Button(controls, text=label, command=lambda sample=sample: intake.insert("end", "\n" + sample + "\n")
                       ).pack(side="left", padx=(px(8), 0))

    def save_photo():
        ticket = chosen()[0]
        mime, photo = db.execute("SELECT mime,photo FROM attachments WHERE report_id=?", (ticket,)).fetchone()
        ext = ".png" if mime == "image/png" else ".jpg"
        path = filedialog.asksaveasfilename(initialfile=f"repair-{ticket}{ext}", defaultextension=ext)
        if path:
            try:
                Path(path).write_bytes(photo)
            except OSError as error:
                messagebox.showerror("Save failed", str(error))

    for label, command in (("Add resident", lambda: resident_dialog(root, db)), ("Paste reports", paste_reports),
                           ("Export for technician", export)):
        ttk.Button(header, text=label, command=command).pack(side="right", padx=(px(8), 0))
    start_button = ttk.Button(actions, text="Start work", style="Primary.TButton",
                              command=lambda: set_status("In progress"))
    resolve_button = ttk.Button(actions, text="Mark resolved", command=lambda: set_status("Resolved"))
    reopen_button = ttk.Button(actions, text="Reopen", command=lambda: set_status("Open"))
    photo_button = ttk.Button(actions, text="Save photo", command=save_photo)
    for box in (chooser, resident_filter):
        box.bind("<<ComboboxSelected>>", lambda event: (event.widget.selection_clear(), refresh()))
    queue.bind("<Configure>", fit_columns)
    queue.bind("<<TreeviewSelect>>", show_selection)
    root.bind("<Destroy>", stop_watching, add="+")
    refresh()
    watch()
