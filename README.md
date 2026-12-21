<div align="center">

<img src="docs/assets/banner.svg" alt="Poltermouse: tell your computer what to do, watch it do it" width="100%">

<br><br>

<a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2ea44f?style=for-the-badge" alt="MIT License"></a>
<img src="https://img.shields.io/badge/Linux-X11-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux">
<img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows">
<img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12">
<a href="https://github.com/usmansharjeel619/poltermouse/stargazers"><img src="https://img.shields.io/github/stars/usmansharjeel619/poltermouse?style=for-the-badge&logo=github&color=yellow" alt="GitHub stars"></a>

<h3>
<a href="https://usmansharjeel619.github.io/poltermouse/">Website</a> ·
<a href="#-quick-start">Quick start</a> ·
<a href="#-see-it-work">Demo</a> ·
<a href="#-benchmarks">Benchmarks</a> ·
<a href="#-poltermouse-vs-openai-skydive">vs. Skydive</a> ·
<a href="#-usage">Usage</a> ·
<a href="#-architecture">Architecture</a> ·
<a href="#-faq">FAQ</a>
</h3>

</div>

<br>

**Poltermouse is an open-source AI operator for your desktop.** Tell it what you want, by voice or by typing, and it
does it on your real screen: it sees the display, moves the mouse, types, switches windows and draws over your apps.
It runs on **Linux and Windows** and works with **Claude, OpenAI, Gemini and DeepSeek**, including the Claude Code
and Codex subscriptions you already have.

```
  ● you         "open the doc, search the latest AI news in a new tab, and write a report in the doc"
  │
  ● Poltermouse opens Google Docs, opens a new tab, searches, reads the source,
  │             switches back and writes the report          about 1 s per step
  │
  ● done        report written in the document               9.2 s in total
```

<p align="center">
  <img src="docs/assets/demo/paint-help.png" alt="Poltermouse teaching JS Paint: it circles the Rectangle tool, draws an arrow across the canvas and circles the color palette, with numbered steps" width="100%">
  <br>
  <sub><i>"I'm new to this paint app. Show me how to draw a rectangle and change the color." Answered on screen in 4.0 s.</i></sub>
</p>

<br>

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

**⚡ Built for speed**<br>
A warm model session for every task, instant local commands, and accessibility names instead of screenshots
whenever possible. Most tasks finish in seconds.

</td>
<td width="50%" valign="top">

**🖥️ Your real desktop**<br>
Native mouse and keyboard input through X11 and Win32. No virtual machine, no sandboxed browser: it works in the
apps you already use.

</td>
</tr>
<tr>
<td valign="top">

**🧠 Any model, any plan**<br>
Claude, OpenAI, Gemini or DeepSeek through an API key, or the Claude Code, Codex and Gemini CLI subscriptions you
already pay for.

</td>
<td valign="top">

**🎙️ Voice or text**<br>
A floating command bar (`Ctrl+Shift+Space`), offline Whisper voice, or OpenAI realtime voice with live screen
video.

</td>
</tr>
<tr>
<td valign="top">

**🧭 Steer it while it works**<br>
Say *"wait, use 18 instead"* and it changes course without starting over. It remembers your last few requests, so
*"delete it"* knows what *it* is.

</td>
<td valign="top">

**✏️ Draws on screen**<br>
Circles, arrows, boxes and text on a transparent overlay, to point out where to click or explain a screen.

</td>
</tr>
<tr>
<td valign="top">

**🤫 Quiet and hands-off**<br>
Answers appear on screen; it never talks back unless you ask it to. Everyday clicks run without approval prompts.

</td>
<td valign="top">

**🔓 Open source**<br>
MIT licensed, self-hosted, every step logged with its timing. Read it, change it, ship it.

</td>
</tr>
</table>

## 🚀 Quick start

> [!NOTE]
> Needs Python 3.12 or lower. On Linux, an X11 session.

**Linux**

```bash
sudo apt install xdotool python3-venv python3-gi gir1.2-atspi-2.0
git clone https://github.com/usmansharjeel619/poltermouse.git && cd poltermouse
./run_linux.sh
```

**Windows**

```bat
git clone https://github.com/usmansharjeel619/poltermouse.git && cd poltermouse
run_windows.bat
```

Then open the command bar's gear → **Models & Keys** and pick a model:

| You have | Choose |
|---|---|
| Claude Code | **Claude Code Subscription** · `sonnet` (fastest, no API key) |
| Codex CLI | **Codex Subscription** · `gpt-6-luna` (no API key) |
| An API key | OpenAI, Gemini or DeepSeek |

Press `Ctrl+Shift+Space` and type your first request.

## 📊 Benchmarks

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/speed-dark.svg">
  <img alt="Time for Poltermouse to finish real tasks in real apps: insert-table how-to 1.4 s, fix a bullet 2.4 s, draw a house 3.5 s, rectangle how-to 4.0 s, delete-it follow-up 4.9 s, meeting note 5.0 s, calculator 6.5 s, spreadsheet with SUM 11.9 s" src="docs/assets/speed-light.svg" width="100%">
</picture>

| Suite | Result |
|---|---|
| Real apps: LibreOffice Writer and Calc, JS Paint, Calculator, Wikipedia | **8 / 9 passed**, 1 partial, 1.4–11.9 s |
| Real-desktop suite: forms, wizards, checkout, multi-app work | **10 / 10 passed** in 75 s |
| Real apps: Calculator, text editor, Chrome | **4 / 4 passed and verified** |
| Docs research report | **3 / 3 correct**, 9.2 s median |
| Exact commands ("next tab", "page down") | **3–4 ms** to the first input, no model call |
| Offline test suite | **112 / 112 passing** |

Method and raw data: [performance report](docs/performance.md) and [`results/`](results).

## 🆚 Poltermouse vs. OpenAI Skydive

| | **Poltermouse** | **OpenAI Skydive** |
|---|:---:|:---:|
| Open source | ✅ | ❌ |
| Linux | ✅ | ❌ |
| Windows | ✅ | ✅ |
| macOS | ❌ | ✅ |
| Voice and typed commands | ✅ | ✅ |
| Draws on your screen | ✅ | ✅ |
| Correct it mid-task | ✅ | ✅ |
| Claude, Gemini and DeepSeek models | ✅ | ❌ |
| Runs on a Claude Code subscription | ✅ | ❌ |
| No ChatGPT Pro or Business plan required | ✅ | ❌ |
| No weekly usage cap | ✅ | ❌ (5–25 h a week) |
| Self-hosted and auditable | ✅ | ❌ |

| Speed | **Poltermouse** | **OpenAI Skydive** |
|---|---|---|
| Time per task | **1.4–13.6 s** on real apps and the Poltermouse suites | About 2 min per OSWorld 2.1 task |
| Screen to first action | **0.7–0.9 s** (Claude Code `sonnet`) | 17× faster than ChatGPT computer use |
| Exact commands | **3–4 ms** | — |

<sub>Skydive figures from OpenAI's <a href="https://openai.com/index/meet-skydive/">announcement</a>.</sub>

## 🎬 See it work

Real requests typed into Poltermouse's command bar, in real apps. Each screenshot is the screen right after it finished.

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/demo/writer-help.png" alt="LibreOffice Writer with the Table menu circled and the note: Click Table, then Insert Table... (Ctrl+F12)"><br>
<b>"How do I insert a table in this app? Show me where to click."</b><br>
Circles the <b>Table</b> menu and writes the steps on screen. <b>1.4 s</b>
</td>
<td width="50%" valign="top">
<img src="docs/assets/demo/paint-draw.png" alt="JS Paint canvas with a house drawn: square body, triangle roof and a door"><br>
<b>"Draw a simple house in this paint app."</b><br>
Picks the rectangle and line tools and draws it. <b>3.5 s</b>
</td>
</tr>
<tr>
<td valign="top">
<img src="docs/assets/demo/calc-table.png" alt="LibreOffice Calc with Fruit and Price columns for Apple, Banana, Orange and Grape and a Total row using =SUM(B2:B5)"><br>
<b>"Make a table of 4 fruits with prices and a SUM total."</b><br>
Fills the data and writes <code>=SUM(B2:B5)</code>. <b>11.9 s</b>
</td>
<td valign="top">
<img src="docs/assets/demo/writer-note.png" alt="LibreOffice Writer with a bold Team sync title and three bullet points"><br>
<b>"Write a meeting note: a bold title and three bullet points."</b><br>
Types and formats it. <b>5.0 s</b>
</td>
</tr>
<tr>
<td valign="top">
<img src="docs/assets/demo/followup-1.png" alt="Writer with the second bullet changed to Marketing materials not ready yet"><br>
<b>"The second bullet point is wrong, marketing is not ready yet."</b><br>
Rewrites that bullet. <b>2.4 s</b>
</td>
<td valign="top">
<img src="docs/assets/demo/followup-2.png" alt="Writer with the second bullet removed"><br>
<b>"delete it"</b><br>
Remembers the last request and deletes that bullet. <b>4.9 s</b>
</td>
</tr>
</table>

All runs, with requests, checks and screenshots: [`results/realworld-20261221.json`](results/realworld-20261221.json).

## 🎮 Usage

| Action | How |
|---|---|
| Open the command bar | `Ctrl+Shift+Space` |
| Start or stop voice | `Alt+Shift+L` or the mic button |
| Correct a running task | Say or type it: *"no, the second tab"* |
| Pause / resume | Say *"pause"* / *"resume"* |
| Stop immediately | **Esc twice**, say *"stop"*, or move the mouse |
| Clear drawings | Say *"clear drawings"* or press the eraser |

<details>
<summary><b>Instant commands</b></summary>

<br>

Try **next tab**, **previous tab**, **scroll down**, **scroll up a little**, **zoom in**, **reset zoom**, **page down**, or **press Ctrl+Shift+Tab** in the dock or Local Voice. Poltermouse sends those inputs directly to the foreground application. A response such as “Sent ctrl+tab” confirms input dispatch. The application decides what that shortcut does.

**Click Settings** can also run locally when one visible control has that exact name. With **Read visible controls first** enabled under **Preferences → Limits & Speed**, Poltermouse reads named controls through Linux AT-SPI or Windows UI Automation. For more involved tasks, the planner can receive control names, positions and states instead of an image. Poltermouse falls back to screenshots for ambiguous targets, missing controls and visual checks. To skip accessibility lookup, switch off the setting or use `--no-accessibility`.

On X11 displays without SHAPE 1.1, Poltermouse disables the full-screen overlay so pointer input can reach the target application.

Pure Mouse & Keyboard is on by default. Accessibility is read-only. Input still goes through the normal mouse, keyboard, approval and stop controls. The Chrome DOM bridge and macro replay require Full mode.

Local Voice prepares commands while you speak. It waits for the end of the utterance before acting. It tries CUDA when a cached Whisper model and a working NVIDIA runtime are available, then falls back to CPU. Set `POLTERMOUSE_WHISPER_DEVICE=cpu` to force CPU transcription. GPT-Live audio continues to use its own turn detection and model.

</details>

<details>
<summary><b>Command line</b></summary>

<br>

```bash
python -m poltermouse.agent --provider openai_api "Open calculator and compute 482 * 19 + 137"
python -m poltermouse.agent --provider claude_code --model haiku "Describe what is on screen"
```

</details>

<details>
<summary><b>Chrome DOM bridge (optional)</b></summary>

<br>

<br>

The bridge and macro replay work in **Full mode** only. Pure Mouse & Keyboard mode, the default, turns them off.

1. Open `chrome://extensions` in Google Chrome.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select this repository's `chrome_extension/` folder (you can also copy its exact path from **Preferences → Limits & Speed**).
4. Optional: enable **Allow access to file URLs** on the extension card if you test local HTML files.

Poltermouse listens strictly on `127.0.0.1:18765` (rejecting non-extension origins with HTTP 403) and also supports Chrome launched with a local `--remote-debugging-port=9222` fallback.

</details>

<details>
<summary><b>Usage limits and token counts</b></summary>

<br>

<br>

Under **Models & Voice**, choose a Live backend, set a session time limit or enable standby. Standby resumes on speech and can delay the first reply. **Capture & Limits** caps typed turns and Live tool calls per delegation. An optional typed token limit checks reported usage before the next turn. One turn can exceed it. The CLI also supports `--token-budget`.

The activity panel shows task tokens. Hover over a step to see cached input. During Live, hover over the elapsed time to see the backend breakdown. Voice duration, separate screen reads and other provider charges are outside this counter. See [OpenAI pricing](https://developers.openai.com/api/docs/pricing).

</details>

## 🤖 Supported models

| Provider | How it connects | Models |
|---|---|---|
| OpenAI API | Persistent Responses WebSocket (Fast tier) | `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra` |
| OpenAI GPT-Live | WebRTC voice and live video | `gpt-live-1.2` |
| Codex subscription | Warm persistent `codex app-server` JSON-RPC (with `codex exec` fallback) | Your Codex plan (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.1-sol`) |
| Claude Code subscription | Warm `claude -p --input-format stream-json` | `sonnet`, `haiku`, `opus` |
| Gemini subscription | `gemini` / `agy` CLI | Your Google plan |
| Gemini API | REST | `gemini-2.5-flash`, `gemini-2.5-pro` |
| DeepSeek API | REST | `deepseek-flash` (vision), `deepseek-chat`, `deepseek-reasoner` |

## 🏗️ Architecture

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
| `poltermouse/skydive.py` | Task engine: model routing, batched tool calls, settling, verification and steering |
| `poltermouse/voice.py`, `poltermouse/local_voice.py`, `poltermouse/audio.py` | GPT-Live WebRTC session, $0-API local Whisper voice session, mic picker and speaker I/O, barge-in, session log |
| `poltermouse/screen.py` | XShm capture, change detection, masking of animated regions, crops |
| `poltermouse/executor.py`, `poltermouse/desktop.py` | X11 input, window management, clipboard, safety kill switch |
| `poltermouse/platform_win.py` | Windows capture, input and window backend |
| `poltermouse/backends.py` | Claude Code, Codex, Gemini CLI, Gemini API and DeepSeek adapters |
| `poltermouse/grounding.py`, `poltermouse/a11y.py` | Warm in-process `libtesseract.so.5`, lazy ONNX `RapidOCR`, OpenCV checkbox/icon grounder, active-window AT-SPI2 helper |
| `poltermouse/dom_bridge.py`, `chrome_extension/` | Loopback Chrome DOM Bridge (MV3 extension + local CDP fallback) for ~3 ms zero-image browser actions |
| `poltermouse/macros.py` | Safe deterministic local macro replay cache (`~/.poltermouse/macros.json`, 0 tokens on repeat) |
| `poltermouse/overlay.py`, `poltermouse/cursor_art.py`, `poltermouse/live_orb.py` | Overlay process, AI cursor, Live orb |
| `poltermouse/app.py`, `poltermouse/themes.py` | Ambient floating Skydive dock, HUD toast, tray, global hotkeys, Preferences sheet |

Diagnostics in `~/.poltermouse/live.log` include connection timing, transcript lengths, tool names, reported usage and step latency. Older log files may contain verbatim transcripts or action arguments.

<details>
<summary><b>All features</b></summary>

<br>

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
| **Local macro replay cache** | Automatically caches safe, coordinate-free verified workflows in `~/.poltermouse/macros.json` and replays repeats locally in milliseconds at **0 model tokens**. |
| **Audio & multi-monitor polish** | Microphone input picker with automatic low-gain warning, `↑`/`↓` dock command history, auto-tuck dock during Live voice, and multi-monitor display selection. |

</details>

<details>
<summary><b>Full test results</b></summary>

<br>

<br>

#### Complex real-desktop suite: `python -m poltermouse.complex_tests`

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

Reproduce:

```bash
python -m poltermouse.complex_tests --provider openai_api
python -m poltermouse.real_tests
python -m tests.research_bench --isolated-display --provider claude_code --model sonnet --runs 3
```

</details>

## ❓ FAQ

<details>
<summary><b>Does it cost anything?</b></summary>

<br>

Poltermouse is free. With a Claude Code, Codex or Gemini CLI subscription it uses your existing plan and no API key.
With an API key you pay your provider per use.

</details>

<details>
<summary><b>Which model is fastest?</b></summary>

<br>

Claude Code with `sonnet`: in our tests it reached the first action in 0.7–0.9 s and finished the Docs research
report in 9.2 s.

</details>

<details>
<summary><b>Will it click something I did not want?</b></summary>

<br>

You can stop it at any time with Esc twice, the stop button, saying *"stop"* or moving the mouse. It asks before
paying, placing an order, deleting an account, factory resets, uninstalling, closing apps with keyboard shortcuts,
or running destructive shell commands. Passwords, 2FA codes, payment details and CAPTCHAs are left to you.

</details>

<details>
<summary><b>Where do my screenshots and keys go?</b></summary>

<br>

Screenshots go only to the model provider you choose. Keys stay in `~/.poltermouse/config.json` (file mode `0600` on
Linux, DPAPI-encrypted on Windows) and are redacted from logs and the screen.

</details>

## 🗺️ Roadmap

- [x] Linux (X11) and Windows
- [x] Claude Code, Codex and Gemini CLI subscriptions
- [x] Warm model sessions and instant local commands
- [x] Offline voice with Whisper
- [x] Memory of recent requests
- [ ] OSWorld 2.1 results
- [ ] Act while you are still speaking
- [ ] Wayland
- [ ] macOS

## 🤝 Contributing

Issues and pull requests are welcome. Run the offline tests before sending a change:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
```

## ⭐ Star history

<a href="https://star-history.com/#usmansharjeel619/poltermouse&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=usmansharjeel619/poltermouse&type=Date&theme=dark">
    <img alt="Star history chart" src="https://api.star-history.com/svg?repos=usmansharjeel619/poltermouse&type=Date" width="100%">
  </picture>
</a>

## 📄 License

[MIT](LICENSE). Poltermouse is an independent project, not affiliated with or endorsed by OpenAI.
