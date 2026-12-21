<div align="center">

# LiveDesk

### Tell your computer what to do. Watch it do it.

**An open-source, real-time AI operator for Linux and Windows.**<br>
It watches your screen, moves the real mouse, types on the real keyboard, and draws on top of your display,
driven by your voice or one typed line.

[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)
![Platforms](https://img.shields.io/badge/platforms-Linux%20X11%20%7C%20Windows%2010%2F11-257de0)
![Python](https://img.shields.io/badge/python-%E2%89%A43.12-257de0)
![Models](https://img.shields.io/badge/models-OpenAI%20%7C%20Claude%20%7C%20Gemini%20%7C%20DeepSeek-6a4ce2)
![Cost](https://img.shields.io/badge/runs%20on-your%20existing%20Claude%20%2F%20Codex%20plan-f2a600)

[What it can do](#what-it-can-do) · [Speed](#speed) · [Quick start](#quick-start) · [vs. OpenAI Skydive](#livedesk-vs-openai-skydive) · [Performance report](docs/performance.md) · [Architecture](#architecture)

</div>

---

> **"Open my Google doc, search the latest AI news in a new tab, and write a report in the doc."**
>
> LiveDesk opens the document, opens a new tab, searches, reads the source, comes back and writes the report:
> **9.2 seconds** with a Claude Code subscription, measured end to end on a test display.
> Earlier the same request took 81.9 s. [How that was measured ↓](#speed)

## Why LiveDesk

OpenAI launched **Skydive** in December 2026: a ChatGPT feature for macOS that streams live video of your desktop
to a model, so it acts while it watches instead of waiting for a screenshot after every step
([announcement](https://openai.com/index/meet-skydive/)). LiveDesk brings the same idea to everyone else:

- 🔓 **Open source, MIT.** Read, change and self-host every part.
- 🐧 **Linux and Windows,** with native X11 and Win32 input and capture. No VM, no browser sandbox: your real apps.
- 🧠 **Any model.** OpenAI, Claude, Gemini, DeepSeek, or the **Claude Code / Codex / Gemini CLI subscription you already pay for**, at $0 extra API cost.
- ⚡ **Fast by design.** Warm model sessions, instant local commands, accessibility names instead of screenshots when possible. Every step's latency is logged.
- 🙊 **Quiet and hands-off.** It does the work without asking at every click, and answers on screen instead of talking back.

## What it can do

Say it or type it in the floating command bar. A few requests LiveDesk has completed, with the time it took:

| You ask | What LiveDesk does | Time |
|---|---|---:|
| *"Open the Google doc, search AI news in a new tab, write the report in the document"* | Opens Docs and a search tab, reads the source, returns to Docs, writes the report | **9.2 s** ¹ |
| *"Fill in this order form"* (8 fields, 2 dropdowns, a radio button, a checkbox, submit) | Fills and submits a dense form | **13.6 s** ² |
| *"Add two items to the cart, apply the coupon, place the order"* | Runs a full e-commerce checkout flow | **8.2 s** ² |
| *"Finish the 3-step workspace setup wizard"* | Clicks through a multi-page wizard | **8.5 s** ² |
| *"Compute this total, copy it, save it to a file"* | Works across several apps and checks the file on disk | **9.7 s** ² |
| *"Tile these two windows and circle the = key"* | Arranges windows, then draws on screen | **3.8 s** ² |
| *"Open Alan Turing's Wikipedia page and tell me his birth date"* | Searches, reads, answers on screen | **2.8 s** ² |
| *"Next tab"*, *"page down"*, *"zoom in"* | Runs locally with no model call | **< 0.01 s** ³ |

¹ Claude Code `sonnet`, median of 3 runs on stand-in pages ([method](docs/performance.md#model-rounds-and-a-research-request)).
² OpenAI API, `complex_tests` and everyday suite from the original release ([results](#earlier-results-from-the-original-release)).
³ Median 2.8–4.4 ms to the first input event ([method](docs/performance.md#local-command-latency)).

More things to try: *"reply to this email saying I'll be there at 3"*, *"put these numbers into a table in the doc"*,
*"circle where I should click to export"*, *"switch to the Slack window"*. While it works you can say
*"wait, use 18 instead"* to steer it, or *"stop"*.

## Speed

<p align="center"><img src="docs/assets/speed.svg" alt="Research request: 81.9 s before, 13.2 s with Codex and 9.2 s with Claude Code now. Model round: 5.5 s before, 1.8 s and 1.1 s now." width="760"></p>

| | Before (Codex) | Now, Codex `gpt-6-luna` | Now, Claude Code `sonnet` |
|---|---:|---:|---:|
| Research request, start to finish | 81.9 s | **13.2 s** (6× faster) | **9.2 s** (9× faster) |
| One model round (see screen, decide, act) | 5.5 s | **1.8 s** | **1.1 s** |
| First action of a round | 1.5–3.2 s | **1.1–1.9 s** | **0.7–0.9 s** |
| Two-action request typed in the app's command bar | — | 5.0 s | **3.8 s** |

**What made it faster**

1. **One warm model session per task.** Codex starts a new thread in 1.5–3.2 s; a thread that has already answered replies in 1.1–1.9 s. LiveDesk keeps one Codex thread or Claude process per task and prepares the next one while you are idle, as soon as you open the command bar or start typing or speaking.
2. **No round trip for exact commands.** "Next tab", "page down", "zoom in" and similar requests go straight to the keyboard.
3. **Text before pixels.** Control names come from Linux AT-SPI or Windows UI Automation, so many steps need no screenshot.
4. **Stalls are cut short.** A round with no output after 3–4 s is retried once, only if none of its actions has run yet.
5. **It looks at the right window.** A typed request now acts on the application behind the command bar, not on the bar itself.

**Fine print.** "Before" is one real session on the real Google pages. "Now" is `tests/research_bench.py`: the real
engine, providers and Chrome (Full mode) on an isolated display with local stand-in pages, which load instantly and need no
sign-in, so the real pages take longer. Three runs per provider, one machine, one day. Raw runs:
[Codex](results/research-codex-20261221.json), [Claude](results/research-claude-20261221.json).
Full method in the [performance report](docs/performance.md).

## Quick start

Python 3.12 or lower is required (`rapidocr-onnxruntime` has no 3.13 build yet).

### Linux (Ubuntu, X11 session)

```bash
sudo apt install xdotool python3-venv python3-gi gir1.2-atspi-2.0
git clone https://github.com/usmansharjeel619/livedesk.git
cd livedesk
./run_linux.sh
```

### Windows 10/11

```bat
run_windows.bat
```

You can use local commands with the default provider before adding a key. For model-driven tasks, add your key in **Models & Keys**. It is stored in `~/.livedesk/config.json` (file mode `0600` on Linux, DPAPI-encrypted on Windows). You can also set `OPENAI_API_KEY`, `GEMINI_API_KEY` or `DEEPSEEK_API_KEY`. CLI subscriptions (`codex`, `claude`, `gemini`) are detected automatically.

> **Fastest setup:** if you have Claude Code installed, open the command bar's gear → **Models & Keys** and choose **Claude Code Subscription** with `sonnet`. No API key needed, and it was the fastest provider in our tests.

### Optional: Chrome DOM Bridge (3 ms zero-image browser control)

The bridge and macro replay work in **Full mode** only. Pure Mouse & Keyboard mode, the default, turns them off.

1. Open `chrome://extensions` in Google Chrome.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select this repository's `chrome_extension/` folder (you can also copy its exact path from **Preferences → Limits & Speed**).
4. Optional: enable **Allow access to file URLs** on the extension card if you test local HTML files.

LiveDesk listens strictly on `127.0.0.1:18765` (rejecting non-extension origins with HTTP 403) and also supports Chrome launched with a local `--remote-debugging-port=9222` fallback.

### Command line

```bash
python -m livedesk.agent --provider openai_api "Open calculator and compute 482 * 19 + 137"
python -m livedesk.agent --provider claude_code --model haiku "Describe what is on screen"
```

## How to use it

- **Type a command** in the studio or the floating mini-bar, for example *"Fill this form with my test data and submit."*
- **Press Live** and talk. The orb at the top of the screen shows whether it is listening, thinking, acting or speaking.
- **Interrupt at any time** by speaking ("no, the second tab"), typing a correction, or pressing **Esc twice** to stop.
- **Ask it to explain.** For example, *"circle where I should click to export,"* or *"write the shortcut on screen."*

## Everything it does

| | |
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

### Fast commands

Try **next tab**, **previous tab**, **scroll down**, **scroll up a little**, **zoom in**, **reset zoom**, **page down**, or **press Ctrl+Shift+Tab** in the dock or Local Voice. LiveDesk sends those inputs directly to the foreground application. A response such as “Sent ctrl+tab” confirms input dispatch. The application decides what that shortcut does.

**Click Settings** can also run locally when one visible control has that exact name. With **Read visible controls first** enabled under **Preferences → Limits & Speed**, LiveDesk reads named controls through Linux AT-SPI or Windows UI Automation. For more involved tasks, the planner can receive control names, positions and states instead of an image. LiveDesk falls back to screenshots for ambiguous targets, missing controls and visual checks. To skip accessibility lookup, switch off the setting or use `--no-accessibility`.

On X11 displays without SHAPE 1.1, LiveDesk disables the full-screen overlay so pointer input can reach the target application.

Pure Mouse & Keyboard is on by default. Accessibility is read-only. Input still goes through the normal mouse, keyboard, approval and stop controls. The Chrome DOM bridge and macro replay require Full mode.

Local Voice prepares commands while you speak. It waits for the end of the utterance before acting. It tries CUDA when a cached Whisper model and a working NVIDIA runtime are available, then falls back to CPU. Set `LIVEDESK_WHISPER_DEVICE=cpu` to force CPU transcription. GPT-Live audio continues to use its own turn detection and model.

### Supported models and providers

| Provider | How it connects | Models |
|---|---|---|
| OpenAI API | Persistent Responses WebSocket (Fast tier) | `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra` |
| OpenAI GPT-Live | WebRTC voice and live video | `gpt-live-1.2` |
| Codex subscription | Warm persistent `codex app-server` JSON-RPC (with `codex exec` fallback) | Your Codex plan (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.1-sol`) |
| Claude Code subscription | Warm `claude -p --input-format stream-json` | `sonnet`, `haiku`, `opus` |
| Gemini subscription | `gemini` / `agy` CLI | Your Google plan |
| Gemini API | REST | `gemini-2.5-flash`, `gemini-2.5-pro` |
| DeepSeek API | REST | `deepseek-flash` (vision), `deepseek-chat`, `deepseek-reasoner` |

## LiveDesk vs. OpenAI Skydive

Skydive figures come from [OpenAI’s launch post](https://openai.com/index/meet-skydive/) (December 14, 2026). OpenAI has not published a per-action latency, and we have not measured Skydive ourselves. LiveDesk figures in the tables below were measured on Ubuntu with GNOME on X11 at 2560×1600 using the OpenAI API on the Fast tier, unless noted. Raw results are in [`results/`](results).

### Product and architecture

| | **OpenAI Skydive** | **LiveDesk** |
|---|---|---|
| Source | Closed | **Open source (MIT)** |
| Operating systems | macOS | **Linux (X11), Windows 10/11** |
| How the model sees the screen | Continuous live video | Live video in voice mode (WebRTC, `gpt-live-1.2`). In text mode, change-aware frames are sent at each step. |
| Voice | Audio tokens streamed into the model | Full-duplex `gpt-live-1.2` over WebRTC, with barge-in |
| Text input | Yes | Yes (ambient floating command dock, no chatbot window; `Ctrl+Shift+Space`) |
| Drawing on screen | Yes | Yes (text, circle, box, arrow, underline) |
| Stop instantly | Stop button, Esc twice, or shortcut | Stop button, Esc twice, taking over the mouse, or saying "stop" |
| Mid-task correction | Yes | Yes (`steer_desktop_task`) |
| Model choice | OpenAI (GPT-6.1 Terra) | OpenAI, Claude, Gemini, DeepSeek, or a CLI subscription |
| Pricing | ChatGPT Pro and Business Premium at launch | Pay per API use, or use a subscription you already have |
| Self-hostable and auditable | No | Yes |

### Speed: reported vs. measured

| Metric | **OpenAI Skydive** (reported) | **LiveDesk** (measured) |
|---|---|---|
| Reaction speedup over a screenshot loop | 17× faster (Default tier), 26× faster (Fastest tier), compared with ChatGPT computer use | Local capture and input floor: 70 ms average reaction. With the model in the loop: 915 ms average on `gpt-6-luna` and 1,395 ms on `gpt-6.1-terra`. |
| Average full task | About 2 min per OSWorld 2.1 task (down from 11 min) | 2.8–3.7 s for short tasks; 3.1–13.6 s across the 10-task complex suite |
| Model time per step | Not published | About 0.3–0.5 s (`gpt-6-luna`) and about 0.7–1.0 s (`gpt-6.1-terra`) |
| Time to start a voice session | Not published | About 2 s to connect (WebRTC with live video) |
| From the end of speech to the first action | Starts acting while you are still speaking | About 1.3 s |

### Accuracy

| Test | **OpenAI Skydive** | **LiveDesk** |
|---|---|---|
| OSWorld 2.1 | Accuracy similar to GPT-6.1 Terra in ChatGPT computer use (no number published) | Not evaluated yet. Contributions welcome. |
| 10-task real-desktop suite (`complex_tests`) | — | **10 / 10 passed** |
| 4-task real-app suite (`real_tests`) | — | **4 / 4 passed and verified** |
| 16×16 blue-square grid, 20 s | — | 66 clicks/min at 57.9% hit rate (`gpt-6-luna`); 45 clicks/min at 62.5% (`gpt-6.1-terra`) |

These figures use different tasks and hardware. They cannot establish a head-to-head speed or accuracy ranking.

## More benchmarks

### Window switching and typed tasks (December 20)

The [test report](docs/performance.md) compares the original release with this update on an isolated Linux display. The [raw results](results/performance-20261220.json) include intermediate runs and failures.

| Check | Original | Updated |
|---|---:|---:|
| Exact window switch, median time to verified focus | 385.5 ms | **7.4 ms** |
| Three typed tasks, total time including failed attempts | 28.61 s | **11.59 s** |
| Typed checks passed | 1/3 | **3/3** |
| Reported tokens across those tasks | 44,818 | **25,883** |
| Live card reading, median time to written reply | 4.00 s | **3.25 s** |

Exact window switches run locally when the title or app class uniquely matches a window. The **52×** speedup applies to that operation. The other tests still rely on model calls. Small samples and changing API latency limit how far these numbers generalize.

### Earlier results from the original release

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

### Reproduce

```bash
python -m livedesk.complex_tests --provider openai_api   # 10-task accuracy suite
python -m livedesk.real_tests                            # real apps: Calculator, Editor, Chrome
python -m livedesk.grid_bench --provider suite --seconds 20
```

### Usage controls

Under **Models & Voice**, choose a Live backend, set a session time limit or enable standby. Standby resumes on speech and can delay the first reply. **Capture & Limits** caps typed turns and Live tool calls per delegation. An optional typed token limit checks reported usage before the next turn. One turn can exceed it. The CLI also supports `--token-budget`.

The activity panel shows task tokens. Hover over a step to see cached input. During Live, hover over the elapsed time to see the backend breakdown. Voice duration, separate screen reads and other provider charges are outside this counter. See [OpenAI pricing](https://developers.openai.com/api/docs/pricing).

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

## Safety

- **To stop instantly,** press Esc twice, press the stop button, say "stop", or move the mouse yourself.
- **It works on its own.** Editing clicks (delete, send, format, insert, publish) run without asking. Only clicks that spend money or destroy an account or device (pay now, buy now, checkout, place order, delete account, empty trash, factory reset, uninstall), app-closing keys and destructive shell commands ask first.
- **It never talks over you.** Answers appear on screen; spoken replies are off unless you turn them on.
- **Your own passwords, 2FA codes and payment details** are left for you to enter. So are real anti-bot CAPTCHAs on sign-in, sign-up and checkout pages. Puzzle games that use CAPTCHA-style challenges as gameplay, such as neal.fun's Password Game, are played normally.

## Roadmap

- Run OSWorld 2.1 for a direct accuracy and time comparison with Skydive
- Wayland support through PipeWire screen capture and libei input
- A macOS backend
- Start acting on a request while the user is still speaking
- Run the speed benchmarks on Windows and on the real Google pages

## License

MIT. See [LICENSE](LICENSE).

*LiveDesk is an independent project. It is not affiliated with or endorsed by OpenAI. "Skydive" is used only to describe the product being compared.*
