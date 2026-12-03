"""Interactive offline demo of the RepairDesk WhatsApp conversation."""
import argparse
import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

from repairdesk_app.whatsapp import handle, setup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="demo.sqlite")
    args = parser.parse_args()
    db = sqlite3.connect(args.db)
    setup(db)
    root = tk.Tk()
    root.title("RepairDesk | Offline resident demo")
    panel = ttk.Frame(root, padding=14)
    panel.pack(fill="both", expand=True)
    chat = ScrolledText(panel, wrap="word", height=18, width=68, state="disabled")
    chat.pack(fill="both", expand=True)
    choices = ttk.Frame(panel)
    choices.pack(fill="x")
    controls = ttk.Frame(panel)
    controls.pack(fill="x", pady=8)
    entry = ttk.Entry(controls)
    entry.pack(side="left", fill="x", expand=True)

    def line(who, content):
        chat.configure(state="normal")
        chat.insert("end", f"{who}\n{content}\n\n")
        chat.configure(state="disabled")
        chat.see("end")

    def reply(payload):
        for button in choices.winfo_children():
            button.destroy()
        if payload["type"] == "text":
            line("RepairDesk", payload["text"]["body"])
            return
        interactive = payload["interactive"]
        line("RepairDesk", interactive["body"]["text"])
        for row in interactive["action"]["sections"][0]["rows"]:
            def choose(item=row):
                deliver("interactive", {"list_reply": {"id": item["id"]}}, item["title"])
            ttk.Button(choices, text=row["title"], command=choose).pack(side="left")

    def deliver(kind, data, label, download=None):
        line("Resident", label)
        message = {"from": "local-demo", "id": uuid4().hex, "type": kind, kind: data}
        try:
            handle(db, message, ["A-101", "B-204", "C-301"], reply, download)
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("Message failed", str(error))

    def send(event=None):
        value = entry.get().strip()
        if value:
            entry.delete(0, "end")
            deliver("text", {"body": value}, value)

    def attach():
        selected = filedialog.askopenfilename(filetypes=[("Resident photo", "*.jpg *.jpeg *.png")])
        if selected:
            path = Path(selected)
            def load(_):
                if path.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError("Choose a photo smaller than 5 MB.")
                data = path.read_bytes()
                if data.startswith(b"\xff\xd8\xff"):
                    return "image/jpeg", data
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    return "image/png", data
                raise ValueError("Choose a JPEG or PNG photo.")
            deliver("image", {"id": "local"}, path.name, load)

    ttk.Button(controls, text="Send", command=send).pack(side="left")
    ttk.Button(controls, text="Attach photo", command=attach).pack(side="left")
    ttk.Button(controls, text="My tickets", command=lambda: deliver("text", {"body": "Tickets"}, "Tickets")).pack(side="left")
    entry.bind("<Return>", send)
    line("RepairDesk", "Attach a photo to report a repair. Select My tickets to check an existing repair.")
    root.mainloop()
    db.close()


if __name__ == "__main__":
    main()
