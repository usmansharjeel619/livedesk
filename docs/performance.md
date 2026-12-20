# LiveDesk performance report

December 20, 2026 · Linux X11 · [Measurements](../results/performance-20261220.json)

The baseline is commit `3f92b9c`. These are small before-and-after checks on one machine. They measure LiveDesk versions. OpenAI’s [Skydive tests](https://openai.com/index/meet-skydive/) use other tasks and infrastructure.

## What changed

- **Window control.** Exact, unique window names can go directly to the window manager. LiveDesk verifies the active window ID. Ambiguous commands use the planner. Recognized app launches can also skip the first model call.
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

## Reproduction

Run offline regressions from the project root with `python -m unittest discover -s tests`. For the paid synthetic test, run `python -m livedesk.live_bench --use-api`. Add `--backend gpt-6-luna` to compare the lower-cost backend.

Run each desktop script in a separate disposable X11 session with a window manager, a new home directory and an isolated D-Bus session. These scripts control the test display and can send its contents to the configured OpenAI account. The browser fixture needs Chrome with first-run prompts already dismissed and the calculator test needs GNOME Calculator. Set `OPENAI_API_KEY` or supply `--config` with a path to your local configuration.

```bash
PYTHONPATH=. python tests/window_bench.py --isolated-display --out focus.json
PYTHONPATH=. python tests/desktop_bench.py --isolated-display
```

Use the same scripts with the baseline package for comparison. On the baseline, copy the synthetic runner into the package first. The benchmark selects the earlier text reader when the new inline reader is absent.
