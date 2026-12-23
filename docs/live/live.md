# Presenting live

**Open presenter** (Sessions tab) makes the session live and opens `/presenter` on the second monitor; **Open stage window** opens `/stage` — drag it to the display OBS captures and double-click it for full screen. Both follow one state owned by the server and pushed over the `/ws` WebSocket: every view only sends *intents* (next, blackout, timer…), so the stage and the presenter can never disagree.

| Key (stage or presenter window) | Action |
|---|---|
| → · PageDown · ↓ · N · click | next item (a presentation clicker works; so does a click on the presenter's "on stage now". A click on the **stage window** goes on only when **Settings → Live tools → Clicking the stage** is on — off by default, so a stray click cannot move the presentation; a double-click on the stage is always full screen. With it off, a click on the stage **re-applies the item's camera layout** in OBS instead — see [OBS](../integrations/obs.md)) |
| ← · PageUp · ↑ · P | previous item (hidden items are skipped, as by next; click one in the presenter's filmstrip to open it) |
| B · . | blackout |
| T | the item's timer: start / pause |
| M · + | the item's timer: +1 min |
| Space | capture start / stop (activities); on a quiz question while its answers are open, **lock the answers** (the reveal); on any other item with a timer, timer start / pause |
| Home · End | the first · the last item that is not hidden |

The presenter shows what is on stage, the next item and the four after it **by title**, the speaker notes (and, for an activity, the prompt to paste in the chat with a Copy button), the item's timer controls, and the presenter-only clocks: the session clock against the planned duration (ahead / behind), the time left in the current section and when the next break is due. Click any thumbnail in the filmstrip to jump there. **Start the session over** (the ↺ next to ×) goes back to the first item with no clocks, timers, captures or chat — after a rehearsal, say; nothing is deleted: the run so far stays in the session folder as `live-<date>-<time>/`. On a wide screen (a 1920×1080 second monitor) the cockpit fits one screen with no page scroll, in four columns: what is on stage with its notes and the clocks · what comes next with the music · the item's own card (quiz, capture or timer) · the Zoom chat, full height. Notes, clocks and music take only the room their content needs (long notes scroll inside their card); below 1500 px wide the chat moves under the item card.

Under the notes, the **Copilot** card switches the [live copilot](../integrations/copilot.md) on and off and shows its hints.

The live position, clocks, timers and music are mirrored to `live/state.json` and every item change, clock and timer event is appended to `live/events.jsonl`. Saving the plan while live reloads it in place.

An item's timer is idle, running, paused or done, derived in one place and sent to every view as `mode`: [timer-state.md](timer-state.md).

**Closing or reloading the stage** loses nothing: the position, timers, blackout and the running capture live on the server, so a reloaded or reopened stage window comes back on the same item and step (an end-to-end test keeps it so).

**After a restart** (`tray.bat --restart`, a crash): the session that was live comes back live by itself — no **Go live** — at the same item, with its clocks, timers, quiz game and music (see [Music](../integrations/music.md)); the log says `ℹ️ live: session … resumed after a restart`, and its `session_live` event in `events.jsonl` carries `"resumed": true`. Only a session that was still live: one you closed (×) never comes back by itself (its `state.json` says `"live": false`), and going live by hand still restores its position, clocks and timers. The app remembers which session is live in `data/live.json` (this PC only). `live.resume_on_start: false` in `config/config.json` turns this off. The stage's look comes from `assets/themes/default.css` plus the session's own optional `theme.css`; the session's own **Session settings** card (Sessions tab, an open session) sets its **language on the stage** (English or Español: the words the stage says by itself — the hint under activities, "Write your answer in the chat" / "Escribe tu respuesta en el chat", default titles such as "Break" / "Descanso", the breakout rounds and room counts, and every word of the quiz the audience reads, on the stage and on the phones: "Locked in" / "¡Respuesta registrada!") and, optionally, a hint of your own instead of the language's. The phone's join screen speaks the language of the session on stage; the presenter's controls stay in English. After changing the language, reload the stage and the phones.

## A capture's status

An activity's capture is a list of `[start, stop)` windows. Its status is read from that list by one function, `capture_status` in `src/live/capture_state.py` (`CaptureStatus`, machine `capture-status` in `.fleet.toml`): no window is `idle`, an open last window is `live`, a closed one is `stopped`. `CaptureService` calls `advance` before it opens or closes a window, and `advance` refuses a move the table does not list. The snapshot's `capture` block carries the derived `idle`, `live` and `stopped` flags beside `status`, which the presenter's capture card and the phone remote read instead of spelling the states.

| Status | Meaning | Moves to |
|---|---|---|
| `idle` | no window was ever opened; answers are not counted yet | `live` |
| `live` | the last window is open; every participant message counts | `stopped` |
| `stopped` | the last window is closed and the result is frozen | `live` (a reopen starts a new window) |

## The coalesced push

A burst of chat messages (a capture), joins or answers (a quiz) would push a full snapshot to every view per event. The first event schedules one push `PUSH_EVERY_S` (0.25 s) later and the events that arrive while it waits ride on it, so a burst costs at most four pushes a second. The latch has two states, declared once in `src/live/push_latch.py` (`PushState`, machine `push-latch` in `.fleet.toml`); `CaptureService` and `QuizService` each hold one `PushLatch` and call `push_soon`, and nothing else writes the flag. `advance` is the only code that moves it and refuses a move the table does not list.

| State | Meaning | Moves to |
|---|---|---|
| `idle` | no push is waiting; the next event schedules one | `scheduled` |
| `scheduled` | a push is due within `PUSH_EVERY_S`; events that arrive now ride on it | `idle` |

If the event loop refuses the timer, the latch goes back to `idle`, so a closed loop cannot leave pushes dropped for good. A new service that coalesces pushes holds a `PushLatch` instead of a flag of its own.
