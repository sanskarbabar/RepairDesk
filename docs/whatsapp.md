# Optional WhatsApp integration

### Try both roles offline

Run `python -m examples.resident_demo` and, in another terminal in the same directory, `python repairdesk.py --db demo.sqlite`. The resident simulator uses the same conversation handler as the webhook and saves to a separate demo database. Attach a JPEG or PNG, click through the choices, and submit. In the coordinator window click **Refresh**, select the report, and click **Start work**. In the resident window send `Status #1` (substitute your ticket number) to see the timestamped history. Resolve it in the coordinator window, then send `Reopen #1` as the resident and refresh the queue. **My tickets** shows the latest ten tickets from this chat.

Tracking works for tickets submitted through resident intake after installing this version. Earlier tickets remain in the coordinator queue. The same tracking commands work in live WhatsApp.

Residents message your WhatsApp Business number, take or attach a JPEG or PNG, choose a room (or type one like B-204), choose a repair type, describe the issue, and tap **Submit**. A ticket number confirms that both the photo and details are saved. **Cancel** discards a draft. The coordinator opens RepairDesk against the same database, clicks **Refresh**, selects the ticket, and uses **Save photo** to retrieve the original image.

1. Configure a Meta app with WhatsApp Cloud API and a sending phone number. For a test number, add the demo resident as an allowed recipient.
2. Set these environment variables in the bot process: `WA_TOKEN` (access token with WhatsApp messaging permission), `WA_PHONE_ID` (phone number ID), `WA_APP_SECRET` (Meta app secret), `WA_VERIFY_TOKEN` (a private value you choose), and `WA_VERSION` (the supported Graph API version shown in your app, including the v prefix).
3. Run `python -m repairdesk_app.whatsapp --rooms A-101,B-204,C-301`. Supply up to ten room shortcuts. Residents can enter another room manually. Run `python repairdesk.py` in a second terminal from the same directory, or pass the same absolute `--db` path to both processes.
4. Route a public HTTPS endpoint to the local listener on port 8080. In Meta's WhatsApp webhook configuration, enter its `/webhook` URL and the same verify token, subscribe to the `messages` field, and ensure the app is subscribed to your WhatsApp Business Account. Keep the bot and HTTPS endpoint running.
5. From a resident phone, send a photo to the configured number. Finish the prompts, then check the ticket and attachment on the desktop.

Run `python -m unittest tests.test_whatsapp` for an offline check of the conversation, attachment storage, cancellation, and retry handling. This uses simulated WhatsApp messages. The live webhook verifies Meta's request signature. Drafts and attachments are stored inside the local SQLite database, which should stay outside the public repository.
