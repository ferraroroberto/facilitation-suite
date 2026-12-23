# Start here: install and run facilitation-suite

This page takes facilitation-suite from a fresh clone to a running app, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. A clean clone runs the same on any Windows PC: nothing outside the repo and the tools of step 1 is needed, and no other project has to be installed.

How the app works once it runs: [quick-reference.md](quick-reference.md). Updating, moving and uninstalling: [install.md](install.md).

Run every command in PowerShell, from the repo folder once step 2 has made it. Never activate the venv; call its interpreter by path.

## 1. Check the prerequisites (human)

You need:

- Windows 10 or 11, `git`, and Python 3.12 or newer (the `py` launcher).
- PowerPoint desktop (slide import).
- Zoom desktop, or Microsoft Teams or Google Meet in the browser (the chat the activities read).
- Optional: OBS Studio 28 or newer (scene switching), Tailscale (the phone remote over HTTPS), cloudflared (the public quiz), a Spotify Premium account (item music from Spotify).

```powershell
git --version
py -3 --version
```

- **Check:** both print a version, and Python's is 3.12 or newer.
- **If it fails:** install the missing tool (Git from git-scm.com, Python from python.org), open a new terminal and run the check again.

## 2. Clone and set up

```powershell
git clone https://github.com/ferraroroberto/facilitation-suite.git
cd facilitation-suite
.\setup.bat
```

`setup.bat` creates `.venv`, installs the requirements and Playwright's Chromium, creates `config/config.json` and `.env` from their samples, and ends with a checklist. `.\setup.bat -WhatIf` lists every change and makes none.

- **Check:** the run ends with `Setup complete: every required item is ok.` and exits 0. An optional feature listed as `off` does not change that.
- **If it fails:** the checklist names the item that is `missing` or `unknown`, with a hint. Fix it and run `.\setup.bat` again; it is safe to repeat and never overwrites what this PC has configured.

## 3. Set where sessions are kept (human)

Each session is a folder of its own, kept outside the repo. Set `session_root` in `config/config.json` to the folder new sessions go under, for example a OneDrive folder; use forward slashes in the path. Left empty, it is `facilitation-sessions` in your user folder. Every other key: [configuration.md](setup/configuration.md).

```powershell
& .\.venv\Scripts\python.exe -c "from src.configuration.config import load_config, session_root; print(session_root(load_config()))"
```

- **Check:** it prints the folder you chose (or the default one).
- **If it fails:** a line starting `❌ config: cannot read` means the file is not valid JSON, and the printed folder is the sample's default. Fix the line it names and run the command again.

## 4. Secrets (human, only for Spotify music)

Skip this step without Spotify. Item music from audio files needs no secret. With Spotify, create the developer app, put its client id in `.env` as `SPOTIFY_CLIENT_ID` and log in, following [Spotify setup](integrations/music.md#spotify-setup-once):

```powershell
& .\.venv\Scripts\python.exe scripts\spotify_login.py
```

The OBS password is a secret too: type it in the app at step 7. This command prints the names of the `.env` keys that have a value, never the values:

```powershell
& .\.venv\Scripts\python.exe -c "from src.configuration.env_file import read_env; print(sorted(k for k, v in read_env().items() if v))"
```

- **Check:** after the login the list holds `SPOTIFY_CLIENT_ID` and `SPOTIFY_REFRESH_TOKEN`; without Spotify it is `[]`.
- **If it fails:** `No SPOTIFY_CLIENT_ID` from the login means the client id is not in `.env`. A rejected redirect means the developer app lacks the redirect URI that [Spotify setup](integrations/music.md#spotify-setup-once) gives.

## 5. Start the app

```powershell
.\tray.bat
```

A tray icon appears and owns the server. Give it a few seconds, then ask the server which build it runs:

```powershell
curl.exe -s http://127.0.0.1:8456/api/version
git rev-parse --short HEAD
```

- **Check:** the first command prints JSON whose `git_sha` is what the second prints. `http://127.0.0.1:8456/` opens the app (also the tray's **Open**).
- **If it fails:** read `data/logs/tray.log` and `data/logs/facilitation-suite.log`. A busy port (8449 or 8456) is the usual cause: another copy of the app is running, or another program holds the port ([configuration.md](setup/configuration.md) says how to change it). `.\tray.bat --restart` starts the app again.

## 6. Create the first session (human)

```powershell
Start-Process http://127.0.0.1:8456/
```

In the **Sessions** tab, create a session, then import your PowerPoint ([import.md](integrations/import.md)) and build the plan ([planning.md](setup/planning.md)).

- **Check:** the session is listed in the Sessions tab, and its folder under the one from step 3 holds `session.yaml`.
- **If it fails:** the app shows why in a message. A folder it cannot write means `session_root` is wrong (step 3, then `.\tray.bat --restart`). A failed import usually means PowerPoint desktop is missing: `.\setup.bat -WhatIf` lists it.

## 7. Optional: OBS scene switching (human)

In OBS, turn on the WebSocket server (Tools → WebSocket Server Settings). Then enter the password and pick each camera layout's scene in the app's Settings ([obs.md](integrations/obs.md)).

```powershell
Start-Process http://127.0.0.1:8456/#settings/live
```

- **Check:** the OBS group's **Connection** row says *OBS connected*.
- **If it fails:** the row says *OBS not reachable*: OBS is closed, its WebSocket server is off, or the password or port differ. Fix that and use **Test connection**. The app keeps working without OBS.

## 8. Open the live screens and connect the chat (human)

```powershell
Start-Process http://127.0.0.1:8456/presenter
Start-Process http://127.0.0.1:8456/stage
```

Put the presenter on the second monitor and the stage full-screen (F11) on the display OBS captures. In Zoom, pop out the meeting chat (Chat → … → Pop out); for Teams or Meet see [chat-reader.md](live/chat-reader.md). Then use **Test** in the session's readiness checklist, in the Sessions tab.

- **Check:** the presenter's chat chip says *reading*.
- **If it fails:** *pop out the chat* means the chat window was not found; for *error* or *no answer* read `data/logs/chat-reader.log`.

## 9. Optional: the Tailscale certificate for the phone remote (human)

The phone remote works without this step: with no certificate here the app makes a self-signed one and the phone's browser asks once to proceed. A Tailscale certificate removes that warning and lets the phone install the page as an app. It needs Tailscale signed in on this PC and the phone, with HTTPS certificates enabled for the tailnet.

```powershell
& .\.venv\Scripts\python.exe scripts\gen_tailscale_cert.py
.\tray.bat --restart
```

Then pair the phone from **Settings → Phone remote** ([phone-remote.md](live/phone-remote.md)).

- **Check:** `.\setup.bat -WhatIf` lists *HTTPS certificate* as `available`, and the phone opens the remote.
- **If it fails:** the script's message says what Tailscale refused. See [HTTPS](live/operations.md#https) for which address each device uses.

## 10. Optional: the public quiz (human)

Needs a Cloudflare account with a domain. Log in once:

```powershell
cloudflared tunnel login
```

Then follow the one-time setup in [quiz-player.md](activities/quiz-player.md): the tunnel, its DNS name, `webapp/cloudflared.yml` and `quiz.public_url`, ending with `.\tray.bat --restart`.

- **Check:** `curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8452/ready` prints `200`.
- **If it fails:** `503` means the tunnel has no connection to Cloudflare yet; no answer means the tray did not start it. Read `data/logs/cloudflared.log` and `data/logs/tray.log`.

## Next

- How the app works behind the screens: [quick-reference.md](quick-reference.md).
- Start at log on, update, migrate, uninstall: [install.md](install.md).
- Switch off a feature block this PC cannot or will not run: [Available features](setup/settings.md#available-features).

## For an agent

Work the steps in order and run each success check before the next one. Do steps 4, 7, 9 and 10 only when the owner wants that feature.

Stop and ask the owner at every step marked **human**:

- **1:** PowerPoint, Zoom or Teams or Meet, and OBS are installed and signed in by the owner.
- **3:** which folder holds the sessions; once the owner has named it, an agent may set the key.
- **4:** the Spotify developer app, its client id in `.env` and the browser login.
- **6:** the deck to import.
- **7:** the OBS WebSocket server and its password.
- **8:** the meeting, the popped-out chat and the screens.
- **9:** Tailscale sign-in, the tailnet's HTTPS setting and the phone.
- **10:** the Cloudflare account, the tunnel login and the domain.

Never invent a secret, never write a value into `.env` the owner has not given, never print `.env` or `config/config.json`, and never delete a file to get past a failed step.
