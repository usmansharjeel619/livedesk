<div align="center">

# LiveDesk

**An open-source alternative to OpenAI Skydive: a real-time AI operator for your desktop.**

Talk or type. LiveDesk watches your screen, clicks and types for you, and draws on top of your display.
It runs on Linux (X11) and Windows and works with OpenAI, Claude, Gemini, DeepSeek, or your existing CLI subscriptions.

[Features](#features) · [Comparison with Skydive](#livedesk-vs-openai-skydive) · [Performance report](docs/performance.md) · [Benchmarks](#benchmarks) · [Quick start](#quick-start) · [Architecture](#architecture)

</div>

---

## Why LiveDesk

OpenAI launched **Skydive** in December 2026. It is a ChatGPT feature for macOS that streams live video of your desktop to a model, so the model can act while it watches instead of waiting for a screenshot after every step. OpenAI describes the Mac release and plan availability in its [Skydive announcement](https://openai.com/index/meet-skydive/).

LiveDesk applies the same ideas, with these differences:

- **It is open source.** You can read, change and self-host every part.
- **It runs on Linux and Windows,** using native X11 and Win32 input and capture.
- **It works with several providers.** Choose a model per task, or use a subscription you already pay for.
- **It shows where the time goes.** Every step's latency is logged, and the benchmark suites are in this repo.

## Features

| | |
|---|---|
| **Live voice and video** | Full-duplex `gpt-live-1.2` over WebRTC (with live desktop video & barge-in) **or** 100% free **Local Voice mode** (`faster-whisper` offline STT + your Codex/Claude/Gemini subscription + local TTS, $0 API credits). |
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

Skydive figures come from [OpenAI’s launch post](https://openai.com/index/meet-skydive/) (December 14, 2026). OpenAI has not published a per-action latency in milliseconds, and we have not measured Skydive ourselves. LiveDesk figures were measured on Ubuntu with GNOME on X11 at 2560×1600, using the OpenAI API on the Fast tier. The raw results are in [`results/`](results).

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

### Speed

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

## Benchmarks

### December 20 performance update

The [test report](docs/performance.md) compares the original release with this update on an isolated Linux display. The [raw results](results/performance-20261220.json) include intermediate runs and failures.

| Check | Original | Updated |
|---|---:|---:|
| Exact window switch, median time to verified focus | 385.5 ms | **7.4 ms** |
| Three typed tasks, total time including failed attempts | 28.61 s | **11.59 s** |
| Typed checks passed | 1/3 | **3/3** |
| Reported tokens across those tasks | 44,818 | **25,883** |
| Live card reading, median time to written reply | 4.00 s | **3.25 s** |

Exact window switches run locally when the title or app class uniquely matches a window. The **52×** speedup applies to that operation. The other tests still rely on model calls. Small samples and changing API latency limit how far these numbers generalize.

### Usage controls

Under **Models & Voice**, choose a Live backend, set a session time limit or enable standby. Standby resumes on speech and can delay the first reply. **Capture & Limits** caps typed turns and Live tool calls per delegation. An optional typed token limit checks reported usage before the next turn. One turn can exceed it. The CLI also supports `--token-budget`.

The activity panel shows task tokens. Hover over a step to see cached input. During Live, hover over the elapsed time to see the backend breakdown. Voice duration, separate screen reads and other provider charges are outside this counter. See [OpenAI pricing](https://developers.openai.com/api/docs/pricing).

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

## Quick start

### Linux (Ubuntu, X11 session)

```bash
sudo apt install xdotool python3-venv
git clone https://github.com/usmansharjeel619/livedesk.git
cd livedesk
./run_linux.sh
```

### Windows 10/11

```bat
run_windows.bat
```

Add your key in **Models & Voice**. It is stored in `~/.livedesk/config.json` with file mode `0600`. You can also set `OPENAI_API_KEY`, `GEMINI_API_KEY` or `DEEPSEEK_API_KEY`. CLI subscriptions (`codex`, `claude`, `gemini`) are detected automatically.

### Optional: Chrome DOM Bridge (3 ms zero-image browser control)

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
- **Risky actions,** such as closing apps or destructive shell text, ask for confirmation first.
- **Your own passwords, 2FA codes and payment details** are left for you to enter. So are real anti-bot CAPTCHAs on sign-in, sign-up and checkout pages. Puzzle games that use CAPTCHA-style challenges as gameplay, such as neal.fun's Password Game, are played normally.

## Roadmap

- Run OSWorld 2.1 for a direct accuracy and time comparison with Skydive
- Wayland support through PipeWire screen capture and libei input
- A macOS backend
- Start acting on a request while the user is still speaking

## License

MIT. See [LICENSE](LICENSE).

*LiveDesk is an independent project. It is not affiliated with or endorsed by OpenAI. "Skydive" is used only to describe the product being compared.*
