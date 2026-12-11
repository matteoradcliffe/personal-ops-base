# Personal Ops

Personal Ops is a private, local dashboard for tasks, an editable plan, and a focus timer. Open **Profile** to add a photo, pick colors, and set your daily mood. Use **Diary** for voice memos, **Budget** for income, spending and bills, and **Long-Term Plan** to add phases and track milestones. A new install starts with empty personal records.

## Windows setup

Copy the HTTPS clone URL from GitHub’s **Code** menu. Replace `REPOSITORY_URL` below with that URL.

```powershell
git clone "REPOSITORY_URL"
cd personal-ops-base
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
```

Setup checks for Python 3.11 or newer, installs the pinned packages in `.venv`, prompts for a dashboard password, and opens the app. Use at least 12 characters. If Python is missing, install it with the instructions printed by setup, open a new PowerShell window, and run setup again. [Official Python downloads](https://www.python.org/downloads/)

Sign in at the page setup opens. Press **Ctrl+C** in the terminal to stop the app. Rerunning setup keeps your records and password.

## Start the dashboard

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

Add `-Demo` to setup or start to try a temporary dashboard with fictional records. Add `-Port 8766` to use a different port. The default address is `http://127.0.0.1:8765`.

## macOS and Linux

From your clone, use Python 3.11 or later.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python dashboard.py --setup
.venv/bin/python dashboard.py
```

Add `--demo` to the last command for the fictional preview.

## Optional offline Diary transcription

Diary records and plays voice memos directly in your browser. Use the dashboard on
localhost and allow microphone access when prompted. You can edit a memo’s text
and mood from its entry.

Install the local speech backend to turn recordings into editable transcripts and
suggest a mood. From the Windows clone, run these commands once.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-diary.txt
.\.venv\Scripts\python.exe diary_transcription.py
```

Restart the dashboard after setup. On macOS or Linux, use `.venv/bin/python`.
Model setup downloads the speech model once. Transcription runs on your computer.

## Data and development

The dashboard listens only on your computer. Each install keeps tasks, password verification data, and plan revisions in `~/.personal-ops-base`. Set `OPS_BASE_DATA_DIR` before setup to choose a different directory outside the checkout. Profile changes are stored with your local records. Your mood clears on the next local day. The timer saves its current state in your browser.

`dashboard.py` connects the local routes. `todos.py` and `plan.py` handle storage, and `templates/` and `static/` contain the interface. Add reusable source files to the Git allowlist and keep local data outside the checkout. Run the starter tests with `python -m unittest discover -s tests` using the project virtual environment.

[MIT License](LICENSE)
