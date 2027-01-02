# RepairDesk

[![Tests](https://github.com/sanskarbabar/RepairDesk/actions/workflows/tests.yml/badge.svg)](https://github.com/sanskarbabar/RepairDesk/actions/workflows/tests.yml)

Residents scan a flat's QR code, describe a maintenance problem in their own language, and review the English description before sending it. The coordinator sees a short issue summary and can move the ticket from **New** to **In progress** to **Resolved**. Residents scan again to check progress.

**Homingo Hack Days · LLM apps · C2: Voice is the interface**

[Watch the 90-second narrated product demo (1080p MP4)](https://raw.githubusercontent.com/sanskarbabar/RepairDesk/main/docs/media/RepairDesk-demo.mp4). At 0:30, the resident page shows its recording controls and Marathi language option. The narrated walkthrough then follows a typed plumbing report through resolution. English captions are available.

## Run on Windows

Use Python 3.12 with Tkinter. Run the commands from the repository root. Both windows must use the same database. RepairDesk creates it on first launch.

1. Install the app dependencies.

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. For microphone input, install the speech dependencies and download the multilingual Whisper large-v3 model once (about 3 GB). Typed reports and photos work without this step. An existing laptop setup can reuse its local model and speech libraries.

   ```powershell
   python -m pip install -r requirements-voice.txt
   python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-large-v3', local_dir='.voice_model_large')"
   ```

3. Start the HTTPS server. Replace the example IP with the laptop's Wi-Fi IPv4 address from `ipconfig`. Keep this terminal open.

   ```powershell
   python building_server.py --ip 192.168.1.8 --db demo.sqlite
   ```

4. Open a second terminal in the same folder and start the coordinator.

   ```powershell
   python repairdesk.py --db demo.sqlite
   ```

## Try a repair from a phone

1. Connect the phone and laptop to the same trusted Wi-Fi. For this local HTTPS demo, install the **public** `RepairDesk-CA.cer` printed by the server as a trusted CA certificate on your own test phone. On Android, search Settings for **Install a certificate** and choose **CA certificate**. Keep the private keys on the laptop.
2. In the coordinator window, choose **Add resident**, enter a name and flat, and save the QR PDF. Scan it with the phone. For a shared flat card, open [room QR cards](https://127.0.0.1:8443/cards) on the server laptop.
3. Choose a category and spoken language. Tap **Start recording**, describe the issue, then tap **Stop recording**. Review the description, optionally add a photo, and submit. Speech processing runs locally on the CPU and can take several minutes.
4. The request appears in the coordinator within a few seconds. Select it to see the full description and photo, then choose **Start work** or **Mark resolved**. Rescan the QR on the phone to see the updated status. If a resolved problem comes back, the resident can tap **Reopen this request** on its progress page, or the coordinator can select it and choose **Reopen**.

Personal QR codes link reports to a registered resident. Shared flat cards keep a browser-specific history. Every card link contains a private key, so knowing a flat number or being on the Wi-Fi is not enough to report a repair or use voice. Cards printed before this change need to be reprinted from the cards page, which opens only on the server laptop. SQLite stores tickets, resident links, photos, and status changes locally. Recorded audio is processed in memory.

To keep one device or card from tying up the laptop, the server limits requests per device (120 a minute), recordings per card (6 every 10 minutes, about one minute each), voice jobs (one running and two waiting), and new requests per flat (10 a day). The HTTPS server also caps connections per device.

## Repository guide

| Location | Contents |
| --- | --- |
| [repairdesk_app/](repairdesk_app/) | Coordinator window, database setup, mobile intake, voice processing, usage limits, HTTPS server, and WhatsApp handler |
| [examples/](examples/) | Offline resident simulator and sample repair photo |
| [tests/](tests/) | Automated checks for the coordinator window, voice intake, card access, usage limits, urgency, trade sorting, ticket submission, tracking, reopening, and retries |
| [docs/whatsapp.md](docs/whatsapp.md) | Optional WhatsApp setup and offline walkthrough |
| [requirements.txt](requirements.txt) · [requirements-voice.txt](requirements-voice.txt) | App dependencies and optional speech dependencies |

For a text-only trial on the laptop, run `python -m repairdesk_app.mobile --db demo.sqlite` and open [local QR cards](http://127.0.0.1:8081/cards). To run the automated checks, use `python -m unittest discover -v`. They cover the path from a phone report through the coordinator window to the resident's progress page. To include the real speech model on Windows, set `REPAIRDESK_VOICE_TEST=1` first; this can take a few minutes.

The repository contains the application source, tests, and demo asset. Each installation creates its own database and TLS files. Downloaded models, local libraries, credentials, and resident records stay outside Git.
