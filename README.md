# Personal Ops

Run a personal dashboard on your own computer to track tasks, mark them complete, and keep an editable Markdown plan. Each installation starts with an empty task list and a plan heading.

## Run locally

Install Python 3.11 or later. Download and extract the source or clone this repository. From the project directory, run the commands for your system.

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe dashboard.py
```

**macOS or Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python dashboard.py
```

Open http://127.0.0.1:8765 in your browser. Press Ctrl+C in the terminal to stop. Run the last command again to reopen your dashboard.

## Your data

The app stores tasks, the plan and the previous plan revision in the hidden `.personal-ops-base` directory under your home directory. To use another location, set `OPS_BASE_DATA_DIR` to a directory outside your checkout before starting. With the app stopped, copy that directory to back it up. Keep backups somewhere appropriate for private information.

The service listens on the loopback interface for use on a trusted personal computer. It uses local files and requires no accounts. The source includes the task store in `todos.py`, the plan editor in `plan.py`, and the web routes in `dashboard.py`. Add your own integrations as needed. The repository uses an allowlist in `.gitignore`. When extending the code, add intended source paths to that list and review the staged diff.
