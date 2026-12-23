# Running and operating the app

## Appearance

**Light or dark is one setting for all your screens**: the moon/sun button in the app's header, the presenter or the phone remote — or **Settings → Appearance** (System / Light / Dark) — switches the app, the presenter and the phone remote on every open device at once, within a second and without a reload. *System* follows each device's own OS setting. It is kept in `config/config.json` (`appearance`) and pushed with the live state; each browser also caches it (`facilitation-suite.theme`) so a page opens in the right theme with no flash. **Settings → Text size** (Small / Default / Large) scales the app's text on this device only (`facilitation-suite.textsize`). The stage keeps the session's look and sizes, and the players' `/play` page its own light/dark button.

## HTTPS

For the phone remote. `src/remote_bind.py` decides where the app listens, the same rule in every fleet app. With remote access on (the default) and a phone link made, the server listens on every interface over HTTPS: with the Tailscale certificate when `webapp/certificates/` holds one (`& .venv\Scripts\python.exe scripts\gen_tailscale_cert.py` writes a real Let's Encrypt leaf for this PC's tailnet name; ~90 days, renewed at every start by `--check`), otherwise with a self-signed certificate the app makes there once and renews a month before it ends. A phone opens `https://<this PC's address>:8449` and taps **Proceed** on the browser's warning; a self-signed certificate cannot install the page as an app, so the tailnet certificate is preferred where there is a tailnet. Until a phone link exists, with remote access off, or when no certificate can be made, the server listens on `127.0.0.1` over plain HTTP and Settings says which. Other devices always sign in with the phone link; this PC never does: a request counts as this PC only from a loopback peer (or the PC's own address) carrying none of the headers a reverse proxy or tunnel adds (`src/local_caller.py`), so a proxy on this machine does not make its callers local.

**Which URL is for which device.** The certificate names the tailnet host or this PC's addresses, not the loopback name `localhost`, so `https://127.0.0.1:8449` can meet a certificate warning. This PC therefore opens the app on a second listener in the same process: plain HTTP on `http://127.0.0.1:8456` (`local_port`), bound to loopback whatever `remote_access` says. The tray's **Open** uses it (and falls back to the HTTPS URL if the port is busy); its presenter and stage links are relative, so they stay on `127.0.0.1`. Other devices use `https://<this PC>.<tailnet>.ts.net:8449` (or this PC's address with a self-signed certificate): the tray's **Copy URL** and the phone pairing link in Settings still give that URL, also when Settings is open on the `:8456` page. Use `127.0.0.1`, not `localhost`: the server listens on IPv4 only, and `localhost` costs about 215 ms per new connection. Browser storage (theme, text size) is per origin, so a page opened on `:8456` starts with its defaults once.

## Logs

Logs live in `data/logs/` (under `FS_DATA_DIR` when it is set). Each file has exactly one writer, because Windows cannot rotate a file another process holds open; each rotates at 1 MB and keeps 3 backups (`.log.1`–`.log.3`):

| File | Written by |
|---|---|
| `facilitation-suite.log` | the webapp (the server, including `✅ facilitation-suite up — build <sha>`), plus the lines of the freeze-PNG and session-PDF helpers it spawns — they log to stderr and the server relays them |
| `tray.log` | the tray: starting, adopting and restarting the webapp |
| `chat-reader.log` | the chat reader (Zoom, Teams or Meet) |
| `cloudflared.log` | cloudflared, the quiz player's tunnel (its own writer; the tray moves it to `.log.1` past 5 MB when it starts cloudflared) |
| `webapp/watchdog.log` (repo root) | the tray's watchdog breadcrumbs |

An **outside** process (a stray old server, an editor, a `tail`) can still hold a log file open even with one writer per file. Rotation then keeps appending to the current file instead of dropping records, logs one `⚠️ log rotation blocked` line and retries once the outside handle closes.
