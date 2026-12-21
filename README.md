# Poltermouse

An open-source AI desktop assistant that clicks, types and draws on your screen from a spoken or typed request.

[Watch the demos](https://usmansharjeel619.github.io/poltermouse/) · [Quick start](#quick-start) · [Safety](#safety)

![Poltermouse building a monthly budget in LibreOffice Calc](docs/assets/demo-poltermouse/01-budget.gif)

## What you can ask it to do

| Result | Example request | Time |
| --- | --- | ---: |
| [<img width="210" src="docs/assets/demo-poltermouse/07-show-me.png" alt="Chart walkthrough">](docs/assets/demo-poltermouse/07-show-me.png) | **Chart walkthrough**<br>Show me which cells to select and where to click to make a column chart. | 7.96&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/03-sales-summary.png" alt="Quarterly sales summary">](docs/assets/demo-poltermouse/03-sales-summary.png) | **Quarterly sales summary**<br>Read the Q4 spreadsheet and write up the total, strongest and weakest regions, and monthly trend in Writer. | 11.75&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/01-budget.png" alt="Monthly budget">](docs/assets/demo-poltermouse/01-budget.png) | **Monthly budget**<br>Compare planned and actual spending. Add formulas, format the amounts as currency and build a column chart. | 47.99&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/10-tidy.png" alt="Handbook cleanup">](docs/assets/demo-poltermouse/10-tidy.png) | **Handbook cleanup**<br>Fix the headings and bullet lists, replace the company name, add page numbers and export a PDF. | 43.50&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/09-follow-up.png" alt="Inventory review">](docs/assets/demo-poltermouse/09-follow-up.png) | **Inventory review**<br>Calculate stock value, then sort by value and flag items with fewer than ten units in red. | 28.40&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/04-web-guide.png" alt="Museum visit guide">](docs/assets/demo-poltermouse/04-web-guide.png) | **Museum visit guide**<br>Turn the visitor page into a guide with opening hours, ticket prices, the address and exhibition dates. | 13.88&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/06-web-form.png" alt="Conference registration">](docs/assets/demo-poltermouse/06-web-form.png) | **Conference registration**<br>Request two tickets on a sample registration form, select workshops and meal preferences, then read back the confirmation code. | 26.00&nbsp;s |
| [<img width="210" src="docs/assets/demo-poltermouse/02-report.png" alt="Project status report">](docs/assets/demo-poltermouse/02-report.png) | **Project status report**<br>Draft a relaunch update with a milestone table, owners, due dates and a bulleted list of risks. | 53.85&nbsp;s |
| Text correction | **Kickoff invitation**<br>Change the meeting time and room while drafting the invitation. Keep the three-item agenda. | 21.75&nbsp;s |

<sub>Claude Code (Sonnet), 2-core Linux machine, default mode. [Full results](results/benchmark-poltermouse.json)</sub>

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
