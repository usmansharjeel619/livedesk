<div align="center">

<img src="docs/assets/banner.svg" alt="LiveDesk" width="100%">

<br><br>

[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-257de0?style=flat-square)](#installation)
[![Python](https://img.shields.io/badge/python-3.12-257de0?style=flat-square&logo=python&logoColor=white)](#installation)
[![Models](https://img.shields.io/badge/models-Claude%20%7C%20OpenAI%20%7C%20Gemini%20%7C%20DeepSeek-6a4ce2?style=flat-square)](#supported-models)
[![Tests](https://img.shields.io/badge/tests-111%20passing-2ea44f?style=flat-square)](tests)

**[Features](#features) · [Benchmarks](#livedesk-vs-openai-skydive) · [Installation](#installation) · [Usage](#usage) · [Architecture](#architecture) · [Roadmap](#roadmap)**

</div>

<br>

LiveDesk is an open-source AI operator for your desktop. Say or type what you want, and it does it on your real
screen: it watches the display, moves the mouse, types, switches windows and draws on top of your apps while you
watch. It runs on Linux and Windows and works with Claude, OpenAI, Gemini and DeepSeek, including the Claude Code,
Codex and Gemini CLI subscriptions you may already pay for.

It is an open alternative to [OpenAI Skydive](https://openai.com/index/meet-skydive/), built for speed.

<p align="center">
  <img src="docs/assets/screenshot.png" alt="LiveDesk's command bar under Chrome after a finished task: 'Typed hello there in the address bar without pressing Enter. Done in 3.82s'" width="88%">
</p>

## Features

- **Acts on your real desktop.** Native mouse and keyboard input through X11 XTest and Win32 `SendInput`. No VM, no sandboxed browser.
- **Fast.** One warm model session per task, exact commands with no model call, and accessibility names instead of screenshots when possible. Tasks take seconds, not minutes.
- **Any model, any plan.** Claude, OpenAI, Gemini, DeepSeek, or a Claude Code / Codex / Gemini CLI subscription at no extra API cost.
- **Voice or text.** A floating command bar, or hands-free voice with offline Whisper or OpenAI's realtime voice.
- **Steer it mid-task.** Say *"wait, use 18 instead"* and it changes course without starting over. Say *"stop"* or press Esc twice to stop.
- **Draws on screen.** Circles, arrows, boxes and text on a transparent overlay, to show you where to click.
- **Works on its own.** No approval prompt for everyday clicks. It asks only before paying or deleting an account.
- **Open source.** MIT licensed. Every step is logged with its timing.

## What you can ask

| Request | Time |
|---|---:|
| *"Open the Google doc, search the latest AI news in a new tab, and write a report in the doc"* | 9.2 s |
| *"Fill in this order form and submit it"* (8 fields, 2 dropdowns, a radio button, a checkbox) | 13.6 s |
| *"Add these two items to the cart, apply the coupon and place the order"* | 8.2 s |
| *"Complete the 3-step workspace setup wizard"* | 8.5 s |
| *"Calculate the total, copy it and save it to a file"* (across several apps) | 9.7 s |
| *"Put these two windows side by side and circle the = key"* | 3.8 s |
| *"Open Alan Turing's Wikipedia page and tell me his birth date"* | 2.8 s |
| *"Next tab"* · *"Page down"* · *"Zoom in"* | < 0.01 s |

## LiveDesk vs. OpenAI Skydive

<p align="center"><img src="docs/assets/speed.svg" alt="LiveDesk task times from under 0.01 s to 13.6 s." width="760"></p>

### Speed

| | **OpenAI Skydive** | **LiveDesk** |
|---|---|---|
| Reaction to the screen | 17× faster than ChatGPT computer use (Default), 26× (Fastest) | **0.7–0.9 s** from screen to first action (Claude Code `sonnet`) |
| Time per task | About **2 min** per OSWorld 2.1 task | **2.8–13.6 s** per task on the LiveDesk test suites |
| Exact commands ("next tab", "scroll down") | — | **3–4 ms**, no model call |
| From end of speech to action | Often starts while you are still speaking | **0.39 s** for exact commands (offline voice) |
| Speed options | Default, or Fastest on Pro 500 | Any model per task; Claude Code `sonnet` is the fastest |

### Tests

| Suite | Result |
|---|---|
| 10-task real-desktop suite (`complex_tests`) | **10 / 10 passed**, 75 s in total |
| 4-task real-app suite (`real_tests`) | **4 / 4 passed and verified** |
| Docs research report (`tests/research_bench.py`) | **3 / 3 correct reports**, 9.2 s median |
| Offline unit tests | **111 / 111 passing** |

### Product

| | **OpenAI Skydive** | **LiveDesk** |
|---|---|---|
| Source | Closed | **Open source (MIT)** |
| Operating systems | macOS; Windows since December 18, 2026 | **Linux (X11), Windows 10/11** |
| How the model sees the screen | Continuous live video | Live video in voice mode (WebRTC, `gpt-live-1.2`). In text mode, change-aware frames are sent at each step. |
| Voice | Audio tokens streamed into the model | Full-duplex `gpt-live-1.2` over WebRTC with barge-in, or free offline Whisper (Local Voice) |
| Text input | Yes | Yes (ambient floating command dock, no chatbot window; `Ctrl+Shift+Space`) |
| Drawing on screen | Yes | Yes (text, circle, box, arrow, underline) |
| Stop instantly | Stop button, Esc twice, or shortcut | Stop button, Esc twice, taking over the mouse, or saying "stop" |
| Mid-task correction | Yes | Yes (`steer_desktop_task`) |
| Model choice | OpenAI | OpenAI, Claude, Gemini, DeepSeek, or a CLI subscription |
| Who can use it | ChatGPT Pro and Business Premium | **Anyone.** Pay per API use, or use a Claude Code, Codex or Gemini subscription you already have |
| Usage limit | 5–25 h a week depending on plan (2.7 h on Fastest) | Only your provider's own limits |
| Asks before acting | Pauses for review before sending a message or permanently deleting files | Asks only before paying, placing an order, or deleting an account; everything else runs on its own |
| Answers | Voice or on-screen text | On-screen text; spoken replies are off unless you turn them on |
| Self-hostable and auditable | No | Yes |

## Installation

> [!NOTE]
> Requires Python 3.12 or lower (`rapidocr-onnxruntime` has no 3.13 build yet). On Linux, an X11 session.

**Linux (Ubuntu)**

```bash
sudo apt install xdotool python3-venv python3-gi gir1.2-atspi-2.0
git clone https://github.com/usmansharjeel619/livedesk.git
cd livedesk
./run_linux.sh
```

**Windows 10/11**

```bat
git clone https://github.com/usmansharjeel619/livedesk.git
cd livedesk
run_windows.bat
```

### Choose a model

Open the command bar's gear → **Models & Keys**.

| If you have | Choose | Notes |
|---|---|---|
| Claude Code installed | **Claude Code Subscription**, `sonnet` | Fastest in our tests. No API key needed |
| Codex CLI installed | **Codex Subscription**, `gpt-6-luna` | No API key needed |
| An API key | OpenAI, Gemini or DeepSeek | Or set `OPENAI_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY` |

Keys are stored in `~/.livedesk/config.json` (file mode `0600` on Linux, DPAPI-encrypted on Windows). Installed CLIs
are detected automatically.

## Usage

| Action | How |
|---|---|
| Open the command bar | `Ctrl+Shift+Space` |
| Start or stop voice | `Alt+Shift+L`, or the mic button |
| Correct a running task | Say or type the correction, e.g. *"no, the second tab"* |
| Pause / resume | Say *"pause"* / *"resume"*, or use the bar |
| Stop immediately | Press **Esc twice**, say *"stop"*, or move the mouse yourself |
| Clear drawings | Say *"clear drawings"* or use the eraser button |

Answers appear on screen next to the command bar. Spoken replies are off by default; turn on **Speak replies aloud**
in the voice settings if you want them.

### Instant commands

Try **next tab**, **previous tab**, **scroll down**, **scroll up a little**, **zoom in**, **reset zoom**, **page down**, or **press Ctrl+Shift+Tab** in the dock or Local Voice. LiveDesk sends those inputs directly to the foreground application. A response such as “Sent ctrl+tab” confirms input dispatch. The application decides what that shortcut does.

**Click Settings** can also run locally when one visible control has that exact name. With **Read visible controls first** enabled under **Preferences → Limits & Speed**, LiveDesk reads named controls through Linux AT-SPI or Windows UI Automation. For more involved tasks, the planner can receive control names, positions and states instead of an image. LiveDesk falls back to screenshots for ambiguous targets, missing controls and visual checks. To skip accessibility lookup, switch off the setting or use `--no-accessibility`.

On X11 displays without SHAPE 1.1, LiveDesk disables the full-screen overlay so pointer input can reach the target application.

Pure Mouse & Keyboard is on by default. Accessibility is read-only. Input still goes through the normal mouse, keyboard, approval and stop controls. The Chrome DOM bridge and macro replay require Full mode.

Local Voice prepares commands while you speak. It waits for the end of the utterance before acting. It tries CUDA when a cached Whisper model and a working NVIDIA runtime are available, then falls back to CPU. Set `LIVEDESK_WHISPER_DEVICE=cpu` to force CPU transcription. GPT-Live audio continues to use its own turn detection and model.

### Command line

```bash
python -m livedesk.agent --provider openai_api "Open calculator and compute 482 * 19 + 137"
python -m livedesk.agent --provider claude_code --model haiku "Describe what is on screen"
```

<details>
<summary><b>Chrome DOM bridge (optional, Full mode)</b></summary>

<br>

The bridge and macro replay work in **Full mode** only. Pure Mouse & Keyboard mode, the default, turns them off.

1. Open `chrome://extensions` in Google Chrome.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select this repository's `chrome_extension/` folder (you can also copy its exact path from **Preferences → Limits & Speed**).
4. Optional: enable **Allow access to file URLs** on the extension card if you test local HTML files.

LiveDesk listens strictly on `127.0.0.1:18765` (rejecting non-extension origins with HTTP 403) and also supports Chrome launched with a local `--remote-debugging-port=9222` fallback.

</details>

<details>
<summary><b>Usage limits and token counts</b></summary>

<br>

Under **Models & Voice**, choose a Live backend, set a session time limit or enable standby. Standby resumes on speech and can delay the first reply. **Capture & Limits** caps typed turns and Live tool calls per delegation. An optional typed token limit checks reported usage before the next turn. One turn can exceed it. The CLI also supports `--token-budget`.

The activity panel shows task tokens. Hover over a step to see cached input. During Live, hover over the elapsed time to see the backend breakdown. Voice duration, separate screen reads and other provider charges are outside this counter. See [OpenAI pricing](https://developers.openai.com/api/docs/pricing).

</details>

## Supported models

| Provider | How it connects | Models |
|---|---|---|
| OpenAI API | Persistent Responses WebSocket (Fast tier) | `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra` |
| OpenAI GPT-Live | WebRTC voice and live video | `gpt-live-1.2` |
| Codex subscription | Warm persistent `codex app-server` JSON-RPC (with `codex exec` fallback) | Your Codex plan (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.1-sol`) |
| Claude Code subscription | Warm `claude -p --input-format stream-json` | `sonnet`, `haiku`, `opus` |
| Gemini subscription | `gemini` / `agy` CLI | Your Google plan |
| Gemini API | REST | `gemini-2.5-flash`, `gemini-2.5-pro` |
| DeepSeek API | REST | `deepseek-flash` (vision), `deepseek-chat`, `deepseek-reasoner` |

<details>
<summary><b>All features</b></summary>

<br>

| Feature | What it does |
|---|---|
| **Live voice and video** | Full-duplex `gpt-live-1.2` over WebRTC (with live desktop video & barge-in) **or** free **Local Voice** (`faster-whisper` offline speech-to-text + your Codex/Claude/Gemini subscription, $0 API credits). Replies are written on screen, not spoken (switch on **Speak replies aloud** if you want them read out). |
| **Direct control** | Clicks, typing, shortcuts, scrolling, dragging, app launching, tab-first browser opening, graceful window closing (`close_window`), window tiling and clipboard, all through native X11 XTest/EWMH or Win32 `SendInput`. |
| **On-screen drawing** | Writes text, circles, arrows, boxes and underlines on a transparent overlay above every window, the same idea as Skydive's annotations. |
| **Mid-task steering** | Say "wait, use 18 instead" while it works. It changes plan without restarting the task. |
| **Screen reading** | `read_screen` returns a sharp region directly to the Live backend when it fits. Large regions use a separate reader. Neither path changes the selection or clipboard. |
| **Dual-model routing** | A fast model handles simple apps and keyboard-driven steps. A precise vision model handles dense web pages and recovers from missed clicks. |
| **Self-verification** | Before it reports "done" it checks the result on screen, on disk or in the clipboard, and retries if the check fails. |
| **Adaptive settling** | It waits only until the screen stops changing. Playing videos and spinners are detected and ignored so they don't stall each step. |
| **Ambient Skydive UI** | No chatbot window. Launches as a sleek always-on-top floating command capsule (640×60 px) with an ephemeral status/result chip, top-center animated Live orb, visible Quit (`×` / `Ctrl+Q`) and tuck (`−`) controls, global hotkeys (`Ctrl+Shift+Space`, `Alt+Shift+L`), system tray, and on-demand Preferences sheet. |
| **Native text & icon grounding** | Warm in-process `libtesseract.so.5` + lazy ONNX `RapidOCR` fallback + OpenCV checkbox/input/icon refinement (`click_text`, `fill_text`, `find_icon`) and semantic action memory in history (`click(x,y ["Overdue"])`). |
| **Chrome DOM Bridge** | Optional MV3 Chrome extension (`chrome_extension/`) + automatic local CDP fallback for ~3 ms zero-image semantic browser control (`dom_click`, `dom_fill`, `dom_select`, `dom_read`) across buttons, selects, radios, and forms. |
| **Local macro replay cache** | Automatically caches safe, coordinate-free verified workflows in `~/.livedesk/macros.json` and replays repeats locally in milliseconds at **0 model tokens**. |
| **Audio & multi-monitor polish** | Microphone input picker with automatic low-gain warning, `↑`/`↓` dock command history, auto-tuck dock during Live voice, and multi-monitor display selection. |

</details>

## Architecture

```
            voice (WebRTC, gpt-live-1.2) ─┐        ┌─ live screen video (3 fps)
                                          ▼        │
 mic ─► audio I/O ─►  GPTLiveSession  ◄───┴────────┘
                          │  tool calls (click, fill, read_screen, draw_screen, ...)
                          ▼
 text ─► studio UI ─► SkydiveEngine ─► provider (OpenAI WS / Claude / Gemini / DeepSeek / CLI)
                          │   ▲
          XTest / Win32   │   │  XShm capture @ 22 fps, change detection, video masking
                          ▼   │
                       desktop ─► overlay (AI cursor, HUD, on-screen drawings)
```

| File | Role |
|---|---|
| `livedesk/skydive.py` | Task engine: model routing, batched tool calls, settling, verification and steering |
| `livedesk/voice.py`, `livedesk/local_voice.py`, `livedesk/audio.py` | GPT-Live WebRTC session, $0-API local Whisper voice session, mic picker and speaker I/O, barge-in, session log |
| `livedesk/screen.py` | XShm capture, change detection, masking of animated regions, crops |
| `livedesk/executor.py`, `livedesk/desktop.py` | X11 input, window management, clipboard, safety kill switch |
| `livedesk/platform_win.py` | Windows capture, input and window backend |
| `livedesk/backends.py` | Claude Code, Codex, Gemini CLI, Gemini API and DeepSeek adapters |
| `livedesk/grounding.py`, `livedesk/a11y.py` | Warm in-process `libtesseract.so.5`, lazy ONNX `RapidOCR`, OpenCV checkbox/icon grounder, active-window AT-SPI2 helper |
| `livedesk/dom_bridge.py`, `chrome_extension/` | Loopback Chrome DOM Bridge (MV3 extension + local CDP fallback) for ~3 ms zero-image browser actions |
| `livedesk/macros.py` | Safe deterministic local macro replay cache (`~/.livedesk/macros.json`, 0 tokens on repeat) |
| `livedesk/overlay.py`, `livedesk/cursor_art.py`, `livedesk/live_orb.py` | Overlay process, AI cursor, Live orb |
| `livedesk/app.py`, `livedesk/themes.py` | Ambient floating Skydive dock, HUD toast, tray, global hotkeys, Preferences sheet |

Diagnostics in `~/.livedesk/live.log` include connection timing, transcript lengths, tool names, reported usage and step latency. Older log files may contain verbatim transcripts or action arguments.

## Benchmarks

<details>
<summary><b>Full test results</b></summary>

<br>

#### Complex real-desktop suite: `python -m livedesk.complex_tests`

| # | Task | Result | Time | Steps |
|---|---|---|---:|---:|
| 1 | Multi-app financial calculation, copy, save to file | PASS | 9.65 s | 9 |
| 2 | Dense 8-field order form (2 selects, radio, checkbox, submit) | PASS | 13.63 s | 13 |
| 3 | Filterable SaaS invoice table (tab and search) | PASS | 6.90 s | 8 |
| 4 | 3-step workspace setup wizard | PASS | 8.47 s | 8 |
| 5 | Tile two windows, then annotate the `=` key on screen | PASS | 3.77 s | 5 |
| 6 | Live Wikipedia search and read in Chrome | PASS | 5.93 s | 4 |
| 7 | E-commerce cart: 2 items, coupon, place order | PASS | 8.16 s | 7 |
| 8 | Tiny 14 px checkboxes (exact 2 of 6) | PASS | 7.66 s | 7 |
| 9 | Edit a multi-line file and verify the save on disk | PASS | 4.24 s | 4 |
| 10 | Speech interruption mid-task (`15×10` changed to `15×18`) | PASS | 3.09 s | 3 |
| | **Total** | **10 / 10** | **75 s** | |

Subscription backends were also checked on the same suite. Claude Code (`haiku`) passed task 3 in 11.7 s, and Codex CLI passed task 9 in 14.1 s.

#### Everyday tasks

| Command | Time | Steps |
|---|---:|---:|
| "Open the calculator and compute 128×37" | 3.4 s | 3 |
| "Open example.com in Chrome and click the link" | 3.7 s | 3 |
| "Open Alan Turing's Wikipedia page and tell me his birth date" | 2.8 s | 2 |

</details>

Reproduce:

```bash
python -m livedesk.complex_tests --provider openai_api   # 10-task accuracy suite
python -m livedesk.real_tests                            # real apps: Calculator, Editor, Chrome
python -m livedesk.grid_bench --provider suite --seconds 20
python -m tests.research_bench --isolated-display --provider claude_code --model sonnet --runs 3
```

## Safety and privacy

- **You stay in control.** Esc twice, the stop button, saying *"stop"* or moving the mouse ends a task at once.
- **Few interruptions.** Ordinary clicks run without asking. LiveDesk asks first only before paying, placing an order, deleting an account, factory reset, uninstalling, app-closing keys, or destructive shell commands.
- **Your secrets stay yours.** Passwords, 2FA codes, payment details and real CAPTCHAs are left for you to enter. API keys are redacted from logs and the screen.
- **Local first.** Screenshots go only to the model provider you choose. Logs stay in `~/.livedesk/`.

## Roadmap

- [x] Linux (X11) and Windows support
- [x] Claude Code, Codex and Gemini CLI subscriptions
- [x] Warm model sessions and instant local commands
- [x] Offline voice with Whisper
- [ ] OSWorld 2.1 run for a direct comparison with Skydive
- [ ] Act on a request while you are still speaking
- [ ] Wayland (PipeWire capture, libei input)
- [ ] macOS

## Contributing

Issues and pull requests are welcome. Run the offline test suite before sending a change:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
```

## License

[MIT](LICENSE)

<sub>LiveDesk is an independent project and is not affiliated with or endorsed by OpenAI. "Skydive" is used only to describe the product being compared.</sub>
