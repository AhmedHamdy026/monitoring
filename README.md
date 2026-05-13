# Internal Network Monitor

A small Windows-friendly Python desktop app for monitoring internal network
devices by IP address.

It is designed for small internal networks where you need quick visibility into
routers, servers, NAS devices, firewalls, and other IP-based devices. The app
starts scanning automatically, shows live online/offline status, plays alert
sounds, stores activity logs, and can send notifications through Email,
Telegram, WhatsApp/Twilio, or a webhook.

## Features

- Add devices by name and IP address.
- Add new devices and update selected devices with separate buttons.
- Poll devices with `ping`.
- Wait for a configurable number of consecutive failed checks before marking a
  device offline.
- Send WhatsApp alerts to one or more numbers per device.
- Play an MP3 or WAV sound when a device goes offline.
- Choose per device whether to send Email, WhatsApp, both, or neither.
- Choose per device whether to send Telegram alerts.
- Keep timestamped activity logs in the app and in daily files under `logs`.
- Store devices and settings in `network_monitor_config.json`.
- Uses only the Python standard library.

## Run

Clone or download the project, then open PowerShell in the project folder.

```powershell
py .\network_monitor.py
```

You can also double-click `run_monitor.bat`.

If `py` is not found, install Python 3 from python.org and make sure the Python
launcher is installed.

The app creates `network_monitor_config.json` locally when you save settings.
This file is intentionally ignored by Git because it can contain passwords,
tokens, device IPs, and notification recipients.

## Email setup

Open the Email tab and enter:

- SMTP host, such as `smtp.gmail.com`.
- SMTP port, usually `587`.
- SMTP username and password.
- From email.
- Keep TLS enabled for most providers.

For Gmail, use an app password instead of your normal account password.

## WhatsApp setup

The app supports two approaches:

- `webhook`: Sends JSON to your own automation URL, such as n8n, Make, Zapier,
  or a small WhatsApp API service. The JSON fields are `to`, `message`,
  `device_name`, `ip`, and `happened_at`.
- `twilio`: Sends a WhatsApp message through Twilio. Use WhatsApp number format
  like `whatsapp:+201001234567` for each device recipient.

For multiple WhatsApp recipients on one device, separate numbers with commas or
new lines, for example:

```text
whatsapp:+201001111111, whatsapp:+201002222222
```

## Telegram setup

1. Open Telegram and search for `@BotFather`.
2. Send `/newbot`.
3. Choose a bot name and username.
4. Copy the bot token from BotFather.
5. Open the app, go to the Telegram tab, paste the bot token, then click `Save`.
6. Send any message to your new bot from the Telegram chat that should receive alerts.
7. In a browser, open:

```text
https://api.telegram.org/botYOUR_BOT_TOKEN/getUpdates
```

8. Find `chat":{"id":...}` in the response and copy that number.
9. In the app, select a device, enable `Send Telegram alert for this device`, paste the chat ID, then click `Update`.
10. Click `Test Telegram`.

For groups, add the bot to the group, send a message in the group, then use
`getUpdates` the same way. Group chat IDs often start with `-`.

## Sound

Choose an offline `.mp3` or `.wav` file for each device. If no offline file is
chosen, Windows plays the default warning sound. The offline alert repeats while
the device is offline, then stops automatically when the device comes back
online or when monitoring is stopped. If multiple devices are offline, their
offline sounds are played one after another in a rotating queue instead of
playing over each other.

You can also choose a separate online `.mp3` or `.wav` file. It plays one time
only when the device changes from Offline to Online. If no online file is chosen,
the app stays silent when the device comes back online.

## Notes

- The alert fires when a device is offline on the first check if the Monitor tab
  option is enabled, and whenever a device changes from Online to Offline.
- Passwords and tokens are saved in plain text in `network_monitor_config.json`.
  Keep the folder private.
