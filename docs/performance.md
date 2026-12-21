# Poltermouse performance report

December 20, 2026 · Linux X11 · [Measurements](../results/performance-20261220.json)

The baseline is commit `3f92b9c`. These are small before-and-after checks on one machine. They measure Poltermouse versions. OpenAI’s [Skydive tests](https://openai.com/index/meet-skydive/) use other tasks and infrastructure.

## What changed

- **Window control.** Exact, unique window names can go directly to the window manager. Poltermouse verifies the active window ID. Ambiguous commands use the planner. Recognized app launches can also skip the first model call.
- **Fresh observations.** A change in a small checkbox can cover only one sampled pixel. The detector counts this as feedback while keeping motion separate from page-load timing. It waits for a frame after typing finishes and refreshes the image even in animated areas. Zoom coordinates refer to the current crop.
- **Live reading.** The [Live delegation guide](https://developers.openai.com/api/docs/guides/live-delegation) explains how the backend receives sampled video frames. A tight crop can now travel in the tool result to the same backend. Images larger than 45,000 JPEG bytes after a second encoding attempt use the separate reader. Its answer is reusable only when the region, captured pixels and question match within that task. A requested watch checks locally for up to eight seconds.
- **Limits and recovery.** Batched Live actions run in order and send their results together. Duplicate call IDs, stopped actions and stale connections cannot repeat desktop input. Typed verification that fails after two retries leaves the task incomplete. Optional limits for tokens, session duration and standby start disabled.
- **Cost.** Stable instructions and tool definitions follow [prompt caching guidance](https://developers.openai.com/api/docs/guides/prompt-caching). The [latency guide](https://developers.openai.com/api/docs/guides/latency-optimization) recommends reducing sequential requests and using local code when possible. Reported tokens include cached input. A reduction in token count does not translate directly into a billing percentage.

## Results and limits

### Switching windows

Six alternating switches between two named Qt windows on a disposable 2560×1600 Xvfb display with xfwm4. The observer polled the active window ID approximately every millisecond. Time starts at task submission and ends at first verified focus. It excludes startup and the model's final confirmation.

| Metric | Baseline | Local routing |
|---|---:|---:|
| Correct final focus | 5/6 | 6/6 |
| Median time among successful switches | 385.5 ms | 7.4 ms |
| Reported model tokens across six attempts | 27,688 | 0 |

The baseline missed one switch and sometimes kept issuing focus commands until its three-turn limit. The updated path checked focus without generating a response. This is the only end-to-end operation in this report with a measured speedup above 20×.

### Typed desktop tasks

One baseline and one final run. Both used smart routing, Fast tier, the same 512 px width settings, JPEG quality 55, high accuracy enabled, overlay disabled, safety enabled, and a ten-turn cap per task. Each suite used a fresh browser profile. The test confirms the requested result from the task report. The invoice check scores the amount. It does not inspect the browser DOM.

| Task | Baseline | Final |
|---|---:|---:|
| Calculator, 128 × 37 | 6.94 s, pass | 2.77 s, pass |
| Filter an invoice table | 11.81 s, step limit | 3.97 s, pass |
| Set two 14 px checkboxes and confirm | 9.86 s, step limit | 4.85 s, pass |
| Total elapsed | 28.61 s | 11.59 s |
| Input and output tokens | 44,818 | 25,883 |

The original browser attempts ran out of steps. Comparing totals measures time spent on the suite, including failures. Four intermediate development runs took 15.31–21.59 seconds and used 32,146–47,183 tokens. One used more tokens than the baseline. A fresh run can produce a different sequence of clicks or model choices.

### GPT-Live 1.2

Five generated cards, a fixed center region and typed requests over an actual WebRTC connection. The microphone and speaker were disabled. The timer runs from sending the request to receiving the backend text. It excludes connection time and voice playback. The exact-match check counts punctuation differences as errors.

| Reader | Exact text | Median reply | Separate reader requests |
|---|---:|---:|---:|
| Original, Terra | 3/5 | 4.00 s | 5 |
| Updated, Terra | 5/5 | 3.25 s | 0 |
| Updated, optional Luna | 5/5 | 2.30 s | 0 |

An intermediate version scored 3/5 before the transcription change. This small fixture does not establish general OCR accuracy or the best model for complex work. All three runs used ten delegated backend responses. The raw Live backend totals exclude the original reader's extra calls. A separate integration check used real X11 input and capture. The operator clicked Reveal and read the newly displayed text correctly.

The default backend remains Terra. Luna costs less per token at current [standard rates](https://developers.openai.com/api/docs/pricing). The GPT-Live [session rate](https://developers.openai.com/api/docs/models/gpt-live-1.2) is billed separately. [Standby](https://developers.openai.com/api/docs/guides/live-conversations) can lower idle costs. It does not stop the video track or disconnect the session.

## Update 2 — Ambient Skydive UI, Luna-first routing & local grounding

December 20, 2026 · Linux X11 (isolated `Xvnc` + `xfwm4`, 2560×1600)

### What changed

- **Ambient Skydive UI (no chatbot window).** Replaced the 1060×720 chat Studio window with a sleek 608×60 px always-on-top floating command capsule, ephemeral single-result HUD chip, sculptural top-center Live Orb, system tray, global hotkeys (`Ctrl+Shift+Space`, `Alt+Shift+L`), and an on-demand tabbed Preferences dialog.
- **Native in-process visual grounding (`poltermouse/grounding.py`).** Warm `ctypes` binding to `libtesseract.so.5` kept in memory (~18–55 ms on crops, ~1 ms cached hits) with OpenCV native-resolution checkbox/radio/input box refinement and lazy dark-CTA button scanning. Exposed as `click_text` and `fill_text` in both typed mode and `gpt-live-1.2` Live Video mode, plus ~12 ms nearby-label miss diagnostics.
- **Luna-first smart routing + monotonic escalation + cache warmup.** Pre-warms OpenAI's WebSocket prompt cache with `SKYDIVE_SYSTEM` + `SKYDIVE_TOOLS` (`generate: false`) so Step 1 immediately hits the 1,485-token prompt cache. Standard browser steps run on `gpt-6-luna` Fast (`$0.10/M`) with sharp `detail: "original"` window crops; if recovery is ever needed, escalation to `gpt-6.1-terra` stays monotonic for the rest of that task so models never thrash state or cache.
- **Deterministic local fast paths.** Added verified zero-token local `open_url` (eliminating step-0 model round trips on browser tasks) and `tile_window` (~15 ms local EWMH snap), alongside exact `focus_window` (9.2 ms median).
- **Compositor-accurate settling & adaptive Live Video.** Fixed the small-checkbox 480 ms settle stall while guaranteeing multi-action browser batches finish 60 Hz compositor paint before capturing the next frame. Added instant post-action frame push (`_ScreenVideoTrack.push_now()`), adaptive 1.5–4.5 FPS video pacing, and event-driven WebRTC ICE gathering.

### Measured results (isolated virtual desktop + live WebRTC)

| Benchmark | Original (`3f92b9c`) | Dec 20 v1 (`63785cf`) | Current (v2) |
|---|---:|---:|---:|
| Exact window switch (6/6, median verified) | 385.5 ms (5/6, 27.7k tok) | 7.4 ms (0 tok) | **9.2 ms (6/6, 0 tok · 42× faster)** |
| Invoice filter table (`HTML_INVOICE_TABLE`) | 11.81 s, FAIL (19,752 tok) | 3.97 s, PASS (9,653 tok) | **2.91 s, PASS (5,573 tok · 100% Luna · ~36× lower API cost)** |
| 14 px checkboxes (`HTML_DENSE_SETTINGS`) | 9.86 s, FAIL (20,882 tok) | 4.85 s, PASS (12,780 tok) | **3.99 s, PASS (9,087 tok)** |
| 8-field Enterprise order form (`HTML_ORDER_FORM`) | 13.63 s, 13 steps | — | **4.21 s, PASS (3 model steps · 8,993 tok · 100% Luna)** |
| 3-step setup wizard (`HTML_WIZARD`) | 8.47 s, 8 steps | — | **5.88 s, PASS** |
| E-commerce cart (`HTML_CART`) | 8.16 s, 7 steps | — | **11.72 s, PASS** (all 5/5 web tasks passed) |
| GPT-Live 1.2 WebRTC cards (`gpt-6-luna`) | 4,002 ms, 3/5 (Terra, 1,287 ms tool) | 2,296 ms, 5/5 (0.5 ms tool) | **2,127 ms median, 5/5 exact (0.5 ms tool · 2,574× faster tool)** |
| Offline regression suite | — | 22/22 passed | **26/26 passed (0.75 s)** |

## Update 3 — Chrome DOM Bridge, Warm Codex App-Server, ONNX/Icon Grounding & Local Macro Replay

December 20, 2026 · Linux X11 (isolated `Xvnc` + `xfwm4`, 2560×1600) · [Codex + Chrome DOM results](../results/codex-dom-20261220.json)

### What changed

- **Chrome DOM Bridge (`poltermouse/dom_bridge.py` + `chrome_extension/`).** Loopback WebSocket bridge (`127.0.0.1:18765`, strict `chrome-extension://` origin guard) for our MV3 Chrome extension, plus automatic loopback Chrome DevTools Protocol (CDP) fallback (`127.0.0.1:9222`) sharing the same `chrome_extension/content.js` engine. Delivers ~3 ms structured DOM snapshots (`dom/0px` zero-image turns) and exact `dom_click`, `dom_fill`, `dom_select`, and `dom_read` actions, automatically falling back to vision on canvas-heavy pages.
- **Warm persistent `codex app-server` backend (`poltermouse/backends.py`).** Replaced cold per-step `codex exec` spawns (~6–18 s, up to 62k tokens) with a persistent JSON-RPC `codex app-server` subprocess with built-in shell/browser/plugin tools disabled (`--disable shell_tool ...`) and `service_tier="fast"`. Warm turns drop to **1.1–3.2 s** with zero spurious shell tool attempts, while preserving automatic fallback to stripped `codex exec`.
- **Semantic action memory & upgraded grounding (`poltermouse/grounding.py`, `poltermouse/a11y.py`).** Every visual `click`/`dclick`/`fill` tags what was clicked in action history (`click(278,130 [Overdue])`) to prevent duplicate clicks. Added lazy ONNX `RapidOCR` Tier-2 OCR fallback for faint placeholders and dark CTA buttons, OpenCV geometric icon detection (`close`, `menu`, `plus`, `search`, `back`), and a timeout-bounded active-window AT-SPI2 helper.
- **Local Macro Replay Cache (`poltermouse/macros.py`).** Automatically records safe, coordinate-free, verified multi-step workflows in `~/.poltermouse/macros.json` (`0600`) and replays matching repeats locally in milliseconds at **0 model tokens**.
- **Faster Live Voice & Ambient Dock UX (`poltermouse/voice.py`, `poltermouse/audio.py`, `poltermouse/app.py`).** Defaulted Live backend to `gpt-6-luna`, added `dom_*` tools to `LIVE_VIDEO_TOOLS`, added early streaming transcript speculation (`on_early_transcript`) to pre-grab frames/DOM while the user finishes speaking, added a PulseAudio/sounddevice microphone picker with low-gain warning, `↑`/`↓` command history, auto-tuck dock on Live, and multi-monitor selection.

### Measured results via Codex CLI subscription (0 paid API usage)

| Benchmark (`provider="codex_sub"`, `gpt-6-luna`) | Result | Elapsed | Steps | Zero-image `dom/0px` steps | Notes |
|---|---|---:|---:|---:|---|
| Invoice filter + search (`HTML_INVOICE_TABLE`) | **PASS** (`INV-904`, `$4,625`) | **7.04 s** | 3 | 2 | vs 12.2 s visual warm / 17.56 s cold CLI; `dom_click`+`dom_fill` in **44 ms** |
| Dense 14 px checkboxes (`HTML_DENSE_SETTINGS`) | **PASS** (`CFG-OK-42A`) | **8.36 s** | 4 | 3 | Both checkboxes in **34 ms** + `RapidOCR` `click_text` on dark CTA |
| Shopping cart + promo (`HTML_CART`) | **PASS** (`$208`) | **14.20 s** | 7 | 4 | Row-disambiguated `"+ Add (Mechanical Keyboard)"` in **34 ms** |
| 9-control Enterprise order form (`HTML_ORDER_FORM`) | **PASS** (`#ORD-7742`, `$1,620`) | **11.57 s** | 4 | 3 | **All 8 inputs/selects/radio/checkbox batched in 1 turn (137 ms exec)** |
| 3-step setup wizard (`HTML_WIZARD`) | **PASS** (`WORKSPACE-READY-88`) | **14.27 s** | 5 | 4 | 0 screenshots sent across all 4 model turns (`ex=13–44 ms`) |
| **5-task Codex + Chrome DOM suite** | **5 / 5 (100%)** | **55.44 s** | **23** | **16** | **0 paid OpenAI API calls** |
| Local macro replay (repeat open + tile workflow) | **PASS** | **1.90 s** (was 3.08 s) | **1** (`macro`) | **1** | **0 model tokens**, **0 ms model latency** |
| Offline regression suite | **33 / 33 passed** | **0.78 s** | — | — | Covers DOM Bridge origin guard, CDP probe cache, macros, icons, Live |

---

## Reproduction

Run offline regressions from the project root with `python -m unittest discover -s tests`. For the paid synthetic test, run `python -m poltermouse.live_bench --use-api`. Add `--backend gpt-6-luna` to compare the lower-cost backend.

Run each desktop script in a separate disposable X11 session with a window manager, a new home directory and an isolated D-Bus session. These scripts control the test display and can send its contents to the configured OpenAI account. The browser fixture needs Chrome with first-run prompts already dismissed and the calculator test needs GNOME Calculator. Set `OPENAI_API_KEY` or supply `--config` with a path to your local configuration.

```bash
PYTHONPATH=. python tests/window_bench.py --isolated-display --out focus.json
PYTHONPATH=. python tests/desktop_bench.py --isolated-display
```

Use the same scripts with the baseline package for comparison. On the baseline, copy the synthetic runner into the package first. The benchmark selects the earlier text reader when the new inline reader is absent.

## Local command latency

December 21, 2026 · Linux X11 · [Individual samples](../results/latency-20261221.json)

A warm Poltermouse engine sent real XTest input to a separate GTK application on a disposable 1440×900 Xvnc display with xfwm4 and a private D-Bus session. Pure Mouse & Keyboard and the safety monitor were on. The overlay was off. Model access raised an error in the test. All 100 commands reached the expected handler, including all three wheel ticks for each scroll.

The timer starts at `run_task` and ends at the first matching event in GTK. For the button, the event is its click handler. Each command ran 20 times in rotating order. The first label lookup includes accessibility worker startup. The overall median was **4.36 ms**, the 95th percentile **61.54 ms** and the maximum **140.49 ms**. 94 of 100 events arrived within 50 ms. Engine return time had a **12.28 ms** median. A key can reach the app before the engine releases it, and an app can process queued input after the engine returns.

| Input | Median time to first event |
|---|---:|
| Next tab | 1.62 ms |
| Zoom in | 2.38 ms |
| Page down | 9.36 ms |
| Scroll down | 10.72 ms |
| Click Apricot by accessible name | 16.89 ms |

A [second 100-command run](../results/latency-overlay-20261221.json) used Xvfb with SHAPE 1.1 and the overlay active. All 100 inputs arrived. Median time to first event was **2.78 ms**, the 95th percentile **52.04 ms** and median engine return time **19.19 ms**. The two displays use different X servers, so the difference cannot be attributed to the overlay. On older servers with SHAPE 1.0, Poltermouse now skips the overlay to keep it from intercepting mouse clicks.

The test excludes launch, dock submission, painted frames, speech and model generation. It checks delivery of the intended input. It does not measure how quickly an arbitrary application finishes processing a command. OsmoDive and Poltermouse have not been timed on the same hardware and tasks.

To reproduce, use an empty disposable X11 desktop with a window manager, a private D-Bus session and the system Python GTK 3 and AT-SPI bindings. On Ubuntu these are provided by `python3-gi`, `gir1.2-gtk-3.0` and `gir1.2-atspi-2.0`. The GTK application must be able to publish its controls. Leave out `--labels` to test only keyboard and wheel input. Add `--overlay` to require a running click-through overlay.

```bash
python -m tests.latency_bench --isolated-display --labels --out latency.json
```

### Local Voice and streaming

The separate voice check used five eSpeak NG phrases in US English, sampled at 24 kHz and supplied in real-time 20 ms chunks to Local Voice. A cached Whisper `base.en` model ran on an RTX 4060 Laptop GPU. The microphone and spoken replies were disabled. All five phrases reached the expected GTK handler without a planner request. The interval from the last non-silent sample to the first event ranged from 381 to 593 ms, with a median of 390 ms. The five samples exclude model loading and do not measure accuracy with human voices, noise or different accents.

Local Voice starts decoding after 160 ms of silence. Short, recognized keyboard and wheel commands can be dispatched after 380 ms. Other requests normally wait for 620 ms. The detector uses an energy threshold, so its last voiced frame can precede the last nonzero sample. A continuation invalidates the draft. Local planning can prepare the command, look up controls and get the provider session ready, which can spend one fixed connection-check turn. It does not send unfinished transcripts to the desktop model. The control reader resolves a spoken click again before dispatch.

Codex CLI 0.179.0 and Claude Code 2.1.353 were tested against loopback endpoints returning scripted JSON in two pieces. Both delivered the first complete action before the final result. The engine checks that streamed calls match the prefix of the final response and executes the remaining calls once. Completion waits for the final result. Codex's one-shot fallback still waits for the whole response. These checks establish event handling only. Windows desktop behavior and real microphone performance remain unmeasured. Live provider latency is measured below.

### Model rounds and a research request

December 21, 2026 · Linux X11 · Codex CLI 0.179.0 (ChatGPT plan, `gpt-6-luna`, effort `none`) and Claude Code 2.1.353 (Claude plan, `sonnet`, thinking off) · raw runs for [Codex](../results/research-codex-20261221.json) and [Claude](../results/research-claude-20261221.json)

A session on the real desktop took **81.9 s** for one spoken request: open Google Docs, search for news about an upcoming model in a new tab, and write a report in the document. Its log showed 12 model rounds with a median of 5.5 s, one 12.8 s text search that failed, and input growing from 12,605 to 30,049 tokens.

Each provider was then timed alone with a 960×600 screenshot and a one-key answer. The time is from sending the view to the first complete action.

| Provider session | First action |
|---|---:|
| Codex, new thread for every view (earlier behavior) | 1.5–3.2 s |
| Codex, same thread after one answer | 1.1–1.9 s |
| Claude Code, first turn of a new process | 0.9–1.5 s |
| Claude Code, same process after one answer | 0.7–0.9 s |

Codex answered a 34-token prompt no faster than a 2,900-token one, so its floor is per request and not prompt size. Codex caches the prompt per thread. One Codex turn in these checks produced nothing for 54 s.

Poltermouse now keeps one Codex thread or Claude process for a task. It prepares the next one while idle: at start, after each task, when the dock opens or its first character is typed, and on early Local Voice text. Preparing spends one small fixed turn per task. A Codex thread is replaced after 8 views and a Claude process after 14. A round with no output after 4 s (Codex) or 3 s (Claude) is interrupted and sent once more, only if none of its actions has run. The Claude process starts with no tools, MCP servers or user settings.

The same request was then run end to end by `tests/research_bench.py`: the real engine and provider, real Chrome with a throwaway profile on a disposable Xvfb display, and local stand-in pages for Docs, a search page and three sources. The timer runs from `run_task` to its return. Both navigation steps ran locally. Each provider then needed five rounds: open the source, return to Docs, open a blank document, paste the report, confirm.

| Provider | Runs | Correct reports | Time, each run | Median round |
|---|---:|---:|---|---:|
| Codex `gpt-6-luna` | 3 | 3 | 12.7, 14.1, 13.2 s | 1.8 s |
| Claude Code `sonnet` | 3 | 3 | 9.1, 9.2, 9.4 s | 1.1 s |

A report counted as correct when the document held the model name, preview date and language count from the source page. The round that writes the report takes 2.9 to 5.6 s because the provider generates its text. One earlier Claude run took 16.2 s when a round stalled for 6.8 s inside the CLI, before the retry limit was lowered from 6 s to 3 s.

The full app was also started on a disposable Xvfb display with a compositor and a copy of the settings, and a two-action request was typed into its dock. It finished in 5.0 s with Codex and 3.8 s with Claude Code, one run each. That check found that a typed request left the dock as the active window, so the first round was shown only the dock. The engine now returns focus to the application behind it before the first view.

These numbers come from three runs per provider on one machine, one network and one day. The stand-in pages load instantly and need no sign-in, cookie notice or scrolling, so the real Google pages will take longer. OsmoDive was not run on this machine, and the 81.9 s session used the real pages, so neither comparison is like for like.

```bash
python -m tests.research_bench --isolated-display --provider claude_code --model sonnet --runs 3
```
