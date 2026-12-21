# Poltermouse Manual Verification Checklist

Target platform: **Windows 11** (Per-Monitor V2 DPI, Win32 `SendInput` + `WH_KEYBOARD_LL`/`WH_MOUSE_LL` hooks, DPAPI, SAPI TTS).  
Notes for **Linux X11** are included where behavior differs.

> **Legend:** Check off each item (`- [x]`) only after observing the expected outcome live. Mark any item `FAIL` with build/provider notes and display configuration.

---

## 0. Test Environment (Record Before Starting)

- [ ] OS & build: Windows 11 `________` (or Linux X11 / DE: `________`)
- [ ] Displays & scaling: e.g. `#1 2560×1440 @ 150% (Primary)`, `#2 1920×1080 @ 100% (Left / negative X)`
- [ ] Active provider / model: `openai_api` (`gpt-6-luna` / `gpt-6.1-terra`), `codex_sub`, `claude_code`, `gemini_sub`, `gemini_api`, or `deepseek_api`
- [ ] Voice mode tested: `gpt-live-1.2` WebRTC and/or `local_free` (Whisper `base.en`)
- [ ] Audio devices: Mic `________`, Speakers/Headset `________`

---

## 1. Setup & Mode Verification

### 1.1 Pure Mouse & Keyboard Default vs Full Mode
- [ ] **Default ON:** Launch Poltermouse with a fresh config (`%USERPROFILE%\.poltermouse\config.json` removed or backed up).
  - **Expected:** Dock mode badge displays **`M&K`**; Preferences → Limits & Bench shows *Pure Mouse & Keyboard mode (Recommended)* **ON**.
  - **Pass/Fail:** Badge = `M&K`, toggle checked by default.
- [ ] **DOM Bridge & Macros Disabled in Pure M&K:** Open Preferences → Limits & Bench while Pure M&K is **ON**.
  - **Expected:** Chrome DOM Bridge row shows the note *"Disabled in Pure Mouse & Keyboard mode — no browser debugging bridge"*, and no DOM/macro replay executes when running a Chrome task (no `dom_*` calls, no `macro/0px` step logs).
  - **Pass/Fail:** Chrome tasks execute strictly via real mouse/keyboard input.
- [ ] **Toggle OFF Comparison:** Toggle Pure M&K **OFF**, click Save/Apply.
  - **Expected:** Dock badge flips to **`Full`**; DOM Bridge and Local Macro Replay become enabled and preserve prior saved toggle states when toggled back ON.
  - **Pass/Fail:** Switching ON ↔ OFF updates badge and restores saved DOM/macro preferences cleanly.

### 1.2 DPAPI Key Storage (Windows)
- [ ] Enter an API key (OpenAI / Gemini / DeepSeek) in Preferences → Models & Keys and save.
- [ ] Inspect `%USERPROFILE%\.poltermouse\config.json` in a text editor.
  - **Expected (Windows):** `openai_api_key` / `gemini_api_key` / `deepseek_api_key` values start with **`dpapi:`** followed by base64 ciphertext — **never plaintext**.
  - **Note (Linux X11):** DPAPI is Win32-only; config file permissions should be `0600`.
- [ ] Restart Poltermouse and open Preferences → Models & Keys.
  - **Expected:** Key reloads cleanly and API calls authenticate without re-entry.
  - **Pass/Fail:** Ciphertext at rest + working decrypt on restart.

### 1.3 Global Hotkeys & Collision Feedback
- [ ] With another app focused, press **`Ctrl+Shift+Space`**.
  - **Expected:** Floating Command Dock toggles hide/show immediately.
- [ ] Press **`Alt+Shift+L`**.
  - **Expected:** Live Voice session starts/ends immediately.
- [ ] **Collision check:** Temporarily bind `Ctrl+Shift+Space` or `Alt+Shift+L` in another app (e.g. PowerToys/IDE) and launch Poltermouse.
  - **Expected:** System tray tooltip changes to *"Poltermouse — Desktop Operator (global hotkey partially unavailable)"* and the dock orb tooltip shows *"Alt+Shift+L unavailable"* when `toggle_live` failed to register.
  - **Note (Linux X11):** X11 uses `XGrabKey` ignoring CapsLock/NumLock; verify no crash if keysyms are unavailable.
  - **Pass/Fail:** Both hotkeys work when free, and partial-registration warning appears on conflict.

---

## 2. Compact Dock States & Task Lifecycle

### 2.1 Visual Dock States
- [ ] **`idle`:** Resting dock shows calm border, mic icon in orb, no Pause/Queue buttons visible.
- [ ] **`listening`:** Active voice session shows green acoustic bars in orb, mute + end-session buttons + usage timer visible.
- [ ] **`working`:** Active desktop task shows working/blue orb ring, **Pause**, **Queue (`+`)**, and red **Stop** square buttons.
- [ ] **`paused`:** Clicking Pause turns ring amber, swaps Pause icon to Play/Resume, placeholder says *"Task paused · Enter to steer · Ctrl+Enter queues · Esc stops"*.
- [ ] **`error`:** Trigger an error (e.g. remove API key and submit a task).
  - **Expected:** Red/coral error ring + toast message (with Key button when error mentions API key).
  - **Pass/Fail:** All 5 states render distinctly with correct contextual controls.

### 2.2 Submit, Steer, Queue & Popover
- [ ] **Typed Submit (`Enter` while idle):** Type `"Open Notepad"` and press `Enter`.
  - **Expected:** Task starts immediately and dock enters `working`.
- [ ] **Steer (`Enter` while working):** While a multi-step task is running, type a correction (e.g. `"use Calculator instead"`) and press `Enter`.
  - **Expected:** Toast reads *"Steering: …"* and the running task adapts without restarting from step 0.
- [ ] **Queue (`Ctrl+Enter` or `+` button while working):** Type a follow-up task and press `Ctrl+Enter` (and test clicking `+`).
  - **Expected:** Toast reads *"Queued (#1): …"*, Progress Pill displays **`Q:1`**, and the queued task auto-starts **only after** the active task completes without aborting.
- [ ] **Progress Pill & Task Popover:** Click the slim Progress Pill above the dock while working/queued.
  - **Expected:** Popover expands showing active task, elapsed time, step count, last action, queue list (with run-now / remove / clear controls). Clicking again collapses it.
  - **Pass/Fail:** All queue actions work and pill hides when completely idle with empty queue/checkpoint.

### 2.3 Pause / Resume / Discard
- [ ] **Pause mid-task:** During a multi-step task, click **Pause** on the dock or popover.
  - **Expected:** Action halts, held mouse/keyboard inputs release, OS cursor is restored, task remains indefinitely paused (does **not** auto-resume after 3s).
- [ ] **Resume with checkpoint context:** Click **Resume**.
  - **Expected:** Task resumes from saved checkpoint context without repeating completed steps.
- [ ] **Discard checkpoint:** Abort/pause a task so the Paused Checkpoint section appears in the popover, then click **Discard**.
  - **Expected:** Checkpoint clears immediately from popover and pill.
  - **Pass/Fail:** Pause holds indefinitely, Resume continues cleanly, Discard clears state.

### 2.4 Stop vs End Session vs Quit Distinction
- [ ] **Stop Current Task** (red square button, dock menu, tray menu, or `Esc`):
  - **Expected:** Stops active task **only**. If Live Voice is connected, voice stays connected and returns to `listening`/`muted` (toast/orb flashes `Stopped`, then returns to listening).
- [ ] **End Live Session** (phone-off button, dock/tray menu):
  - **Expected:** Disconnects voice & stops mic/video capture; Live Orb hides; Poltermouse Dock remains open in `idle`.
  - *Known check:* Watch for UI freeze (2–6s) while worker threads join on End Live Session.
- [ ] **Quit Poltermouse** (dock X / `Ctrl+Q`, tray menu, Preferences Quit button):
  - **Expected:** Stops voice, closes engine/overlay/hotkeys, restores OS cursors, exits process completely (no leftover tray icon or python overlay subprocess in Task Manager).
  - **Pass/Fail:** Each of the three controls has strictly its scoped effect.

---

## 3. Live Voice & Interruption

Test **both** `gpt-live-1.2` (WebRTC) and `local_free` (Whisper + subscription) if configured.

### 3.1 GPT-Live 1.2 (WebRTC Live Video + Voice)
- [ ] Click orb / `Alt+Shift+L`.
  - **Expected:** Top-center Live Orb appears (`Connecting` → `Listening`); dock timer updates (`0:01 · … tok`); live screen video streams (no repeated screenshot capture loop).
- [ ] Speak a command (e.g. *"Open a new browser tab and go to example.com"*).
  - **Expected:** Poltermouse responds concisely and executes the desktop actions itself.
- [ ] **Speaker self-echo & barge-in:** While Poltermouse is speaking a reply, verify its own speaker audio does **not** trigger false self-interruption. Then speak over Poltermouse loudly.
  - **Expected:** Playback stops immediately (`clear_playback`) and Poltermouse listens to your new input.
- [ ] **Live steering by voice:** While a desktop task is running, say *"Stop clicking that, open Notepad instead"*.
  - **Expected:** Live task adapts mid-flight.
- [ ] **Spoken stop command:** Say *"Stop"* / *"Cancel"* during an active action.
  - **Expected:** Task stops immediately; live voice session stays connected.
- [ ] **Spoken pause / resume / end-session:** Test saying *"Pause"*, *"Resume"*, and *"End session"*.
  - **Expected:** Verify actual engine state matches spoken response. *(Known review gap: verify whether `on_pause_task` / `on_end_session` are wired in `app.py` for GPT-Live.)*
- [ ] **Mute toggle:** Click orb or dock mic button.
  - **Expected:** State switches to `Muted`, mic level drops to `0`, no speech sent. Clicking again unmutes cleanly.

### 3.2 Local Free Voice (Whisper + Subscription, $0 API)
- [ ] Select `local_free` in Preferences → Voice and start voice.
  - **Expected:** Status shows local Whisper loading → ready; usage chip reads **`Local $0 · m:ss`**.
- [ ] Speak a simple desktop command.
  - **Expected:** Transcript shows recognized speech, routes to configured subscription backend, executes task, and speaks summary via **Windows SAPI** (`System.Speech`) hidden PowerShell window (no flashing console window).
- [ ] **Windows SAPI TTS cancellation:** While SAPI is speaking a long summary, click **Stop** / **End Live Session** (or say *"Stop"* once TTS ends).
  - **Expected:** Hidden PowerShell TTS process terminates promptly with no lingering audio. *(Known limitation: mic is gated while TTS is speaking, so voice barge-in during TTS does not trigger.)*
- [ ] **Spoken pause / resume / end-session check:** Say *"Pause"*, *"Resume"*, *"End session"*.
  - *Known review gap:* Check whether spoken *"pause"*/*“resume”* actually pause/resume the engine (currently `app.py` omits `on_pause_task` / `on_resume_task` / `on_end_session` when constructing `LocalVoiceSession`).
- [ ] **Mic health check (Windows):** Open Preferences → Voice.
  - **Expected:** Populates mic dropdown via `sounddevice` without calling Linux `pactl` or throwing a dict/str TypeError.
  - **Pass/Fail:** Both voice modes capture, act, mute, and clean up reliably.

---

## 4. Desktop Actions & User Input Precedence

- [ ] **Pure M&K New Tab (Zero Shell Spawning):** In Pure M&K mode with Chrome/Edge focused, ask *"Open a new tab"*.
  - **Expected:** Sends real **`Ctrl+T`** via `SendInput` (no `open_app` / `open_url` / shell spawning / Process Explorer child browser spawn).
- [ ] **Multi-Action Batching:** Ask to fill a 3-field form or click 2 checkboxes + Apply on a single visible screen.
  - **Expected:** Independent visible actions execute in a single batched turn rather than 1 action per turn.
- [ ] **Small Targets & Zoom / Red Crosshair Recovery:** Ask to click a tiny icon or dense toolbar control (~14–18 px).
  - **Expected:** If first click produces `[NO_VISUAL_CHANGE]`, next screenshot includes a red crosshair marker at the missed spot and/or triggers a 1:1 native `zoom(x,y)` crop to hit accurately.
- [ ] **Scrolling:** Ask to scroll down and back up a long webpage or document.
  - **Expected:** Smooth wheel scrolling in the correct direction (`+down`, `-up`) without inverted ticks.
- [ ] **Smooth Drag & Release:** Ask to drag a slider, scrollbar thumb, or window title bar from A to B.
  - **Expected:** Interpolated smooth motion (no instant teleport breaking drag targets), and mouse button is **guaranteed released** at the destination.
- [ ] **Window Switching:** Ask to switch between two open apps using `Alt+Tab` (Pure M&K).
  - **Expected:** Foreground window switches properly; subsequent typing goes to the newly focused window.
- [ ] **UIPI Elevated Window Warning (Windows):** Open an elevated app (e.g. Administrator Command Prompt or Task Manager) and instruct Poltermouse to click/type in it.
  - **Expected:** Fails cleanly with **`Input blocked by Windows UIPI (elevated/protected window)`** instead of silently succeeding or crashing.
- [ ] **Physical User Takeover (Input Precedence):**
  - [ ] Start a multi-step task and **move the physical mouse** >110 px.
    - **Expected:** Task aborts immediately with `User moved mouse (...)`.
  - [ ] Start a task and **press a physical key** (or click/scroll).
    - **Expected (Windows):** `WinSafetyMonitor` low-level hook interrupts immediately (`User pressed key` / `User clicked mouse` / `User scrolled mouse`).
  - [ ] Start a task and press **`Esc`** (single `Esc` when armed on Windows; double `Esc` on Linux X11 or when unarmed).
    - **Expected:** Task aborts immediately.
- [ ] **No Stuck Keys / Buttons After Abort:** Abort a task mid-drag or mid-shortcut (e.g. while holding `Ctrl`/`Shift`/left mouse button).
  - **Expected:** Typing normally in Notepad produces lowercase letters (not stuck `Ctrl+...` or `SHIFT`), and moving the mouse does not highlight/drag items.
  - **Pass/Fail:** Every action uses real input, recovers cleanly, and yields immediately to physical user input.

---

## 5. On-Screen Annotations

Ask Poltermouse to draw each annotation kind on top of a visible app (e.g. Notepad or a browser page):

- [ ] **`text`:** Floating frosted text note appears at target coordinates with crisp wrapping and left ink bar.
- [ ] **`pen` / `freehand`:** Smooth curved stroke following `points` JSON array (no jagged segments).
- [ ] **`marker`:** Translucent highlighter band/stroke leaving underlying screen text clearly readable.
- [ ] **`background`:** Semi-transparent rounded panel framing an area (with optional title text).
- [ ] **`circle`:** Animated pulsing ring framing a button/control.
- [ ] **`box`:** Rounded highlight rectangle framing a region.
- [ ] **`arrow`:** Curved shaft with crisp arrowhead pointing accurately at `(x2, y2)`.
- [ ] **`underline`:** Crisp underlined stroke below target text.
- [ ] **Targeted `eraser`:**
  - [ ] Erase by **`id`** — removes only the matching annotation.
  - [ ] Erase by **region (`w > 0, h > 0`)** — removes only annotations intersecting that rectangle.
  - [ ] Erase with **`undo_last=true`** — removes only the most recently added annotation.
- [ ] **Clear All:** Click dock eraser button (or say *"Clear all drawings"* / run `clear_screen_drawings`).
  - **Expected:** All annotations vanish immediately; underlying app remains untouched.
- [ ] **Pointer Independence:** While moving your physical mouse around the desktop during/after annotations:
  - **Expected:** Physical OS cursor stays visible and unaffected; drawing never hides, warps, or steals clicks (100% click-through).
- [ ] **Placement Clamping & Orb Non-Overlap:** Draw text/callouts near the extreme right/bottom edges and near the top-center Live Orb.
  - **Expected:** Text callouts clamp inside viewport margins and avoid the top-center orb safe zone (`260×72 px`). *(Known limitation: `background` kind and raw geometric shapes are not automatically shifted away from the orb rect.)*
  - **Pass/Fail:** All 8 kinds + targeted erase + clear all render cleanly and remain 100% click-through.

---

## 6. Multiple Displays & DPI Scaling

Repeat key checks across **100%**, **125%**, **150%**, and **200%** Windows display scaling where available.

- [ ] **Primary Monitor Scaling (100% / 125% / 150% / 200%):**
  - **Expected:** Click coordinates, click ripples, and annotations land on the exact center of small buttons (no offset drift from DPI virtualization).
- [ ] **Secondary Monitor on RIGHT (positive X, e.g. `+1920, 0`):** Select monitor `#2` in Preferences → Limits & Bench and save.
  - **Expected:** Capture, Live Orb (top-center of `#2`), overlay canvas, AI cursor, clicks, and annotations all appear on `#2` accurately.
- [ ] **Secondary Monitor on LEFT (negative X, e.g. `-1920, 0`):** Position `#2` to the left of `#1` in Windows Display Settings, select `#2`, save.
  - **Expected:** Capture, Live Orb, overlay canvas, clicks, drags, and annotations land accurately at negative X coordinates without snapping onto `#1`.
- [ ] **Mixed-DPI Dual Monitors (e.g. `#1 @ 150%`, `#2 @ 100%`):**
  - **Expected:** Switching monitor index in Preferences moves orb, overlay, and action targets cleanly with zero scaling jump.
- [ ] **Cursor Preview Demo check:** Click *Preview Cursor* in Preferences → Appearance while `#2` is selected (and engine not yet running).
  - *Known review bug:* Verify whether preview appears on `#2` or falls back to primary `#1` (`_demo_cursor_live` omits `monitor_rect`).
  - **Pass/Fail:** Overlay, orb, clicks, and annotations match the selected display across tested DPI scales.

---

## 7. Security, Approvals & Session Cleanup

### 7.1 Consequential Action Approval Dialog
- [ ] **Deny-Default:** Trigger a risky key combo (e.g. `Alt+F4`, `Ctrl+Q`, `Shift+Delete`) or destructive text command (e.g. `rm -rf`, `del /s`, `reg delete`).
  - **Expected:** Approval dialog pops up, shows redacted reason + category, and **`Deny` button has keyboard focus** (pressing `Enter` or `Esc` denies).
- [ ] **Consequential Click:** Ask Poltermouse to click a button labeled `"Delete"`, `"Place Order"`, `"Send"`, or `"Uninstall"`.
  - **Expected:** Approval dialog appears **before** click executes (when OCR grounder reads the label; note: verify behavior in Pure M&K and if OCR is unavailable).
- [ ] **Approval Unblocking on Cancel / Timeout:** Open an approval dialog, then click **Stop** / `Esc` / **Quit Poltermouse** (or close dialog with window X).
  - **Expected:** Approval dialog closes immediately, returns `Deny`, worker thread unblocks cleanly with zero hang.
- [ ] **Allow Once:** Click Allow once on a safe test trigger (e.g. `Ctrl+Q` on an empty Notepad or disposable test window).
  - **Expected:** Action executes once; next risky action prompts again.

### 7.2 Secret Redaction (UI, Logs, History)
- [ ] Type or trigger a command/error containing a fake secret (e.g. `sk-test1234567890abcdef`, `Bearer abcdef12345`, `password=supersecret`, `AIzaSyTestKey1234567890123456`, or a valid-Luhn test card string / `OTP 123456`).
- [ ] Check:
  - [ ] Dock **HudToast** / **ProgressPill** / **TaskPopover** / **ApprovalDialog** show **`[REDACTED]`** instead of the secret.
  - [ ] `%USERPROFILE%\.poltermouse\live.log` contains no plaintext secret or transcript text.
  - [ ] `%USERPROFILE%\.poltermouse\config.json` `command_history` does **not** persist sensitive commands/secrets.
  - **Note (Linux X11):** Verify `~/.poltermouse/live.log` has `0600` permissions.

### 7.3 Capture Cleanup & Cursor Visibility
- [ ] **End Live Session cleanup:** Start Live Voice, confirm mic indicator in Windows Taskbar is ON, then click **End Live Session**.
  - **Expected:** Windows mic privacy indicator turns OFF, Live Orb disappears, no WebRTC video/audio capture continues.
- [ ] **Cursor visibility after Normal Quit:** Start a task with *Transform system cursor* ON, then quit Poltermouse normally.
  - **Expected:** Standard Windows OS Arrow / I-Beam / Hand cursors are immediately visible and normal.
- [ ] **Cursor visibility after Forced Stop / Task Kill:** Start a task while AI cursor is active and force-kill the `poltermouse` overlay subprocess (or click Stop abruptly).
  - **Expected:** Parent-side `restore_system_cursors()` (`SPI_SETCURSORS`) restores normal Windows cursors; verify cursor does not remain invisible.
  - **Pass/Fail:** Zero unredacted secrets, zero stuck approvals, mic/video stops on end session, OS cursor always visible.

---

## 8. Sign-Off Summary

- [ ] **Section 1 — Setup & Mode Verification:** PASS / FAIL / Notes: `________`
- [ ] **Section 2 — Dock States & Task Lifecycle:** PASS / FAIL / Notes: `________`
- [ ] **Section 3 — Live Voice & Interruption:** PASS / FAIL / Notes: `________`
- [ ] **Section 4 — Desktop Actions & Input Precedence:** PASS / FAIL / Notes: `________`
- [ ] **Section 5 — On-Screen Annotations:** PASS / FAIL / Notes: `________`
- [ ] **Section 6 — Multiple Displays & DPI Scaling:** PASS / FAIL / Notes: `________`
- [ ] **Section 7 — Security, Approvals & Cleanup:** PASS / FAIL / Notes: `________`
