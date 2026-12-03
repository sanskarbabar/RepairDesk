# RepairDesk

## Report repairs by scanning a room QR

On the coordinator laptop run `python -m pip install -r requirements-mobile.txt`, then
`python mobile_intake.py --rooms A-101,B-204,C-301` with your actual flat numbers.
Open `http://127.0.0.1:8081/cards` on that laptop and print one card per flat.
Connect the phone to the same trusted Wi-Fi, scan the room card, enter the issue,
optionally take a photo, and submit. Save the receipt link to see status changes.
Run `python repairdesk.py` in the same folder and click Refresh to see the ticket.
Both apps default to repairs.sqlite. For the existing demo queue, pass
`--db demo.sqlite` to both. Keep the laptop and server running during the demo.
If the printed phone address is incorrect, supply `--base-url http://YOUR-WIFI-IP:8081`
before printing. Use a stable LAN address for cards you plan to distribute.
Room cards can be used by anyone who can reach the server and are intended for a trusted LAN demo.

### Voice intake

The phone form can upload an audio recording for local speech translation using faster-whisper.
Install the optional dependencies with `python -m pip install --target .voice_deps faster-whisper`.
Download the CTranslate2 multilingual model `Systran/faster-whisper-large-v3` into
`.voice_model_large` before starting the server. It runs on the CPU and may take
several minutes per request, since it transcribes and translates in separate passes.
Residents tap **Start recording**, speak, and tap **Stop recording**. The English
translation appears automatically for review before submission. Audio is processed in memory and is not saved. Accuracy varies
by language and audio quality. This translates speech, it does not summarize it.
Recordings stop after 60 seconds and must be under 6 MB. Phone browsers require a secure
HTTPS origin for microphone access. For a temporary demo, start a Cloudflare Quick Tunnel
to port 8081, then restart the mobile server using `--base-url https://YOUR-TUNNEL.trycloudflare.com`
and print fresh cards. The tunnel exposes the resident form to the internet, so use demo
data. The tunnel address changes when restarted.

A maintenance coordinator can paste a batch of resident messages, route each report to a trade, and track open repairs across apartments. Built for the Homingo Hack Days Automation track.

## Run

Use Python 3.9+ with Tkinter installed. From the project directory run `python repairdesk.py`. Reports are stored in a local SQLite file. The default classifier uses keywords and sends ambiguous reports to Review.

To use a language model, start Ollama locally and run `python repairdesk.py --model MODEL_NAME` with the name of a model installed on your machine. This mode sends report text to the local Ollama service. If classification fails, the batch rolls back and the input remains available.

## Demo walkthrough

1. Click **Load example**, then **Add reports**. Four resident messages appear, sorted by unit and trade.
2. Load and add the example again. The count stays at four because exact repeats are skipped. Differently worded follow-ups stay visible.
3. Select the lift report and click **Resolve selected**. The open count drops to three.
4. Close and reopen the application to show that the queue persists.

Use fictional resident messages for a public demo.

## Demonstrate a shared outage

Click **Load outage demo** and **Add reports**. The lift report mentioning someone inside rises to the top with **Check first**. Three open water-supply complaints from different B-block flats, including “Paani nahi aa raha”, appear as one possible shared issue in the dropdown. Select that view and use **Export view** to save a technician handoff with the affected flats and original reports.

The grouping looks for matching outage symptoms in at least two distinct flats in the same block. It uses open reports regardless of age. Resolving reports recalculates the group. Attention flags use text patterns and need coordinator review.

## WhatsApp resident intake

### Try both roles offline

Run `python resident_demo.py` and, in another terminal in the same directory, `python repairdesk.py --db demo.sqlite`. The resident simulator uses the same conversation handler as the webhook and saves to a separate demo database. Attach a JPEG or PNG, click through the choices, and submit. In the coordinator window click **Refresh**, select the report, and click **Start work**. In the resident window send `Status #1` (substitute your ticket number) to see the timestamped history. Resolve it in the coordinator window, then send `Reopen #1` as the resident and refresh the queue. **My tickets** shows the latest ten tickets from this chat.

Tracking works for tickets submitted through resident intake after installing this version. Earlier tickets remain in the coordinator queue. The same tracking commands work in live WhatsApp.

Residents message your WhatsApp Business number, take or attach a JPEG or PNG, choose a room (or type one like B-204), choose a repair type, describe the issue, and tap **Submit**. A ticket number confirms that both the photo and details are saved. **Cancel** discards a draft. The coordinator opens RepairDesk against the same database, clicks **Refresh**, selects the ticket, and uses **Save photo** to retrieve the original image.

1. Configure a Meta app with WhatsApp Cloud API and a sending phone number. For a test number, add the demo resident as an allowed recipient.
2. Set these environment variables in the bot process: `WA_TOKEN` (access token with WhatsApp messaging permission), `WA_PHONE_ID` (phone number ID), `WA_APP_SECRET` (Meta app secret), `WA_VERIFY_TOKEN` (a private value you choose), and `WA_VERSION` (the supported Graph API version shown in your app, including the v prefix).
3. Run `python whatsapp_bot.py --rooms A-101,B-204,C-301`. Supply up to ten room shortcuts. Residents can enter another room manually. Run `python repairdesk.py` in a second terminal from the same directory, or pass the same absolute `--db` path to both processes.
4. Route a public HTTPS endpoint to the local listener on port 8080. In Meta's WhatsApp webhook configuration, enter its `/webhook` URL and the same verify token, subscribe to the `messages` field, and ensure the app is subscribed to your WhatsApp Business Account. Keep the bot and HTTPS endpoint running.
5. From a resident phone, send a photo to the configured number. Finish the prompts, then check the ticket and attachment on the desktop.

Run `python -m unittest test_whatsapp` for an offline check of the conversation, attachment storage, cancellation, and retry handling. This uses simulated WhatsApp messages. The live webhook verifies Meta's request signature. Drafts and attachments are stored inside the local SQLite database, which should stay outside the public repository.
