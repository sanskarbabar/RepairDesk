"""Room QR cards and resident intake. Only someone holding a card can open its form."""
import argparse
import hashlib
import hmac
import re
import secrets
import sqlite3
from contextlib import closing
from io import BytesIO

from werkzeug.exceptions import HTTPException
from flask import Flask, abort, jsonify, make_response, redirect, render_template_string, request, url_for
from PIL import Image, UnidentifiedImageError
from reportlab.graphics.barcode import createBarcodeDrawing
from repairdesk_app.coordinator import TRADES, UNIT, card_owner, change_status, init_db, issue_summary
from repairdesk_app.limits import RateLimiter, Slots
from repairdesk_app.voice import LANGUAGES, VoiceError, Whisper

REQUESTS_PER_MINUTE = 120  # per device
RECORDINGS_PER_10_MINUTES = 6  # per card
VOICE_JOBS = 3  # one running and two waiting, at most one per card
REPORTS_PER_DAY = 10  # per flat


CATEGORY_PATHS = {
    "Plumbing": "M7 4h8 M11 3v5 M3 9v7 M3 11h5l2-2h4l2 2h2a3 3 0 0 1 3 3v2h-5v-1h-4l-2 1H3 M19 18s-1.5 1.8-1.5 2.7a1.5 1.5 0 0 0 3 0C20.5 19.8 19 18 19 18Z",
    "Electrical": "M9 18v-1c0-2-3.5-3.4-3.5-7a6.5 6.5 0 0 1 13 0c0 3.6-3.5 5-3.5 7v1Z M10 21h4 M10 10l2 2 2-2 M12 12v5",
    "Lift service": "M4 8h16v13H4Z M12 9v11 M6 5l2-2 2 2 M8 3v3 M14 4l2 2 2-2 M16 3v3",
    "Other": "M14 7a5 5 0 0 0-6 6L3.5 17.5a2.1 2.1 0 0 0 3 3L12 15a5 5 0 0 0 6-6l-3 3-3-3 3-3Z",
}

STYLE = """<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=DM+Serif+Text&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5ef;color:#183b31;font:16px 'DM Sans',sans-serif}
main{max-width:520px;margin:auto;padding:26px 22px 48px}small.brand{font-weight:700;letter-spacing:.02em;font-size:17px}
.brandmark{display:inline-grid;place-items:center;width:34px;height:34px;border-radius:11px;background:#184f3d;color:#fff;margin-right:9px}
.hero{margin:36px 0 25px}h1{font:normal 36px/1.08 'DM Serif Text',serif;letter-spacing:-.025em;margin:10px 0}
.subtitle{color:#64776c;line-height:1.5;margin:0}.badge{display:inline-block;background:#dcece0;color:#245d40;padding:7px 12px;border-radius:30px;font-size:13px;font-weight:700}
.panel{background:#fff;border:1px solid #e3e9df;border-radius:22px;padding:22px;box-shadow:0 12px 35px #2348300a}
.legend{display:block;font-weight:700;margin:0 0 10px}.section{margin-bottom:24px;min-width:0}.hint{color:#63756a;font-size:13px;line-height:1.5}
.choices{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.choice{position:relative}.choice input{position:absolute;opacity:0}.choice>span{display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:12px;border:1px solid #dbe5db;border-radius:13px;font-size:14px;font-weight:700;cursor:pointer}
.choice svg{display:block;width:38px;height:38px;padding:7px;border-radius:11px;background:#e0f0fa;color:#23638b}.choice:nth-child(2) svg{background:#fff0cf;color:#885800}.choice:nth-child(3) svg{background:#ede7fc;color:#624595}.choice:nth-child(4) svg{background:#e6eeec;color:#45665b}
.choice input:checked+span{border-color:#26734e;background:#e8f4ea;color:#185637;box-shadow:inset 0 0 0 1px #26734e}.choice input:focus-visible+span{outline:3px solid #92c9a3}
.icon{font-size:21px}.field{width:100%;font:inherit;color:inherit;border:1px solid #dbe5db;border-radius:13px;padding:14px;background:#fafcf9}
textarea{resize:vertical;min-height:110px}.field:focus{outline:2px solid #7dbb94;border-color:transparent}.counter{text-align:right;font-size:12px;color:#75877a;margin-top:5px}
.upload{position:relative;display:block;border:1px dashed #9ab6a1;border-radius:14px;padding:18px;background:#f6faf6;text-align:center;color:#245c3e;cursor:pointer;font-weight:700}
.upload input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.upload small{display:block;font-weight:400;color:#718176;margin-top:4px}
.preview{display:none;width:100%;max-height:220px;object-fit:cover;border-radius:12px;margin-top:12px}
button{width:100%;border:0;border-radius:13px;background:#17563e;color:white;font:700 16px 'DM Sans',sans-serif;padding:16px;cursor:pointer}
button:disabled{opacity:.65}.foot{color:#7b8a7e;font-size:12px;text-align:center;margin:18px 0 0}
.status{display:flex;gap:14px;align-items:center;background:#edf6ee;border-radius:16px;padding:17px;margin:20px 0}.status-icon{display:grid;place-items:center;background:#d5ead8;border-radius:50%;width:44px;height:44px;font-size:22px}.status strong{display:block}.status small{color:#62796a}
.steps{list-style:none;padding:0;margin:25px 0}.steps li{position:relative;padding:0 0 22px 36px;color:#829087}.steps li:before{content:'';position:absolute;left:5px;top:4px;width:12px;height:12px;border:2px solid #c5d2c6;border-radius:50%;background:white}.steps li:not(:last-child):after{content:'';position:absolute;left:12px;top:21px;width:2px;height:26px;background:#dce6dc}.steps li.done{color:#20583b;font-weight:700}.steps li.done:before{background:#2b8052;border-color:#2b8052}
.new-request,.progress-link{display:flex;align-items:center;justify-content:space-between;min-height:48px;text-decoration:none;font-weight:700}
.new-request{padding:12px 18px;background:#184f3d;color:white;border-radius:14px;margin-bottom:20px}.new-request span{font-size:22px}
.request-card{background:white;border:1px solid #dbe5dc;border-radius:18px;padding:16px 18px 0;margin-bottom:12px;box-shadow:0 3px 14px #173e3109}
.request-meta{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;color:#526558}.request-card h2{margin:14px 0 16px;font-size:20px;line-height:1.28;overflow-wrap:anywhere}
.request-state{border-radius:20px;padding:5px 10px;font-size:12px;font-weight:700;color:#275f83;background:#e5f2fa}.request-state[data-status="In progress"]{background:#fff1cf;color:#795500}.request-state[data-status="Resolved"]{background:#dff1e5;color:#245f40}
.progress-link{border-top:1px solid #e3eae4;color:#205a40;font-size:14px}.progress-link span{font-size:20px}
@media print{body{background:white}button{display:none}main{max-width:none}.panel{box-shadow:none}}
</style>"""


CARDS_PAGE = """<style>
main{max-width:1180px}.hero{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:22px}.hero h1{margin:0 0 8px}
.tools{display:flex;gap:10px;flex:0 1 410px}.tools .field{flex:1;min-width:0}.tools button{width:auto;white-space:nowrap;padding:14px 20px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:20px;margin:0;padding:0;list-style:none}
.qr-card{display:flex;flex-direction:column;background:#fff;border:1px solid #dbe5dc;border-radius:22px;overflow:hidden;text-align:center;box-shadow:0 3px 14px #173e3109;transition:transform .2s ease,box-shadow .2s ease,border-color .2s ease}
.qr-card:hover,.qr-card:focus-within{transform:translateY(-4px);border-color:#9fc4aa;box-shadow:0 16px 34px #17563e1f}
.qr-card[hidden]{display:none}.flat{background:#184f3d;color:#fff;padding:15px 16px 14px}.flat small{display:block;font-size:13px;color:#c9e2d2}
.flat h2{font:normal 30px/1.1 'DM Serif Text',serif;margin:2px 0 0;overflow-wrap:anywhere}.qr-card img{display:block;width:100%;max-width:200px;aspect-ratio:1;margin:18px auto 10px}
.scan{font-weight:700;margin:0 16px 4px}.local{color:#5c6f63;font-size:14px;line-height:1.55;margin:0 16px 16px}.local span{display:block}
.qr-card button{margin-top:auto;border-radius:0;background:#edf6ee;color:#185637;font-size:14px;min-height:46px;padding:12px;transition:background .2s ease}.qr-card button:hover{background:#dcece0}
button:focus-visible{outline:3px solid #7dbb94;outline-offset:-3px}.tools button:hover{background:#1f6b4e}.note{margin:26px 0 0;overflow-wrap:anywhere}.none{text-align:center;padding:50px 0;color:#63756a}
@media (max-width:560px){.tools{flex:1 1 100%}.cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.qr-card img{width:calc(100% - 24px)}.flat h2{font-size:24px}}
@media (prefers-reduced-motion:reduce){.qr-card,.qr-card button{transition:none}.qr-card:hover,.qr-card:focus-within{transform:none}}
@media print{@page{size:A4;margin:12mm}main{padding:0}.brand,.hero,.note,.none{display:none}.cards{display:block;font-size:0;orphans:1;widows:1}
.qr-card{display:inline-block;width:calc(50% - 5mm);margin:0 2.5mm 4mm;break-inside:avoid;box-shadow:none;border:1px dashed #8a998f;border-radius:0;font-size:16px;transform:none}
.flat{background:#fff;color:#183b31;padding:3mm 0 0}.flat small{color:#526558}.qr-card img{width:47mm;max-width:none;margin:0 auto}.local{margin-bottom:3mm}.qr-card button{display:none}
.printing-one .qr-card:not(.chosen){display:none}}
</style>
<header class=hero><div><h1>{{title}}</h1><p class=subtitle>Place a card in each flat for quick repair requests. <span id=shown aria-live=polite>{{rooms|length}} card{{'' if rooms|length == 1 else 's'}}</span></p></div>
<div class=tools><input class=field id=find type=search placeholder="Find a flat" aria-label="Find a flat" autocomplete=off>
<button type=button id=print-all>Print cards</button></div></header>
<ul class=cards>{% for room in rooms %}<li class=qr-card data-room="{{room}}"><div class=flat><small>Flat</small><h2>{{room}}</h2></div>
<img alt="Repair request QR code for flat {{room}}" src="{{url_for('qr',room=room)}}">
<p class=scan>Scan to report a repair</p><p class=local><span lang=mr>दुरुस्तीसाठी स्कॅन करा</span><span lang=hi>मरम्मत के लिए स्कैन करें</span></p>
<button type=button aria-label="Print the card for flat {{room}}">Print this card</button></li>{% endfor %}</ul>
<p class=none id=none hidden>No flat matches that search.</p>
<p class="hint note">These cards open {{address}}. If the laptop's Wi-Fi address changes, print them again.</p>
<script>
const cards=[...document.querySelectorAll('.qr-card')], find=document.getElementById('find'), plain=text=>text.toLowerCase().replace(/[^a-z0-9]/g,'');
find.addEventListener('input',()=>{const wanted=plain(find.value);let shown=0;
  cards.forEach(card=>{card.hidden=!plain(card.dataset.room).includes(wanted);shown+=!card.hidden;});
  document.getElementById('shown').textContent=shown+(shown===1?' card':' cards');document.getElementById('none').hidden=shown>0;});
document.getElementById('print-all').addEventListener('click',()=>window.print());
cards.forEach(card=>card.querySelector('button').addEventListener('click',()=>{
  document.body.classList.add('printing-one');card.classList.add('chosen');window.print();}));
window.addEventListener('afterprint',()=>{document.body.classList.remove('printing-one');cards.forEach(card=>card.classList.remove('chosen'));});
</script>"""


def app_for(database, rooms, base, voice=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
    voice = voice or Whisper()
    device_requests = RateLimiter(REQUESTS_PER_MINUTE, 60)
    card_recordings = RateLimiter(RECORDINGS_PER_10_MINUTES, 600)
    voice_jobs = Slots(VOICE_JOBS)
    with closing(sqlite3.connect(database)) as db, db:
        init_db(db)
        db.execute("INSERT OR REPLACE INTO intake_settings(key,value) VALUES('base_url',?)", (base.rstrip("/"),))
        db.execute("INSERT OR IGNORE INTO intake_settings(key,value) VALUES('card_secret',?)", (secrets.token_urlsafe(32),))
        card_secret = db.execute("SELECT value FROM intake_settings WHERE key='card_secret'").fetchone()[0]

    def room_key(room):
        return hmac.new(card_secret.encode(), room.encode(), hashlib.sha256).hexdigest()[:32]

    def laptop_only():
        # The Host check keeps cards private when a tunnel forwards public requests to this port.
        if (request.remote_addr not in ("127.0.0.1", "::1")
                or request.host.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost", "[::1]")):
            abort(403)

    @app.before_request
    def limit_device():
        # The laptop's cards page loads one QR image per flat, which can exceed the limit in a large building.
        if request.endpoint != "qr" and not device_requests.allow(request.remote_addr):
            abort(429, "Too many requests from this device. Wait a minute and try again.")

    @app.errorhandler(HTTPException)
    def show_error(error):
        if request.path.endswith("/transcribe"):
            return jsonify(error=error.description), error.code
        return page("Something went wrong", """<div class=hero><h1>{{title}}</h1>
        <p class=subtitle>{{message}}</p></div>""", message=error.description), error.code

    def known_room(room):
        if room in rooms:
            return True
        with closing(sqlite3.connect(database)) as db:
            return bool(db.execute("SELECT 1 FROM resident_cards WHERE room=? LIMIT 1", (room,)).fetchone())

    @app.route("/resident/<card>", methods=["GET", "POST"])
    def resident_card(card):
        with closing(sqlite3.connect(database)) as db:
            row = db.execute("SELECT room FROM resident_cards WHERE card=?", (card,)).fetchone()
        if not row:
            abort(404)
        return resident_intake(row[0], card)

    def page(title, template, **values):
        return render_template_string("<!doctype html><html lang=en><title>RepairDesk</title>" + STYLE +
                                      "<main><small class=brand><span class=brandmark>✦</span>RepairDesk</small>" +
                                      template + "</main></html>", title=title, **values)

    @app.get("/cards")
    def cards():
        laptop_only()
        with closing(sqlite3.connect(database)) as db:
            card_rooms = sorted(set(rooms).union(row[0] for row in db.execute("SELECT DISTINCT room FROM resident_cards")))
        return page("Room QR cards", CARDS_PAGE, rooms=card_rooms, address=base)

    @app.get("/qr/<room>")
    def qr(room):
        laptop_only()
        if not known_room(room):
            abort(404)
        drawing = createBarcodeDrawing("QR", value=base + url_for("intake", room=room, key=room_key(room)), width=220, height=220)
        response = make_response(drawing.asString("svg"))
        response.mimetype = "image/svg+xml"
        return response

    @app.route("/room/<room>", methods=["GET", "POST"])
    def outdated_card(room):
        return page("Card needs replacing", """<div class=hero><h1>{{title}}</h1>
        <p class=subtitle>This QR card is no longer valid. Ask your building coordinator for a new one.</p></div>"""), 403

    def check_room(room, key):
        if not hmac.compare_digest(key.encode(), room_key(room).encode()) or not known_room(room):
            abort(404)

    @app.route("/room/<room>/<key>", methods=["GET", "POST"])
    def intake(room, key):
        check_room(room, key)
        return resident_intake(room)

    def resident_intake(room, card=None):
        device = request.cookies.get("repairdesk_device", "")
        new_device = not re.fullmatch(r"[A-Za-z0-9_-]{43}", device)
        if new_device:
            device = secrets.token_urlsafe(32)
        owner = card_owner(card) if card else hashlib.sha256(("device:" + device).encode()).hexdigest()

        def finish(response):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            if not card and new_device:
                response.set_cookie("repairdesk_device", device, max_age=365*86400,
                                    secure=request.is_secure, httponly=True, samesite="Lax")
            return response

        if request.method == "GET":
            if request.args.get("new") != "1":
                with closing(sqlite3.connect(database)) as db:
                    rows = db.execute("""SELECT m.token,r.id,r.status,r.text FROM receipt_history h
                        JOIN mobile_receipts m ON m.token=h.token JOIN reports r ON r.id=m.report_id
                        WHERE h.owner=? AND r.unit=? ORDER BY r.id DESC""", (owner, room)).fetchall()
                if rows:
                    return finish(make_response(page("Your requests", """
                    <div class=hero><span class=badge>Flat {{room}}</span><h1>Your requests</h1></div>
                    <a class=new-request href="?new=1">Report a new issue<span aria-hidden=true>＋</span></a>
                    {% for token,number,status,summary in tickets %}<article class=request-card>
                    <div class=request-meta><small>Repair #{{number}}</small><span class=request-state data-status="{{status}}">{{status}}</span></div>
                    <h2>{{summary}}</h2><a class=progress-link href="{{url_for('receipt',token=token)}}" aria-label="View progress for repair {{number}}">View progress<span aria-hidden=true>→</span></a></article>{% endfor %}
                    """, room=room, tickets=[(t,i,s,issue_summary(r)) for t,i,s,r in rows])))
            response = make_response(page("Report a repair", """
            <div class=hero><span class=badge>⌂ &nbsp; Flat {{room}}</span><h1>Let's get it<br>fixed.</h1>
            <p class=subtitle>Tell us what needs attention and we'll get it to the right person.</p></div>
            <form class=panel method=post enctype="multipart/form-data" id=repair-form><input type=hidden name=token value="{{token}}">
            <fieldset class=section style="border:0;padding:0"><legend class=legend>What needs attention?</legend>
            <div class=choices>{% for t,icon in trades %}<label class=choice><input type=radio name=trade value="{{t}}" {% if loop.first %}checked{% endif %}>
            <span><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="{{icon}}"/></svg>{{t}}</span></label>{% endfor %}</div></fieldset>
            <div class=section><span class=legend>Describe it by voice</span>
            <label class=hint for=language>Spoken language</label>
            <select id=language class=field style="margin:8px 0 12px">
            <option value=auto>Detect automatically</option><option value=mr>मराठी · Marathi</option>
            <option value=hi>हिन्दी · Hindi</option><option value=ta>தமிழ் · Tamil</option>
            <option value=te>తెలుగు · Telugu</option><option value=en>English</option></select>
            <button type=button id=record style="background:#dcece0;color:#185637">🎙 &nbsp; Start recording</button>
            <p class=hint id=voice-status aria-live=polite>Speak about the issue, then tap Stop. Audio is processed on the coordinator's laptop.</p>
            <div id=original-wrap hidden><label class=legend for=original>What we heard</label>
            <textarea id=original class=field readonly rows=3></textarea>
            <p class=hint>Check this against what you said. Record again if it is incorrect.</p></div></div>
            <div class=section><label class=legend for=details>Review your description</label>
            <textarea class=field id=details name=details required maxlength=700 placeholder="Where is the issue, and what happened?"></textarea>
            <div class=counter><span id=count>0</span> / 700</div></div>
            <div class=section><label class=legend for=photo>Add a photo <span class=hint>(optional)</span></label>
            <label class=upload for=photo>＋ &nbsp; Take or choose a photo<small id=photo-label>JPEG or PNG · up to 5 MB</small>
            <input id=photo type=file name=photo accept="image/jpeg,image/png" capture=environment></label>
            <img class=preview id=preview alt="Selected repair photo preview"></div>
            <button type=submit id=submit>Send repair request &nbsp; →</button>
            <p class=foot>You'll receive a link to follow your request.</p></form>
            <script>
            const details=document.getElementById('details'), count=document.getElementById('count');
            details.addEventListener('input',()=>count.textContent=details.value.length);
            const recordButton=document.getElementById('record'), voiceStatus=document.getElementById('voice-status'), submit=document.getElementById('submit');
            let recorder, stream, chunks=[], timer;
            async function convert(blob) {
              recordButton.disabled=true; submit.disabled=true; voiceStatus.textContent='Translating on the laptop. This can take a few minutes…';
              const data=new FormData();data.append('audio',blob,'recording');data.append('language',document.getElementById('language').value);
              try {const response=await fetch(location.pathname+'/transcribe',{method:'POST',body:data});
                const result=await response.json();if(!response.ok) throw new Error(result.error);
                document.getElementById('original').value=result.original;
                document.getElementById('original-wrap').hidden=false;
                details.value=result.text;count.textContent=details.value.length;
                voiceStatus.textContent='Check what we heard and the English description before sending.';
              } catch(error){voiceStatus.textContent=error.message || 'Could not process audio. Please type your issue.';}
              finally{recordButton.disabled=false;submit.disabled=false;recordButton.textContent='🎙  Record again';}
            }
            recordButton.addEventListener('click',async()=>{
              if(recorder && recorder.state==='recording'){recorder.stop();return;}
              if(!navigator.mediaDevices || !window.MediaRecorder){voiceStatus.textContent='Live recording needs a secure HTTPS link and a supported browser.';return;}
              try{
                stream=await navigator.mediaDevices.getUserMedia({audio:true});
                chunks=[];recorder=new MediaRecorder(stream);
                recorder.ondataavailable=event=>{if(event.data.size) chunks.push(event.data);};
                recorder.onerror=()=>{voiceStatus.textContent='Recording failed. Please try again.';};
                recorder.onstop=()=>{clearTimeout(timer);stream.getTracks().forEach(track=>track.stop());
                  const blob=new Blob(chunks,{type:recorder.mimeType});if(blob.size) convert(blob);
                  else {submit.disabled=false;recordButton.disabled=false;recordButton.textContent='🎙  Record again';voiceStatus.textContent='No audio captured. Please try again.';}};
                recorder.start();submit.disabled=true;recordButton.textContent='■  Stop recording';
              voiceStatus.textContent='Recording… Speak clearly, then tap Stop.';
                timer=setTimeout(()=>{if(recorder.state==='recording') recorder.stop();},60000);
              }catch(error){if(stream) stream.getTracks().forEach(track=>track.stop());submit.disabled=false;
                voiceStatus.textContent='Could not access the microphone. Allow microphone access and try again.';}
            });
            const photo=document.getElementById('photo'), preview=document.getElementById('preview');
            let previewUrl;
            photo.addEventListener('change',()=>{if(previewUrl) URL.revokeObjectURL(previewUrl);
              const file=photo.files[0]; document.getElementById('photo-label').textContent=file?file.name:'JPEG or PNG · up to 5 MB';
              preview.style.display=file?'block':'none'; if(file){previewUrl=URL.createObjectURL(file);preview.src=previewUrl;}});
            document.getElementById('repair-form').addEventListener('submit',()=>{const button=document.getElementById('submit');button.disabled=true;button.textContent='Sending…';});
            </script>""", room=room, token=secrets.token_urlsafe(32),
            trades=CATEGORY_PATHS.items()))
            return finish(response)
        token = request.form.get("token", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            abort(400)
        trade = request.form.get("trade")
        details = request.form.get("details", "").strip()
        if trade not in [*TRADES, "Other"] or not 1 <= len(details) <= 700:
            abort(400, "Select a repair type and enter up to 700 characters.")
        upload = request.files.get("photo")
        photo = None
        if upload and upload.filename:
            photo = upload.read(5 * 1024 * 1024 + 1)
            if len(photo) > 5 * 1024 * 1024:
                abort(413, "Choose a photo under 5 MB.")
            try:
                with Image.open(BytesIO(photo), formats=["JPEG", "PNG"]) as img:
                    mime = Image.MIME[img.format]
                    img.verify()
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
                abort(400, "Choose a JPEG or PNG photo.")
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM mobile_receipts WHERE token=?", (token,)).fetchone():
                today = db.execute("""SELECT count(DISTINCT r.id) FROM reports r
                    JOIN mobile_receipts m ON m.report_id=r.id JOIN status_history h ON h.report_id=r.id
                    WHERE r.unit=? AND h.status='Open' AND h.changed_at>datetime('now','-1 day')""", (room,)).fetchone()[0]
                if today >= REPORTS_PER_DAY:
                    abort(429, "This flat has reached today's limit for online requests. "
                               "If it is urgent, call your building coordinator.")
                key = db.execute("SELECT coalesce(max(id),0)+1 FROM reports").fetchone()[0]
                db.execute("INSERT INTO reports(id,unit,trade,text) VALUES(?,?,?,?)",
                           (key, room, "Review" if trade == "Other" else trade, f"{details} [Room QR · #{key}]"))
                if photo:
                    db.execute("INSERT INTO attachments VALUES(?,?,?)", (key, mime, photo))
                db.execute("INSERT INTO mobile_receipts VALUES(?,?)", (token, key))
                db.execute("INSERT INTO receipt_history(token,owner) VALUES(?,?)", (token, owner))
        return finish(redirect(url_for("receipt", token=token), code=303))

    @app.post("/room/<room>/<key>/transcribe")
    def transcribe_room(room, key):
        check_room(room, key)
        return transcribe("room:" + room)

    @app.post("/resident/<card>/transcribe")
    def transcribe_resident(card):
        with closing(sqlite3.connect(database)) as db:
            if not db.execute("SELECT 1 FROM resident_cards WHERE card=?", (card,)).fetchone():
                abort(404)
        return transcribe("card:" + card)

    def transcribe(card):
        audio = request.files.get("audio")
        language = request.form.get("language", "auto")
        if language not in LANGUAGES:
            return jsonify(error="Please choose a supported language."), 400
        if not audio or not audio.filename:
            return jsonify(error="Choose an audio recording first."), 400
        data = audio.read()
        if not data:
            return jsonify(error="The recording is empty."), 400
        with voice_jobs.take(card) as free:
            if not free:
                return jsonify(error="Voice is busy right now. Try again in a few minutes or type the issue."), 503
            if not card_recordings.allow(card):
                return jsonify(error="Too many recordings from this card. Please type the issue or try again later."), 429
            try:
                original, text, spoken = voice(data, language)
            except VoiceError as error:
                return jsonify(error=str(error)), 400
            except Exception:
                app.logger.exception("Voice transcription failed")
                return jsonify(error="Voice processing is unavailable. Please try again or type the issue."), 503
        if not original or not text:
            return jsonify(error="No speech found. Try recording again."), 400
        if len(text) > 700:
            return jsonify(error="Recording is too long. Please record a shorter description."), 400
        return jsonify(text=text, original=original, language=spoken)

    @app.get("/ticket/<token>")
    def receipt(token):
        with closing(sqlite3.connect(database)) as db:
            row = db.execute("SELECT id,unit,status FROM reports JOIN mobile_receipts ON report_id=id WHERE token=?",
                             (token,)).fetchone()
        if not row:
            abort(404)
        stage = {"Open": 0, "In progress": 1, "Resolved": 2}.get(row[2], 0)
        badge, heading, message = (
            ("Request received", "We've got it.", "Your repair request has been recorded."),
            ("In progress", "We're on it.", "Work on your repair is under way."),
            ("Resolved", "All fixed.", "This repair has been marked as resolved."))[stage]
        response = make_response(page(f"Repair #{row[0]}", """
        <div class=hero><span class=badge>✓ &nbsp; {{badge}}</span><h1>{{heading}}</h1>
        <p class=subtitle>{{message}}</p></div><div class=panel>
        <div class=status><span class=status-icon>⌂</span><div><small>Flat {{room}} · Repair #{{number}}</small><strong>{{status}}</strong></div></div>
        <strong>Repair progress</strong><ol class=steps>{% for label in ['Open','In progress','Resolved'] %}
        <li class="{{'done' if loop.index0 <= stage else ''}}">{{label}}</li>{% endfor %}</ol>
        <p class=hint>Bookmark this page to check for updates. Refresh to see the latest status.</p>
        <button type=button onclick="location.reload()">Refresh status</button>
        {% if status == 'Resolved' %}<form method=post action="{{url_for('reopen',token=token)}}" style="margin-top:22px">
        <p class=hint>Is the problem still there?</p>
        <button style="background:#dcece0;color:#185637">Reopen this request</button></form>{% endif %}</div>""",
        badge=badge, heading=heading, message=message, token=token,
        room=row[1], number=row[0], status=row[2], stage=stage))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/ticket/<token>/reopen")
    def reopen(token):
        with closing(sqlite3.connect(database)) as db:
            row = db.execute("SELECT report_id FROM mobile_receipts WHERE token=?", (token,)).fetchone()
            if not row:
                abort(404)
            change_status(db, [row[0]], "Open")
        return redirect(url_for("receipt", token=token), code=303)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="repairs.sqlite")
    parser.add_argument("--rooms", default="A-101,B-204,C-301")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--base-url", help="Public HTTPS address, if a tunnel forwards to this port")
    args = parser.parse_args()
    rooms = [room.strip().upper() for room in args.rooms.split(",")]
    if not all(UNIT.fullmatch(room) for room in rooms):
        parser.error("Use room numbers like A-101,B-204")
    base = args.base_url or f"http://127.0.0.1:{args.port}"
    print(f"Print cards at http://127.0.0.1:{args.port}/cards · Card address: {base}", flush=True)
    app_for(args.db, rooms, base.rstrip("/")).run(host="127.0.0.1", port=args.port)
