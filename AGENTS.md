# Poltermouse

Open-source alternative to OpenAI Skydive: a real-time AI operator that watches the screen, clicks, types and draws.
Python, PyQt5. Linux (X11) and Windows. Models: OpenAI, Claude, Gemini, DeepSeek, or a Codex / Claude / Gemini CLI subscription.

- Repo: https://github.com/usmansharjeel619/poltermouse (public, MIT)
- Local clone: `D:\Freelance Projects\livedesk` (this PC, Windows 11)
- Website: https://usmansharjeel619.github.io/poltermouse/ (GitHub Pages, deploys `site/` on push to `main`)
- Notion: [project](https://app.notion.com/p/43c8fe6dd3f681b1b8d2c5b8275de751), tasks in Engineering HQ > Completed work

## Layout

| Path | Contents |
|---|---|
| `poltermouse/app.py` | Entry point (`python -m poltermouse.app`): floating command dock, tray, preferences |
| `poltermouse/skydive.py` | Task engine |
| `poltermouse/tools.py` | Tool schemas and the Pure Mouse & Keyboard system prompt (single source) |
| `poltermouse/safety_policy.py` | Risky-action rules and secret redaction |
| `poltermouse/platform_win.py` | Windows input, window and clipboard backend |
| `poltermouse/backends.py` | CLI-subscription and Gemini / DeepSeek adapters |
| `poltermouse/voice.py`, `local_voice.py`, `audio.py` | Voice modes |
| `poltermouse/grounding.py` | On-screen text and icon finding (Tesseract / RapidOCR) |
| `poltermouse/dom_bridge.py`, `chrome_extension/` | Chrome DOM bridge (127.0.0.1:18765, CDP fallback on 9222) |
| `tests/test_operator.py`, `tests/test_skydive_parity.py` | Offline tests (mocked input) |
| `docs/manual_checklist.md` | Live checks to run by hand (none ticked yet) |
| `run_windows.bat`, `run_linux.sh` | Launch scripts |
| `site/`, `.github/workflows/pages.yml` | Landing page (static, no build step) and its Pages deployment |

Local only, not tracked: `.venv\`, `.python\` (project-local Python 3.12, the venv depends on it), `logs\`.
`.python/` and `logs/` are listed in `.git/info/exclude`.

## Windows: install, test, run (PowerShell, from the repo root)

Python must be **3.12 or lower**: `rapidocr-onnxruntime>=1.4.0` has no release for 3.13. The README and
`run_windows.bat` do not say this, so on a PC with only 3.13 the script's own install step fails.

Install:

```powershell
uv python install 3.12 --install-dir "$PWD\.python" --no-bin --no-registry
.\.python\cpython-3.12.14-windows-x86_64-none\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install --timeout 120 --retries 10 -r requirements.txt
```

Test (also writes test events to `~\.poltermouse\live.log`, reloads the normal Windows cursors and binds a loopback port):

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
.\.venv\Scripts\python.exe -m unittest tests.test_operator tests.test_skydive_parity tests.test_speed
```

Start (detached):

```powershell
$root = 'D:\Freelance Projects\livedesk'
New-Item -ItemType Directory -Force "$root\logs" | Out-Null
$env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'; $env:HF_HOME = "$root\.python\hf"   # keeps voice model downloads on D:
Start-Process "$root\.venv\Scripts\pythonw.exe" -ArgumentList '-X','faulthandler','-m','poltermouse.app' -WorkingDirectory $root `
  -RedirectStandardOutput "$root\logs\poltermouse.out.log" -RedirectStandardError "$root\logs\poltermouse.err.log"
```

On this PC, double-clicking `logs\start-poltermouse.cmd` (local, ignored) starts it without a console window.
`run_windows.bat` should also work now that `.venv` exists (not tried).

Stop: the `×` on the dock, or tray icon > Quit Poltermouse. Forced stop:

```powershell
Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object CommandLine -match 'poltermouse' |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
```

Force-stopping during a task can leave the mouse pointer invisible. Restore it with:

```powershell
Add-Type -Name C -Namespace Pm -MemberDefinition '[DllImport("user32.dll")] public static extern bool SystemParametersInfo(uint a, uint b, IntPtr c, uint d);'
[Pm.C]::SystemParametersInfo(0x57, 0, [IntPtr]::Zero, 0)
```

## Rules

- The app controls the real mouse and keyboard. Do not give it a task unless the owner asks.
- Never put API keys in tracked files. The app keeps them in `~\.poltermouse\config.json`.
- Commit, push or change the GitHub repo only when the owner asks.

## Current state (21 December 2026)

- Renamed from LiveDesk to Poltermouse on 21 December 2026: package, `POLTERMOUSE_*` variables, `~/.poltermouse`,
  Chrome extension, docs and site. On first start the app and its model CLIs copy `~/.livedesk` once
  (`migrate_user_data` in `poltermouse/config.py`); the old folder is left in place. 117 of 117 offline tests pass.
  The renamed app was not started. Screenshots (PNG and the site's WebP) still show the old name.
- The Windows parity and Pure Mouse & Keyboard work was committed and pushed on 21 December 2026. It adds:
  - Pure Mouse & Keyboard mode, **on by default**: no shell, DOM, OCR-click, clipboard or app-launch tools, and
    no Chrome bridge or macro replay. CLI: `--pure-mk` / `--allow-shortcuts`.
  - Approval before risky keys, typed commands and clicks, secret redaction, and DPAPI-encrypted API keys.
  - Windows input and safety: release of held keys and buttons, global hotkeys, negative-origin monitors.
  - Pause, resume, steering and task queue; more on-screen drawing tools and a drawing eraser.
  - The `msvcp140.dll` fix in `poltermouse/__init__.py` (PyQt5's old copy crashed `onnxruntime` at start).
- Tests: 68 of 68 pass on this PC. All 32 modules under `poltermouse` compile and import.
- Not verified: the app was not started with these changes. No real task, provider or CLI backend, voice, hotkey,
  overlay drawing, approval dialog on a live screen or Chrome bridge was tried. Linux was not tested.
- At the last setup check (20 December 2026) no API key was set and the default provider was OpenAI API.
- 21 December 2026, after pulling the speed work (`7269a1b`) to this Windows PC: `comtypes` 1.5.0 installed in `.venv`,
  112 of 112 offline tests pass, and the new modules import. The app was not started, so none of it is verified live.

## Speed work (21 December 2026, Linux clone)

Done on the owner's Linux PC at `/mnt/4TB_Storage/livedesk` after comparing with
[OsmoDive](https://github.com/shreyvaughn/osmodive). Method and numbers: `docs/performance.md`.

- Local commands (`poltermouse/commands.py`): exact requests such as "next tab" or "page down" run with no model call.
- Read-only control names through AT-SPI / UI Automation (`poltermouse/a11y.py`, `a11y_worker.py`).
- Local Voice: 20 ms chunks, early decode, CUDA Whisper with CPU fallback.
- Codex and Claude Code backends stream actions, keep one session per task, prepare the next one while idle
  (one small fixed turn per task) and retry a silent round once before any action has run.
- A "open Docs, search in a new tab, write a report" request opens both pages locally (Full mode only).
- A request typed in the dock now acts on the application behind it. Before, the dock was still the active
  window and the first model round saw only the dock.
- Tests: 112 of 112 pass on Linux. Real-app runs (Writer, Calc, JS Paint, Calculator, Wikipedia) on an isolated display: `results/realworld-20261221.json`, 8 of 9 passed. `tests/research_bench.py` runs that request end to end on a throwaway Xvfb
  display: median 13.2 s with Codex `gpt-6-luna`, 9.2 s with Claude Code `sonnet`, 3 of 3 correct each.
- The app was started on a throwaway Xvfb display (xfwm4 with compositing, a copy of the settings) and a request
  was typed in its dock: 5.0 s with Codex and 3.8 s with Claude Code for a two-action task.
- Not verified: Windows (none of this was run there), the real Google pages, voice with the new session warm-up,
  Gemini and DeepSeek backends, and long idle periods.
- Seen, not fixed: after SIGTERM the app leaves its `poltermouse.desktop --clipboard-server` child running.
- To run anything with a model on Linux without touching the real desktop, copy the approach in
  `tests/research_bench.py`: `open_url` starts `google-chrome <url>`, which would open tabs in the owner's browser
  unless a wrapper with its own `--user-data-dir` is first in `PATH`.

## Website and publicity (21 December 2026)

- README and site are product pages (owner's request): no dates, test-diary wording, failed runs or success rates in
  the copy. Claims must still be backed by the repo. Keep "Skydive" out of the H1 and images.
- Benchmarks and media come from `results/benchmark-poltermouse.json` and `docs/assets/demo-poltermouse/`
  (Linux ARM64 server, Xvfb, default Pure Mouse & Keyboard mode, `claude_code` / `sonnet`): 9 of 10 passed.
  The slide deck failed, so don't advertise presentations.
- Recheck the Skydive facts after 2 January 2027. Posting anywhere needs the owner's approval; Hacker News bans
  AI-written posts.

## Open bugs (found in the 21 December 2026 run)

- After a typed correction, a key press can go to the app's own command bar (its single-Escape handler could also
  react if it had focus).

Fixed on 22 December 2026 (142 of 142 offline tests pass on Windows; no live desktop run):

- The app's own Escape presses no longer trigger the stop (`AgentEscapeGuard` in `poltermouse/executor.py`).
- CLI backends send no account email or user folder where the CLI allows it (`poltermouse/backends.py`). Claude Code
  runs with a blank profile in `~/.poltermouse/claude-cli` and shares the normal sign-in; this relies on
  undocumented behaviour of `claude` 2.1.354 and falls back to the normal profile if sign-in fails. `codex exec`
  cannot drop `~/.codex/AGENTS.md`. The Gemini path is untested. Prompts forbid filling in unstated personal details.

Checked on the Linux server (22 December 2026, `30b625d`, Xvfb): 142 of 142 tests; the app's Escapes did not abort;
a user double Escape aborted 15 of 15 idle and 6 of 6 while typing; the Impress slide task that had failed completed
(52.22 s, one run); 3 email drafts were unsigned. Still open:

- While the app itself presses Escape rapidly, some user double presses are missed (32 of 40 with `xdotool`).
- A press within about 50 ms of the monitor re-arming after an abort is not counted.

If the Claude sign-in cannot be shared with the private profile, the app uses the normal one (which sends the account
email) and now warns once per run (150 of 150 tests on Windows; the toast has not been seen on a screen).

## Known issues on Windows

- The start-up error log showed an unauthenticated Hugging Face Hub warning at start (20 December 2026).
- `libtesseract` is not loaded (the installed Tesseract is not found by name), so grounding uses RapidOCR only.
- `docs/manual_checklist.md` section 3.2 says `app.py` does not pass pause / resume / end-session to Local Voice.
  The code now passes them; not checked live.

## Security notes

- API keys in `config.json` are DPAPI-encrypted on Windows. An older plain-text key is encrypted on the next save.
  `chmod 0600` still does nothing on Windows.
- The Chrome DOM bridge is created only with Pure Mouse & Keyboard **off**. Then, with the bridge on, tasks can
  attach to any Chrome listening on `127.0.0.1:9222` and read and act in its tabs (set `POLTERMOUSE_CDP_PORT` or switch
  the bridge off to avoid that). The bridge on port 18765 now rejects clients that send no extension Origin.
- The click approval depends on OCR reading the label under the pointer; an unread label is not asked about.
- Since 21 December 2026 (owner's request) click approval asks only for money and account- or device-destroying
  labels (pay now, buy now, checkout, place order, delete account, empty trash, factory reset, uninstall), using the
  nearest OCR word only. Delete, send, format, publish and other editing clicks run without asking. Typed text asks
  only for shell-destructive commands. Replies are never spoken unless "Speak replies aloud" is turned on.
- The Gemini subscription backend runs `gemini -y` or `agy --dangerously-skip-permissions`
  (`poltermouse/backends.py`), so the CLI's own tools are auto-approved, outside Poltermouse's mode and approvals.

## Blockers and next action

Owner: open the dock's gear > Models & Keys, then either add an API key or choose the Claude Code or Codex
subscription as the active backend (both CLIs are on this PC).
