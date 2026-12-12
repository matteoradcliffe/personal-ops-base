# Personal Ops

Personal Ops is a private, local dashboard for tasks, an editable plan, and a focus timer. Open **Profile** to add a photo, pick colors, and set your daily mood. Use **Diary** for voice memos, **Budget** for income, spending and bills, and **Long-Term Plan** to add phases and track milestones. A new install starts with empty personal records.

## Get started

1. Install [Git](https://git-scm.com/downloads) and [Python 3.11 or newer](https://www.python.org/downloads/). On Windows, open a fresh PowerShell window after installing them. On Linux, install your distribution’s Python venv package if Python reports that `venv` or `ensurepip` is missing.
2. On this GitHub repository, open **Code → HTTPS** and copy the URL. Paste it in place of `REPOSITORY_URL`, then run these commands.

   ```sh
   git clone "REPOSITORY_URL"
   cd personal-ops-base
   ```

3. Run setup for your operating system. Setup creates `.venv`, installs and checks the dashboard dependencies, and asks you to choose a password of at least 12 characters. Your password input stays hidden. The app opens at [http://127.0.0.1:8765](http://127.0.0.1:8765).

   **Windows PowerShell**

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
   ```

   **macOS and Linux**

   ```sh
   python3 setup_starter.py
   ```

4. Sign in with the password you chose. Press **Ctrl+C** in the terminal to stop the dashboard. Rerunning setup keeps your existing account and records.

### Start again

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

On macOS and Linux, run `.venv/bin/python dashboard.py` from the clone.

### Try the fictional demo

Add `-Demo` to either PowerShell script or `--demo` to either Python command. Demo mode uses a temporary data directory and skips the account prompt. Your own records are stored separately.

### Setup options

| What you need | PowerShell | Python |
| --- | --- | --- |
| Set up now and start later | `-NoLaunch` | `--no-launch` |
| Start without opening a browser | `-NoBrowser` | `--no-browser` |
| Use another port if 8765 is busy | `-Port 8766` | `--port 8766` |

Use the setup command for the first row. Either the setup or start command accepts the other options. If setup stops, fix the error and run the same command again.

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

The dashboard listens only on your computer. Tasks, plans, profile settings and photos, Diary recordings, budgets, and password verification data are stored in `~/.personal-ops-base` by default. Set `OPS_BASE_DATA_DIR` before setup and start to use a different directory outside the checkout. Your mood clears on the next local day. The timer saves its current state in your browser.

`dashboard.py` connects the local routes. `todos.py` and `plan.py` handle storage, and `templates/` and `static/` contain the interface. Add reusable source files to the Git allowlist and keep local data outside the checkout. Run the starter tests with `python -m unittest discover -s tests` using the project virtual environment.

[MIT License](LICENSE)
