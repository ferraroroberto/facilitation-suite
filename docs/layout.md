# Layout

Where code goes. The structure ratchet (`fleet_ratchets.structure_ratchet`, `.fleet.toml [structure_ratchet]`) enforces this page: a file stays under 1,000 lines, a function under 100, a directory under 40 modules, `src/` never imports `app/`, and the root folders match the declared shape. The offender that predates the ratchet is held in `.ratchets/structure.json` at its size and may not grow; new code goes where this page says instead.

The shape is `webapp-tray` (`.fleet.toml`): a FastAPI web app with a pystray tray, UI under `app/`, logic under `src/`.

## Root folders

| Folder | What lives there |
|---|---|
| `app/` | everything that serves or shows UI: the webapp (the public quiz player included) and the tray |
| `src/` | logic with no UI imports: config, sessions, import, live state, chat, quiz, results |
| `tests/` | hermetic unit tests, plus `tests/e2e/` (Playwright against a disposable instance) |
| `docs/` | durable reference, one page per feature |
| `scripts/` | the gate (`verify-before-ship.ps1`), the vendored ratchets, their gate wrappers and the runner they share (`ratchet_gate.py`), and one-off tools |
| `assets/` | the tray icon, the Stream Deck icon, `assets/activities/<type>/` (each activity's `editor.json` and the data its parser reads) and `assets/themes/`, the stage themes: stylesheets picked by name from a session (the stage follows the session theme, not the fleet design), stamped by the server with the same content hash as the webapp's static files and served at `/themes/` |
| `config/` | `config.sample.json`, the committed template; the live `config.json` next to it is gitignored |
| `brand/` | the Lucide `presentation` master the icons are generated from |
| `webapp/` | machine-local runtime folder: the HTTPS certificates and `cloudflared.yml`; only the template `cloudflared.sample.yml` is tracked, and the path is part of the tray's and the tunnel's config contract |

## `app/`

| Package | What lives there |
|---|---|
| `app/webapp/` | the FastAPI server (`server.py`), the feature-block guard and wiring (`feature_gate.py`, `features_wiring.py`), the hardening headers both listeners send (`security_headers.py`), the named thread pools for blocking work (`route_pools.py`: a slow call fills only its own kind's pool, never the event loop's shared default one), `routers/`, and `static/` (the Sessions/Plan/Groups/Results page, `/presenter`, `/stage`, `/remote`) |
| `app/webapp/static/js/` | ES modules, no bundler; `views/` holds one module per tab |
| `app/webapp/static/activities/<type>/` | each activity's stage renderer (`stage.js`), style (`stage.css`) and images, served at `/activities/<type>/` |
| `app/webapp/static/_vendored/` | fleet UI components copied byte-for-byte from project-scaffolding; never edited here (see `.fleet.toml [vendored]`) |
| `app/webapp/player/` | the public quiz player on `127.0.0.1:8451`, serving only `/play*`; it mounts nothing from the main app, so what is public stays this folder; its `server.py` makes it a surface package, which the `webapp-tray` shape accepts as a home |
| `app/tray/` | the pystray tray that owns the server; `single_instance.py` and `watchdog.py` are vendored |
| `app/tray/overlay/` | the live copilot's overlay window: its own process (`python -m app.tray.overlay`), the Win32 layered window, what it draws and when, and the server's handle on the process |

## `src/`

| Module or package | What lives there |
|---|---|
| `config.py`, `defaults.py`, `settings.py`, `library.py`, `features.py` | configuration, what new sessions start from, the Settings model, stage fonts and themes, the feature blocks a PC can switch off |
| `sessions/` | the session folder: model, store, readiness, theme, offline use |
| `importer/` | PowerPoint import through COM and the re-import review |
| `live/` | live state: the plan clock, capture, freeze, the hub, actions |
| `chat/` | the chat reader (Zoom through MSAA, Teams and Meet through UI Automation) and answer parsing |
| `copilot/` | the live copilot: audio capture, chunking, the hub client, the hint and drift pipeline, the rolling summary pipeline and call caps, and the service that composes them |
| `activities/` | the activity registry and the answer handling the plug-ins share |
| `activities/<type>/` | the parser (`parse.py`) of each activity plug-in that reads answers (word cloud, scale, map, cards, feed, choice, stars, NPS, number, the score board, the prediction and asked-or-warned questions); a type's editor definition is in `assets/activities/<type>/`, its stage renderer in `app/webapp/static/activities/<type>/` |
| `groups/` | roster and shuffle |
| `obs/` | obs-websocket scene switching |
| `music/` | files and Spotify per item |
| `forms/` | private feedback forms: the questions, the answer checks, the aggregates and the CSV (`model.py`), the live open/close and submissions in `live/forms.jsonl` (`service.py`) |
| `room/` | the session room: one PIN per live session and the phones that joined it, which the quiz and the room polls share; `controls.py` holds each poll type's phone control |
| `quiz/` | the quiz engine, importer, scoring, cues, reachability |
| `results/` | collection, reconciliation, PDF and Excel exports, the score CSV, the copilot's conversation read back |
| `geo/` | the offline gazetteer behind the map |
| `no_window.py`, `build_info.py`, `usage_log.py`, `schema_routes.py`, `installer.py`, `installer_migrate.py`, `installer_declaration.py`, `installer_inplace.py`, `ports_scan.py` | vendored from project-scaffolding, never edited here; the `installer*.py` modules are what `setup.bat` runs for an install, `-MigrateFrom`, `-Replace` and `-InPlace` ([install.md](install.md)); `ports_scan.py` says which TCP ports have a listener, with a refused, timed-out or partial scan reported as unknown rather than free (the `-MigrateFrom` and `-Replace` paths read it through `installer_migrate.py`) |
| the other top-level modules | small shared helpers: errors, atomic writes (`atomic_write.py`, the one `os.replace`), stopping a child process (`process_stop.py`), the write guard (`write_target.py`), files, JSONL, text folding, logging, env file, certificates, the tunnel, starting a PowerShell script under any execution policy (`ps_script.py`) |

## Where new code goes

- A new feature's logic goes in a `src/<domain>/` package, and its HTTP surface in a module under `app/webapp/routers/`. `src/` never imports `app/`.
- A new directory-level helper goes in the domain package that uses it, not at the top of `src/`.
- Browser code goes in `app/webapp/static/js/`; a view's helpers go in a module beside it, not into the view file.
- Tests mirror the code they cover. A unit test for a domain with its own folder (`tests/quiz/`) goes there; an end-to-end story goes in `tests/e2e/`, and a unit test of the e2e harness itself (the context pool, the port-pool report) in `tests/unit/harness/`, which keeps it out of the e2e node budget. A long story is a short test that calls named `_step` helpers.
- A file or function over the limit is split along the seam its own sections already show. The one baselined offender, `createStage` in `stage-render.js`, keeps its build, update and draw steps in one closure over shared state, so splitting it means moving that state into an object; that change is made on its own, never as a side effect.
