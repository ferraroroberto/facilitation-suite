# facilitation-suite

One local app for running a live online workshop:

- a **stage** (a full-screen browser window on the display OBS already captures, so Zoom sees it through the OBS virtual camera),
- a **presenter** cockpit on the second monitor (on stage now, what comes next by title, notes, clocks, the live Zoom chat),
- **activities fed by the Zoom chat**: participants just type in the chat and the stage comes alive (word cloud, map, scale, cards, feed, choice, stars, NPS, number, score board, prediction), read locally through Windows accessibility, with **no bot joining the meeting**,
- **phones in the room** answer the same polls: a QR badge with the PIN sits on each poll slide while the public link is reachable, and a Join slide shows it large,
- **private feedback forms** (a builder in the Plan tab, one phone screen of questions reached by QR or a link pasted in the chat), whose answers only the presenter and a CSV see ([Feedback forms](docs/feedback-forms.md)),
- **breakout groups** (pairs, then two rounds of four with no repeats), per-item **timers**, and **results** after the session.

Slides stay authored in PowerPoint and are imported as images. Everything runs on one Windows PC; nothing leaves it except Zoom itself (and, while the optional live copilot is on, what the local LLM hub sends to the model it routes hints to).

## Install

On a Windows PC, follow [Start here](docs/start-here.md): prerequisites, setup, first run and the optional pieces, each step with its own check; updating, migrating and uninstalling are in [docs/install.md](docs/install.md).

## Run

| Command | What |
|---|---|
| `setup.bat` | install on this PC, or bring its setup up to date ([docs/install.md](docs/install.md)) |
| `tray.bat` | tray icon that owns the server on **:8449** (and the loopback-only listener on **:8456**; idempotent; put it in the Startup folder) |
| `tray.bat --restart` | orphan-proof restart; verifies the served build (`/api/version`) matches `HEAD`; without the shared tray helper it ends only this app's own tray and server and starts them again |
| `scripts/webapp.bat` | foreground server (dev / headless) |

Open the app, `/presenter` on the second monitor, and `/stage` full-screen (F11) on the display OBS captures — on this PC at `http://127.0.0.1:8456/` (the tray's **Open**: plain HTTP on loopback only, so no certificate warning and no tailnet hop). Other devices (the phone remote, a Stream Deck) use `https://<this PC>:8449/`, by the tailnet name or this PC's address, once the phone link exists ([HTTPS](docs/operations.md#https): the browser warns once when the certificate is self-signed); before that the app is on this PC only. This PC never needs a token.

Appearance (light, dark or system), HTTPS for the phone remote and the log files: [docs/operations.md](docs/operations.md).

**Restart matrix:** anything under `app/`, `src/` or `assets/themes/` → `tray.bat --restart`; every other case: [Quick reference](docs/quick-reference.md#restart-matrix).

## Features

Each feature has its own reference in `docs/`:

- **How it works behind the screens** — processes, ports, where state lives, the restart matrix: [docs/quick-reference.md](docs/quick-reference.md)
- **Importing a PowerPoint** — slides exported as images with their text, notes and camera layout; re-import the whole deck or the selected slides, as a reviewed diff: [docs/import.md](docs/import.md)
- **Planning** — the Plan tab, per-item timers, stage lettering, background and timer colours: [docs/planning.md](docs/planning.md)
- **Presenting live** — stage and presenter, keys, restart behaviour: [docs/live.md](docs/live.md)
- **Music** — files and Spotify per item, the Spotify setup: [docs/music.md](docs/music.md)
- **Activities and captures** — word cloud, scale, map, cards, feed, choice, stars, NPS, number, a cumulative score board comparing two lanes step by step, and a prediction before each step with its verdict revealed after the judge: [docs/activities.md](docs/activities.md)
- **Quiz** — the Kahoot-style game, scoring, stage, sound cues: [docs/quiz.md](docs/quiz.md)
- **Quiz player (public)** — the separate phone app and its Cloudflare tunnel: [docs/quiz-player.md](docs/quiz-player.md)
- **Running a quiz** — import to podium, the reachability check, measured limits: [docs/running-a-quiz.md](docs/running-a-quiz.md)
- **Room Polls demo** — a session with every phone feature, the owner's phone test script and its automated walk-through: [docs/room-polls.md](docs/room-polls.md)
- **Phone remote** — `/remote`, pairing, the token: [docs/phone-remote.md](docs/phone-remote.md)
- **Results and exports** — the Results tab, session PDF, Excel report, chat reconciliation, the session analysis (run through the LLM hub, or the skill with its JSON dump), rebuilding a past session's results with today's rules, a one-tap *Finish session* wrap-up, the live copilot's conversation read back with its hints: [docs/results.md](docs/results.md)
- **Breakout groups** — roster, shuffle, Zoom pre-assign: [docs/groups.md](docs/groups.md)
- **OBS** — camera layouts over obs-websocket: [docs/obs.md](docs/obs.md)
- **Stream Deck** — every live control as one URL: [docs/stream-deck.md](docs/stream-deck.md)
- **The chat reader (Zoom, Teams or Meet)** — how answers are read locally: [docs/chat-reader.md](docs/chat-reader.md)
- **Live copilot** — your mic and the call recorded and transcribed through the local hub, discreet hints on the presenter and an always-on-top overlay, a workshop or a one-to-one interview mode, and an after-call transcript and summary from the podcast recorder's per-side tracks: [docs/copilot.md](docs/copilot.md)
- **Settings** and **Configuration** (including the read-only data structure viewer for the app's SQLite file) — [docs/settings.md](docs/settings.md), [docs/configuration.md](docs/configuration.md)
- **Sessions** — the session folder: [docs/sessions.md](docs/sessions.md)
- **Running and operating** — appearance, HTTPS, logs: [docs/operations.md](docs/operations.md)
- **UX surface map** — every tab, card, sheet, dialog, menu, Settings group, cockpit card, stage rendering, remote and player screen, one entry each with the `data-surface` id its root carries: [docs/ux-surfaces.yaml](docs/ux-surfaces.yaml); `& .\.venv\Scripts\python.exe -m fleet_ratchets.ux_surface_map` writes the readable page with its diagrams to `docs/ux-surface-map.md`, which is not committed
- **Verification** — the gate in detail, the design inventory, the verify skill: [docs/verification.md](docs/verification.md)
- **Privacy** — what the repository holds and the local usage log: [docs/privacy.md](docs/privacy.md)

## Layout

Where each folder's code goes: [docs/layout.md](docs/layout.md).

## Verify

```powershell
& .\scripts\verify-before-ship.ps1
```

The stages, in order, and what each one checks: [docs/verification.md](docs/verification.md) — the one place that lists them, so this page never drifts from the script.

Developer-only tools have needs of their own that running the app does not: the gate needs Node for its duplicate-block check, and `scripts/build/gen_icons.py` needs a project-scaffolding checkout.

## Privacy

The repository is public and holds no personal data: sessions, rosters, decks and chat logs live in session folders outside the repo, and tests use synthetic fixtures only. The local usage log: [docs/privacy.md](docs/privacy.md).

## Credits

- Cities and countries on the map: [GeoNames](https://www.geonames.org) (`cities15000`, `countryInfo`), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The data is compacted by `scripts/build/build_geo.py`.
- Country outlines: [world-atlas](https://github.com/topojson/world-atlas) from [Natural Earth](https://www.naturalearthdata.com), public domain.
- Country names in Spanish and English: [Unicode CLDR](https://cldr.unicode.org) through `babel` (build time only).
- Stage lettering: [Patrick Hand](https://fonts.google.com/specimen/Patrick+Hand), SIL Open Font License (`app/webapp/static/fonts/OFL-PatrickHand.txt`).
- Icons: [Lucide](https://lucide.dev), ISC license.

The same credits are in the app under Settings.

## License

MIT. Icons: [Lucide](https://lucide.dev) (ISC).
