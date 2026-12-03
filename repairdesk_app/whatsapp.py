"""WhatsApp Cloud API webhook for guided resident intake."""
import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from repairdesk_app.coordinator import TRADES, UNIT, init_db


def menu(prompt, choices):
    return {"type": "interactive", "interactive": {"type": "list", "body": {"text": prompt},
            "action": {"button": "Choose", "sections": [{"rows": [
                {"id": choice, "title": choice} for choice in choices]}]}}}


def say(text):
    return {"type": "text", "text": {"body": text}}


def graph(path):
    return f"https://graph.facebook.com/{os.environ['WA_VERSION']}/{path}"


def api(url, payload=None):
    request = Request(url, headers={"Authorization": "Bearer " + os.environ["WA_TOKEN"],
                      "Content-Type": "application/json"},
                      data=json.dumps(payload).encode() if payload else None)
    return urlopen(request, timeout=15)


def fetch_photo(media_id):
    if not media_id.isdecimal():
        raise ValueError("Invalid media ID")
    with api(graph(media_id)) as response:
        metadata = json.load(response)
    with api(metadata["url"]) as response:
        photo = response.read(5 * 1024 * 1024 + 1)
    mime = metadata["mime_type"]
    if mime not in ("image/png", "image/jpeg") or not 0 < len(photo) <= 5 * 1024 * 1024:
        raise ValueError("Unsupported photo")
    return mime, photo


def setup(db):
    init_db(db)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS drafts(sender TEXT PRIMARY KEY, state TEXT);
        CREATE TABLE IF NOT EXISTS draft_photos(sender TEXT PRIMARY KEY, mime TEXT, photo BLOB);
        CREATE TABLE IF NOT EXISTS replies(mid TEXT PRIMARY KEY, payload TEXT, sent INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS residents(report_id INTEGER PRIMARY KEY, sender TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS resident_tickets ON residents(sender, report_id);
    """)


def track(db, sender, command):
    owned = " FROM reports JOIN residents ON report_id=id WHERE sender=?"
    if command.casefold() in ("tickets", "my tickets"):
        tickets = db.execute("SELECT id,unit,status" + owned + " ORDER BY id DESC LIMIT 10", (sender,)).fetchall()
        if not tickets:
            return say("No tickets in this chat yet. Send a photo to report an issue.")
        lines = [f"#{key} · {unit} · {status}" for key, unit, status in tickets]
        return say("Your latest tickets\n" + "\n".join(lines) + "\nSend Status #number for its timeline.")
    match = re.fullmatch(r"(status|reopen)\s+#?([0-9]{1,18})", command, re.I)
    if not match:
        return None
    key = int(match[2])
    row = db.execute("SELECT unit,status" + owned + " AND id=?", (sender,key)).fetchone()
    if not row:
        return say("That ticket could not be found in this chat. Send Tickets to see yours.")
    unit, status = row
    if match[1].lower() == "reopen":
        if status != "Resolved":
            return say(f"Repair #{key} is already active ({status}).")
        db.execute("UPDATE reports SET status='Open' WHERE id=?", (key,))
        return say(f"Repair #{key} has been reopened for {unit}. Your original photo is still attached.")
    history = db.execute("SELECT changed_at,status FROM status_history WHERE report_id=? ORDER BY rowid DESC LIMIT 8",
                         (key,)).fetchall()
    lines = [f"{stamp} UTC · {state}" for stamp, state in reversed(history)]
    if status == "Resolved":
        lines.append(f"If the issue persists, send Reopen #{key}.")
    return say(f"Repair #{key} · {unit} · {status}\n" + "\n".join(lines))


def advance(db, draft, message, rooms, download):
    kind = message.get("type")
    text = message.get("text", {}).get("body", "").strip()
    choice = message.get("interactive", {}).get("list_reply", {}).get("id", "")
    step = draft.get("step", "photo")
    tracking = track(db, message["from"], text)
    if tracking:
        return tracking
    if text.lower() == "cancel":
        draft.clear()
        return say("Draft cancelled. Send a photo to start a new report.")
    if step == "photo":
        if kind != "image":
            return say("Welcome to RepairDesk. Send a photo to report an issue, or send Tickets to check your repairs. Type Cancel during intake to start over.")
        mime, photo = download(message["image"]["id"])
        db.execute("INSERT OR REPLACE INTO draft_photos VALUES(?,?,?)", (message["from"], mime, photo))
        draft.update(step="room")
        return menu("Which room is affected? Select yours or type its number (e.g. B-204).", rooms)
    if step == "room":
        match = UNIT.fullmatch(choice or text)
        if not match:
            return menu("Select a room or type a room number like B-204.", rooms)
        draft.update(room="-".join(match.groups()).upper(), step="trade")
        return menu("What needs attention?", [*TRADES, "Other"])
    if step == "trade":
        if choice not in [*TRADES, "Other"]:
            return menu("Select the type of repair.", [*TRADES, "Other"])
        draft.update(trade="Review" if choice == "Other" else choice, step="details")
        return say("Where exactly is the issue, and what happened? Send a short description.")
    if step == "details":
        if not 1 <= len(text) <= 700:
            return say("Please describe the issue in 1 to 700 characters.")
        draft.update(details=text, step="confirm")
    elif choice == "Submit":
        mime, photo = db.execute("SELECT mime,photo FROM draft_photos WHERE sender=?",
                                 (message["from"],)).fetchone()
        key = db.execute("SELECT coalesce(max(id),0)+1 FROM reports").fetchone()[0]
        description = f"{draft['details']} [WhatsApp photo · #{key}]"
        db.execute("INSERT INTO reports(id,unit,trade,text) VALUES(?,?,?,?)",
                   (key, draft["room"], draft["trade"], description))
        db.execute("INSERT INTO attachments VALUES(?,?,?)", (key, mime, photo))
        db.execute("INSERT INTO residents VALUES(?,?)", (key,message["from"]))
        draft.clear()
        return say(f"Repair #{key} is logged with your photo. Send Status #{key} for updates, or Tickets for your latest repairs.")
    elif choice == "Start over":
        draft.clear()
        return say("Take or attach a new photo to start again.")
    return menu(f"Review your report\n{draft['room']} · {draft['trade']}\n{draft['details']}\nPhoto attached",
                ["Submit", "Start over"])


def handle(db, message, rooms, send, download=fetch_photo):
    sender, mid = message["from"], message["id"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT payload,sent FROM replies WHERE mid=?", (mid,)).fetchone()
        if previous:
            if previous[1]:
                return
            reply = json.loads(previous[0])
        else:
            row = db.execute("SELECT state FROM drafts WHERE sender=?", (sender,)).fetchone()
            draft = json.loads(row[0]) if row else {}
            reply = advance(db, draft, message, rooms, download)
            if draft:
                db.execute("INSERT OR REPLACE INTO drafts VALUES(?,?)", (sender, json.dumps(draft)))
            else:
                db.execute("DELETE FROM drafts WHERE sender=?", (sender,))
                db.execute("DELETE FROM draft_photos WHERE sender=?", (sender,))
            db.execute("INSERT INTO replies(mid,payload) VALUES(?,?)", (mid, json.dumps(reply)))
    send({"messaging_product": "whatsapp", "to": sender, **reply})
    with db:
        db.execute("UPDATE replies SET sent=1,payload='' WHERE mid=?", (mid,))


def send_reply(payload):
    with api(graph(os.environ["WA_PHONE_ID"] + "/messages"), payload):
        pass


class Webhook(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        # Verification requests include the private verify token in their query string.
        self.log_message("%s %s", self.command, code)

    def do_GET(self):
        url = urlsplit(self.path)
        params = parse_qs(url.query)
        if (url.path != "/webhook" or params.get("hub.mode") != ["subscribe"]
                or params.get("hub.verify_token") != [os.environ["WA_VERIFY_TOKEN"]]
                or not params.get("hub.challenge")):
            return self.send_error(403)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(params["hub.challenge"][0].encode())

    def do_POST(self):
        if self.path != "/webhook":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_error(400)
        if not 0 < size <= 4_000_000:
            return self.send_error(413)
        body = self.rfile.read(size)
        signature = hmac.new(os.environ["WA_APP_SECRET"].encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest("sha256=" + signature, self.headers.get("X-Hub-Signature-256", "")):
            return self.send_error(403)
        try:
            for entry in json.loads(body).get("entry", []):
                for change in entry.get("changes", []):
                    value = change["value"]
                    if value.get("metadata", {}).get("phone_number_id") == os.environ["WA_PHONE_ID"]:
                        for message in value.get("messages", []):
                            handle(self.server.db, message, self.server.rooms, send_reply)
        except Exception as error:
            self.log_message("Webhook processing failed (%s)", type(error).__name__)
            return self.send_error(503)
        self.send_response(200)
        self.end_headers()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="repairs.sqlite")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--rooms", default="A-101,A-102,B-201,B-204,C-301")
    args = parser.parse_args()
    rooms = [room.strip().upper() for room in args.rooms.split(",")]
    if not 1 <= len(rooms) <= 10 or not all(UNIT.fullmatch(room) for room in rooms):
        parser.error("Supply 1–10 comma-separated rooms like B-204")
    for name in ("WA_TOKEN", "WA_PHONE_ID", "WA_APP_SECRET", "WA_VERIFY_TOKEN", "WA_VERSION"):
        if not os.getenv(name):
            parser.error("Missing environment variable " + name)
    with HTTPServer(("127.0.0.1", args.port), Webhook) as server, closing(sqlite3.connect(args.db)) as server.db:
        setup(server.db)
        server.rooms = rooms
        print(f"RepairDesk listening on http://127.0.0.1:{args.port}/webhook", flush=True)
        server.serve_forever()
