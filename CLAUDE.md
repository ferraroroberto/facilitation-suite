# Project Instructions — facilitation-suite

Every coding agent reads this file as project memory; agents that look for `AGENTS.md` reach it through that pointer.

> Universal dev-workflow directives live once in `~/.claude/CLAUDE.md` and are not restated here. Fleet-wide *shape* conventions for a FastAPI + static PWA + tray app (visual identity, vendored components, event-loop pinning, `CREATE_NO_WINDOW`, tray self-heal, e2e routing) are owned by `project-scaffolding`'s `CLAUDE.md`. Read `README.md` first.

## This repository

One local app for running a live online workshop: a **stage** (full-screen on the display OBS captures), a **presenter** cockpit (second monitor), Zoom-chat-driven activities read locally through Windows accessibility (no bot), breakout groups, per-item timers and session results. FastAPI + vanilla JS + pystray tray, port **8449**. The epic issue (#1) is the design; each build step is a sub-issue ("Step N/14").

**Project specifics:**

- **Stack is fixed:** Python 3.12 or newer, no newer-only syntax or stdlib (`py -m venv .venv`; invoke `& .\.venv\Scripts\python.exe`, never activate), FastAPI served by the vendored `app/webapp/serve.py` (hypercorn, HTTP/2 over the cert; `"server": "uvicorn"` in `config.json` is the HTTP/1.1 fallback; selector loop), Pydantic v2, PyYAML, vanilla JS ES modules (no bundler), pystray. Windows-first: PowerPoint COM import and the MSAA chat reader need Windows + PowerPoint + Zoom desktop.
- **Public repo, personal project.** No client, cohort, participant or employer names anywhere — code, docs, issues, commits, screenshots, fixtures. Synthetic data only (`tests/fixtures/`).
- **Personal data never gets committed.** Sessions live in their own folders **outside** the repo (default under OneDrive, `config.session_root`). The ledger `sessions.local.yaml`, `config/config.json`, `data/`, `.env`, any `.xlsx`/`.pptx`/`.docx`, `session.yaml`, a session's `aliases.yaml`, `playbook.md` and `notes.md`, `chat.jsonl`/`events.jsonl`/`quiz.jsonl`/`room.jsonl`/`forms.jsonl`/`transcript.jsonl`/`hints.jsonl` and the copilot's `*.wav` outside `tests/fixtures/` are gitignored and refused by the gate's personal-data guard. Run `git status` before every commit.
- **No database inside OneDrive.** Session data is plain files: `session.yaml` + append-only JSONL. Anything cache-like goes under the repo's gitignored `data/`.
- **UX surface map:** `docs/ux-surfaces.yaml` lists every surface; a change to one updates its entry in the same change. The generic builders in `static/js/dialogs.js` stamp one id per kind (`dialog.form`, `dialog.confirm`, `dialog.row-menu`), a caller's own dialog is an entry with `root: none`, and a sheet is stamped by its caller.
- **Visual identity:** the app and the presenter follow the fleet design (`~/.claude/design.md` + `design.dark.md`): tokens in `app/webapp/static/css/tokens.css`, components vendored byte-for-byte from `project-scaffolding` into `app/webapp/static/_vendored/` and recorded in `.fleet.toml [vendored]` — never edit a vendored file. The Lucide sprite is `static/sprite.html`, built by `scripts/build/build_sprite.py` and inlined into every page at `<!--SPRITE-->`. **The stage does not** follow the fleet design: it follows the session theme (`assets/themes/*.css`), background `#F2F2F2` to match the slides.
- **Env overrides** (tests and the e2e instance use them): `FS_CONFIG_PATH`, `FS_LEDGER_PATH`, `FS_DATA_DIR`, `FS_ENV_PATH` (the `.env` holding the Spotify login).
- **Verification — the pre-ship gate is `& .\scripts\verify-before-ship.ps1`** (the stages in order: [`docs/setup/verification.md`](docs/setup/verification.md)). Each ratchet is a vendored script with a `.fleet.toml [<name>_ratchet]` table and a `.ratchets/<name>.json`; the docs, static and comment gates are called through `python -m scripts.<name>_ratchet_gate`, the others directly. Shrink any of the twenty-one baselines in the PR that removes debt (`--update-baseline`). The rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`.
  - **static** `[static_ratchet]`: `docs/ratchets/code/static-ratchet.md`. Node is a prerequisite.
  - **comment** `[comment_ratchet]`: `docs/ratchets/code/comment-ratchet.md`.
  - **docs** `[docs_ratchet]`: `docs/ratchets/writing/docs-ratchet.md`.
  - **structure** `[structure_ratchet]`: `docs/ratchets/code/structure-ratchet.md`. Where new code goes: `docs/layout.md`.
  - **instruction** `[instruction_ratchet]`: `docs/ratchets/writing/instruction-ratchet.md`.
  - **doc-refs** `[doc_refs_ratchet]`: `docs/ratchets/writing/doc-refs-ratchet.md`. Ports of other services are listed in `allow_refs`.
  - **dead-code** `[dead_code_ratchet]`: `docs/ratchets/code/dead-code-ratchet.md`. Declare a new vendored Python file in `[vendored]` first.
  - **conventions** `[conventions_ratchet]`: `docs/ratchets/code/conventions-ratchet.md`. Local: `secret-compare` and `git-wrapper` stay off because the repo has no helper for either.
  - **runtime-write** `[runtime_write_ratchet]`: `docs/ratchets/safety/runtime-write-ratchet.md`. An unresolvable target goes through `outside_code`, else the exempt comment names the reason.
  - **usage-track** `[usage_track_ratchet]`: `docs/ratchets/web/usage-track-ratchet.md`.
  - **ux-surface** `[ux_surface_ratchet]`: `docs/ratchets/web/ux-surface-ratchet.md`. It scans the app, presenter, remote, stage and quiz player HTML and JS.
  - **design-lint** `[design_lint_ratchet]`: `docs/ratchets/web/design-lint-ratchet.md`.
  - **request-budget** `[request_budget_ratchet]`: `docs/ratchets/web/request-budget-ratchet.md`. The baseline is debt recorded at adoption and only shrinks.
  - **windows-only** `[windows_only_ratchet]`: `docs/ratchets/testing/windows-only-ratchet.md`.
  - **probe-fake** `[probe_fake_ratchet]`: `docs/ratchets/testing/probe-fake-ratchet.md`.
  - **install-standard** `[install_standard_ratchet]`: `docs/ratchets/machine/install-standard-ratchet.md`.
  - **port-host** `[port_host_ratchet]`: `docs/ratchets/machine/port-host-ratchet.md`. The resolver is `src/configuration/config.py`.
  - **clean-tree** `[clean_tree_ratchet]`: `docs/ratchets/machine/clean-tree-ratchet.md`. Its smoke is `scripts/gates/clean_tree_smoke.py`, never the live app.
  - **personal-data** `[personal_data_ratchet]`: `docs/ratchets/safety/personal-data-ratchet.md`. The baseline holds today's findings; see `docs/setup/verification.md`.
  - **glossary** `[glossary_ratchet]`: `docs/ratchets/writing/glossary-ratchet.md`. The baseline holds today's uses; naming rules are under Naming below.
  - **security** `[security_ratchet]`: `docs/ratchets/safety/security-ratchet.md`. semgrep, pip-audit and gitleaks are isolated tools on `PATH`; the baseline holds today's findings.
  The e2e phase boots its own disposable webapp on a free port with temp config/ledger/data; it never touches the live `:8449`. The e2e stories write (Settings, sessions, simulated chat), so there is no live mode: setting `FS_E2E_LIVE` makes the suite exit instead of running. Keep the e2e suite under 15 collected tests. **Runtime contract (measured 2026-10-03, #165):** 14 nodes, one chromium projection; the e2e phase takes about 47–50 s (the first node boots the disposable app in about 3 s; a cold first run after a reboot has cost 15 s more), unit pytest about 2 m 20 s, the whole gate about 3½ min on a `full` tier and about 2½ min when e2e is routed `skip`. **Routing:** `.fleet.toml [e2e]` sends any `src/` change to `full` (the app imports `src/`, #171), so only `tests/` unit files, `scripts/`, `docs/` and other prose skip the browser leg. The e2e phase writes `data/e2e-junit.xml` (`[e2e] junit_xml`), the record `/e2e-audit` reads its timing from; a number here that is more than 25 % off a quiet run is stale.
- **Restart recipe (long-lived process, no hot-reload):** after the gate passes, run the one command `.\.venv\Scripts\python.exe -m src.restart_check restart --port 8449` (`./.venv/Scripts/python.exe` in Git Bash; same in every shell). It runs this checkout's `tray.bat --restart` by absolute path and exits non-zero unless a different process serves `HEAD`. Never type the bare `tray.bat --restart`: it is not found from any shell here (by hand only `.\tray.bat` in PowerShell, `./tray.bat` in Git Bash), and Git Bash `cmd.exe /c "tray.bat --restart"` exits 0 having restarted nothing. The bat runs the shared `%USERPROFILE%\.claude\tray\tray_lifecycle.ps1` (kills the tray subtree, reclaims `:8449` by PID scoped to this repo's `.venv`, starts fresh; without that helper `tray.bat --restart` takes its standalone path, `scripts/standalone_restart.py`, which ends only the processes whose command line is under this repo's `.venv` and that are the tray or own a configured port, never a name match, then starts and verifies `/api/version` the same way, so `--restart` works with or without the helper). Backgrounded, `Start-Process`, or `cmd /c` launches have silently done nothing several times — always run it foreground and read its own result. **Build-identity check: `GET https://127.0.0.1:8449/api/version` → `git_sha == git rev-parse --short HEAD`** (`:8449` serves HTTPS via a tailnet cert; use `-k`/no-verify), polled bounded (≤30 s). The chat reader runs as its own process under the tray (step 6) and restarts with it.

## UX surface
*The design-conformance gate the `/issue-{start,finish,yolo}` skills read (convention: `project-scaffolding#83`).*

- design spec applies: yes
- scope note: the app and the presenter; the stage follows the session theme
- paths:
  - app/webapp/static/**/*.css
  - app/webapp/static/**/*.{js,html}
- key views:
  - /           (Sessions · Plan · Groups · Results tabs, Settings behind the header gear)
  - /presenter  (the live cockpit)
  - /stage      (what Zoom sees — session theme, not the fleet design)

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) — hand-authored Mermaid of this repo's structure. Update it in the same PR as any material structural change (a new route family, process, or `src/` package).

## CI expectations

- **The Mac nightly is the one CI; this repo has no hosted workflow.** project-scaffolding's `nightly-mac` reads `[ci.nightly]` in `.fleet.toml` and checks `main` from a fresh `.venv`: when it has moved since the last green night, and every Sunday. A PR or a push starts no run, so `/issue-finish` has none to wait on.
- **Advisory, not a merge gate:** the local gate (`scripts/verify-before-ship.ps1`) is the per-change contract. A red night is reported as an issue titled `main's nightly gate is red`.
- It runs the unit suite, the WebKit e2e leg and an iOS Simulator smoke of `/`, on Python 3.12. Tests marked `windows_only` or `needs_chromium`, and the lint and ratchet stages, run only in the local gate; the markers are explained in [`docs/setup/verification.md`](docs/setup/verification.md).
- A runner can be much slower than the dev PC, so an e2e step waits for an explicit state, such as a card being open, before it acts, instead of trusting that a click has landed.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`fleet_ratchets.glossary_ratchet`) in the gate fails a new use of a word either lists under _Avoid_.
