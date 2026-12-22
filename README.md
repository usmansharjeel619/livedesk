<h1 align="center"><img src="docs/assets/poltermouse.svg" alt="Poltermouse" width="100%"></h1>

<p align="center">
  <a href="LICENSE"><img src="docs/assets/license.svg" alt="MIT license"></a>
  <img src="docs/assets/python.svg" alt="Python 3.12">
  <img src="docs/assets/linux.svg" alt="Linux (X11)">
  <img src="docs/assets/windows.svg" alt="Windows (beta)">
</p>

**Give Poltermouse a task by voice or text.** It can read a spreadsheet and write a summary in another app, or draw instructions on your screen while you do the work.

[Watch the demos](https://usmansharjeel619.github.io/poltermouse/#demos) · [Quick start](#quick-start) · [Safety](#safety) · [Contributing](#contributing)

<p align="center">
  <a href="site/01-budget.mp4"><img width="700" src="docs/assets/budget-focus.gif" alt="Poltermouse entering expenses, calculating differences and making a chart in Calc"></a><br>
  <sub>Monthly budget in LibreOffice Calc · 47.99 s task time · <a href="https://usmansharjeel619.github.io/poltermouse/01-budget.mp4">Full recording</a></sub>
</p>

## Demo gallery

| Result | Example request | Time |
| --- | --- | ---: |
| [<img width="340" src="site/07-show-me-focus.webp" alt="Chart walkthrough">](site/07-show-me-focus.webp) | **Chart walkthrough**<br>Show me which cells to select and where to click to make a column chart. | 7.96&nbsp;s |
| [<img width="340" src="site/03-sales-summary-focus.webp" alt="Quarterly sales summary">](site/03-sales-summary-focus.webp) | **Quarterly sales summary**<br>Read the Q4 spreadsheet and write up the total, strongest and weakest regions, and monthly trend in Writer. | 11.75&nbsp;s |
| [<img width="340" src="site/01-budget-focus.webp" alt="Monthly budget">](site/01-budget-focus.webp) | **Monthly budget**<br>Compare planned and actual spending. Add formulas, format the amounts as currency and build a column chart. | 47.99&nbsp;s |
| [<img width="340" src="site/10-tidy-focus.webp" alt="Handbook cleanup">](site/10-tidy-focus.webp) | **Handbook cleanup**<br>Fix the headings and bullet lists, replace the company name, add page numbers and export a PDF. | 43.50&nbsp;s |
| [<img width="340" src="site/09-follow-up-focus.webp" alt="Inventory review">](site/09-follow-up-focus.webp) | **Inventory review**<br>Calculate stock value, then sort by value and flag items with fewer than ten units in red. | 28.40&nbsp;s |
| [<img width="340" src="site/04-web-guide-focus.webp" alt="Museum visit guide">](site/04-web-guide-focus.webp) | **Museum visit guide**<br>Turn the visitor page into a guide with opening hours, ticket prices, the address and exhibition dates. | 13.88&nbsp;s |
| [Recording](site/06-web-form.mp4) | **Conference registration**<br>Request two tickets on a sample registration form, select workshops and meal preferences, then read back the confirmation code. | 26.00&nbsp;s |
| [<img width="340" src="docs/assets/demo-poltermouse/02-report.png" alt="Project status report">](docs/assets/demo-poltermouse/02-report.png) | **Project status report**<br>Draft a relaunch update with a milestone table, owners, due dates and a bulleted list of risks. | 53.85&nbsp;s |
| Text correction | **Kickoff invitation**<br>Change the meeting time and room while drafting the invitation. Keep the three-item agenda. | 21.75&nbsp;s |

<sub>Claude Code (Sonnet), 2-core Linux machine, default mouse and keyboard mode. Times exclude recording lead-in and wrap-up. [Full results](results/benchmark-poltermouse.json)</sub>

## How it works

- **Work across apps.** Poltermouse reads the screen and uses the mouse and keyboard by default. It can move from a spreadsheet or browser to a document.
- **Learn as you go.** Ask for arrows, boxes and numbered instructions over the app you’re using.
- **Change course.** Pause a task, give a correction or queue a follow-up by voice or text.

## Quick start

Install Git and Python 3.12. Make sure `python3` on Linux or `python` on Windows points to Python 3.12. The launcher creates a virtual environment and installs dependencies on first use.

**Linux (X11, Debian or Ubuntu)**

```bash
sudo apt install xdotool python3-venv python3-gi gir1.2-atspi-2.0
git clone https://github.com/usmansharjeel619/poltermouse.git
cd poltermouse
bash run_linux.sh
```

**Windows (beta)**

```powershell
git clone https://github.com/usmansharjeel619/poltermouse.git
cd poltermouse
.\run_windows.bat
```

Open the dock’s gear menu and select **Models & Keys**. Choose a signed-in Claude Code, Codex or Gemini CLI, or enter an API key for OpenAI, Gemini or DeepSeek.

Open a spreadsheet, press **Ctrl+Shift+Space** and type “Show me how to chart these numbers.”

## Safety

**Press Esc twice to stop a task.** Poltermouse asks before purchases, account deletion, factory resets and destructive shell commands it recognizes. Everyday actions, including Send and Delete, run without prompts. Keep an eye on the screen because it can miss a label. Screenshots go to the model provider you choose.

## Poltermouse and OpenAI Skydive

Both take voice and text requests and can draw on screen. Poltermouse runs from MIT-licensed Python source on Linux (X11) and Windows (beta), with your choice of provider. Skydive is OpenAI’s desktop app for macOS and Windows and uses OpenAI models.

<sub>Skydive details checked December 2026 · [Meet Skydive](https://openai.com/index/meet-skydive/) · [Setup guide](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows)</sub>

Poltermouse is an independent project, not affiliated with or endorsed by OpenAI. Skydive, ChatGPT and Codex are OpenAI product names.

## FAQ

**Do I need an API key?**

You can use a signed-in CLI instead. Poltermouse is free under the MIT license. Your model provider’s pricing and usage limits apply.

**Can I ask for guidance only?**

Yes. Ask it to draw the steps on your screen and leave the clicks to you.

**Does it work on Wayland?**

Use an X11 session on Linux. Windows support is in beta.

## Contributing

[Report a bug](https://github.com/usmansharjeel619/poltermouse/issues) with your OS, model and steps to reproduce. Remove private data from logs and screenshots. For pull requests, include a focused test and describe how to check the change.

## License

[MIT](LICENSE)
