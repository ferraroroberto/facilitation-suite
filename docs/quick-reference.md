# Quick reference: how facilitation-suite works

facilitation-suite runs a live online workshop from one Windows PC: a stage that OBS captures, a presenter cockpit, activities answered in the meeting chat or on phones, breakout groups, timers and results. One FastAPI server holds the live state; the app, presenter, stage and phone remote are browser pages that follow it. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| tray | `tray.bat` | owns the server and the quiz tunnel (off until switched on, [Quiz player](activities/quiz-player.md)), respawns a server that stops listening; its **Restart webapp** restarts the server only |
| web app | the tray (or `scripts/webapp.bat`, in the foreground) | serves every page, the API and the live socket; runs the quiz player listener, music, the OBS link and the copilot on the same process |
| chat reader | the web app, when a session goes live | reads the Zoom, Teams or Meet chat through Windows accessibility and posts it to the server; exits with the server ([chat-reader.md](live/chat-reader.md)) |
| cloudflared | the tray, when `webapp/cloudflared.yml` exists and the public quiz link is on | publishes the quiz player on the internet ([quiz-player.md](activities/quiz-player.md)) |
| copilot overlay | the web app, while Copilot is on | the always-on-top hint window ([copilot.md](integrations/copilot.md)) |
| helpers | the web app, per job | slide import through PowerPoint, frozen captures and the session PDF in headless Chromium |

## The live-session pieces

- **Chat reader:** no bot joins the meeting. The presenter's chat chip shows its state.
- **OBS link:** the web app drives OBS over obs-websocket, so each item puts its camera layout on screen. OBS is never in the critical path ([obs.md](integrations/obs.md)).
- **Phone remote:** `/remote` on the same web app, over the tailnet with HTTPS and a pairing token; this PC itself needs none ([phone-remote.md](live/phone-remote.md)).
- **Players' phones:** a separate minimal app on its own loopback port, reached only through the tunnel; it never exposes the main app ([quiz-player.md](activities/quiz-player.md)).
- **Copilot:** records and transcribes through the local LLM hub at `copilot.hub_url`, off until you turn it on ([copilot.md](integrations/copilot.md)).

## Ports

| Port | Serves | Notes |
|---|---|---|
| 8449 | the web app, for every device | `port` in `config/config.json`; HTTPS once the Tailscale certificate exists, plain HTTP until then |
| 8456 | the same app in plain HTTP, this PC only | `local_port`; the address to use on this PC |
| 8451 | the quiz player, loopback only | `quiz.public_port`; the tunnel's target |
| 8452 | cloudflared readiness, loopback only | while the tunnel runs |
| 8765 | the Spotify login callback, loopback only | during a login only |

`host` in `config/config.json` says which interfaces port 8449 listens on ([configuration.md](setup/configuration.md)).

## Where state lives

None of it is tracked by git, so an update keeps all of it.

| State | Location |
|---|---|
| settings, including the OBS password and the remote token | `config/config.json` |
| secrets (Spotify) | `.env` |
| the list of sessions | `sessions.local.yaml` |
| a session: plan, slides, chat, events, captures, exports | its own folder outside the repo, as `session.yaml` and append-only JSONL files ([sessions.md](live/sessions.md)) |
| your own stage fonts and themes | `_library` under `session_root` |
| which session was live, caches, scratch files | `data/` |
| logs | `data/logs/`, plus `webapp/watchdog.log` ([Logs](live/operations.md#logs)) |
| HTTPS certificate and tunnel config | `webapp/certificates/`, `webapp/cloudflared.yml` |
| usage log (SQLite) | outside the repo, in the runtime-data folder ([privacy.md](setup/privacy.md)) |
| theme and text size per browser | the browser's own storage |

## Restart matrix

| You changed | Do |
|---|---|
| anything under `app/` or `src/` | `.\tray.bat --restart` |
| `.js` or `.css` under `app/webapp/static/`, `assets/themes/` or `src/activities/` | `.\tray.bat --restart`: they are stamped with one hash taken at startup and cached under it, so a reload alone shows the old file |
| `requirements.txt` (a pull can do this) | `.\setup.bat`, then `.\tray.bat --restart` |
| `config/config.json` by hand | `.\tray.bat --restart`; a change made in the app's Settings applies without one |
| the public quiz link switched on in Settings | `.\tray.bat --restart`; the tunnel itself starts only once it is switched on ([Quiz player](activities/quiz-player.md)) |
| `webapp/cloudflared.yml` or the certificate | `.\tray.bat --restart` |
| `.env` | nothing: it is read when used |
| `docs/` or `tests/` | nothing |

The restart works with or without a machine-wide tray helper, and ends only this app's own processes. A live session comes back by itself afterwards ([live.md](live/live.md)).

The build the running server serves is `GET /api/version` → `git_sha`; compare it with `git rev-parse --short HEAD` before calling a change live. `& .\.venv\Scripts\python.exe -m src.restart_check restart --port 8449` restarts and does that comparison in one command, exiting non-zero unless a new process serves `HEAD`.

## Go deeper

- [architecture.mmd](architecture.mmd): every module and how they connect.
- [layout.md](layout.md): where each folder's code goes.
- [install.md](install.md): update, migrate, uninstall.
- [configuration.md](setup/configuration.md) and [settings.md](setup/settings.md): every key and switch.
- [operations.md](live/operations.md): appearance, HTTPS, logs.
- [live.md](live/live.md): presenting, keys, restart behaviour.
- [verification.md](setup/verification.md): the gate.
