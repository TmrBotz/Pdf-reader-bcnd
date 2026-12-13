# PDF library backend (Telegram -> website)

## How PDFs are added (cover + PDF)
In every `AUTH_CHANNEL` post **two messages, in this order**:

1. the **cover photo** (any picture)
2. the **PDF** right after it, with its caption

The bot looks at the message just before each PDF. If it is a picture, it becomes the cover.
The photo itself is never saved as a separate item. No photo before the PDF = default cover.

- **Title** = the PDF caption. No caption = the original file name (without `.pdf`).
- **Collections** are made from the title with `COLLECTIONS` in the config (see `sample_config.env`).
- Only PDFs are stored. Other files in the channel are ignored.

## Admin panel (`/admin`) > Files
- **Cover**: upload / replace the cover of any PDF (JPG, PNG or WebP, max 2 MB, big photos are shrunk in the browser), or remove it (default cover).
- **Edit** title / collections, **Delete** one or many PDFs.

## Endpoints
| Path | Use |
|---|---|
| `/api/media`, `/api/search/`, `/api/id/<id>`, `/api/collections` | JSON for the website |
| `/pdf/<id>/<name>` | PDF shown inline, with Range support (the online reader uses it) |
| `/dl/<id>/<name>` | PDF as a download (attachment, Hindi/any file name works) |
| `/thumb/<id>` | Cover: admin upload > channel photo > Telegram's own thumbnail > default |

## Notes
- Allowed website addresses are set in Admin > Access (`FRONTEND_URLS`). Cross-site reading of `Content-Range` is allowed for the reader.
- If direct links (download managers, "open in new tab" without Referer) are blocked, set `ALLOW_EMPTY_REFERER = "True"`.

---

## Easily Deploy to Heroku

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/drive/1s86kjrlOsdTos0M0BStvKmUiOovHoVjK)

## Admin panel

Open `https://<your-domain>/admin` and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.

| Section | What you can change |
| --- | --- |
| Overview | uptime, bots, file counts, quick actions |
| Media | search, edit title/collections, delete, bulk actions |
| Collections | keyword/regex rules, default collection, re-apply to old files |
| Bot | caption prefix/suffix, block forwarding, delete timer, messages, owner, source channels, bot token, API id/hash, extra bots |
| Force subscribe | many channels, **Normal** or **Request** mode, invite links, on/off |
| Access | frontend-only access (allowed sites), page-size cap, thumbnail cache |
| Site users | create, set expiry, reset password, delete |
| System | restart, update and restart, admin account, logs |

Settings are stored in MongoDB (`settings` collection) and apply immediately. Bot token, API id/hash and extra bots are read at startup, so restart after changing them. Anything you never touch keeps coming from the environment.

### Frontend-only access
Requests must come from a site listed under **Access** (`Origin`, or `Referer` for images and video tags). Other sites get `403`. The home page `/` and `/admin` are not blocked. This stops other websites in a browser; a script that fakes headers is not stopped by header checks.

### Force subscribe
Add the bot as admin to each channel (with the "Invite users" right), then add the channel in the panel. In **Request** mode a pending join request counts as joined.
