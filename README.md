# ⚡ GitAnalyzer

> A fast, polished local Git TUI & CLI tool that mirrors GitHub's Contributor Insights page for local and private repositories.

GitAnalyzer inspects any local Git repository folder and provides a breakdown of contributions, lines of code changed, surviving code ownership (via multi-threaded `git blame`), and GitHub-styled activity graphs.

---

## Features

- **Interactive TUI (Textual + Rich)**: Terminal-native theme (`ansi-dark`, transparent background), live resize reflow, framed Slant banner, live folder preview, Git-highlighted folder browser with Connected Drives & `f` find, persistent Default Options vs isolated Analysis Options, rounded-card Rich report with foreground scroll fade, 3 grouped action boxes, `Ctrl+C` copy, and double `Ctrl+Q` quit.
- **Total Commits**: Accurate commit count across the repository and per contributor.
- **Contributor Distribution**: Visual percentage bars and commit counts for each contributor.
- **Lines of Code Churn (+x / -y)**: Lines added, lines deleted, and net change per contributor.
- **Current Code Ownership (HEAD)**: Surviving lines of code in the latest commit attributable to each author using parallelized `git blame`.
- **Smart & .gitignore Filtering**: Automatically honors `.gitignore` rules and filters out binaries and vendor lockfiles (e.g. `package-lock.json`, minified JavaScript).
- **Language Distribution Bar**: Exact GitHub-style colored breakdown bar with canonical language colors and percentages.
- **Code Volume by Folder**: Compact VSCodeCounter-style breakdown of the biggest folders and their lines of code.
- **Per-Contributor Timeline Charts**: Interactive Matplotlib visualization showing overall activity over time as well as individual contribution timelines for top contributors.
- **Flexible Sorting & Exporting**: Sort by commits, additions, deletions, lines owned, net change, or export everything to JSON.

---

## Installation

GitAnalyzer requires Python 3.9+ and three dependencies (`rich`, `textual`, `matplotlib`).

### Run directly from this folder (no global command)
```bash
pip install -r requirements.txt
python analyzer.py [repo_path] [options]
```

*(Or skip straight to the optional global install below — `pip install -e .` installs both the dependencies and the `gitanalyzer` command in one step.)*

---

## Quick Usage Examples

### 1. Interactive Menu & Report (Default)
```bash
gitanalyzer                  # centered Home with live folder browser
gitanalyzer .                # analyzes current repo directly
gitanalyzer C:/path/to/repo  # analyzes a specific repo directly
# or: python analyzer.py
```

Home controls:
- `↑/↓`: Browse folders (Git repos highlighted in green with `[git]`, `▶ Analyze` row at top when inside a repo)
- `Enter` / 2nd click: Analyze a Git repo or open a plain folder (`1st click` highlights)
- `→`: Browse inside a folder (never triggers `Analyze` or `↑ ..`)
- `←` / `Backspace`: Move to parent folder (opens **Connected Drives** at a Windows drive root)
- `Shift+←` / `Shift+→`: Move back / forward through folder history
- `~`: Jump to Home directory
- `f`: Open inline **Find folder…** search (auto-hides when cleared; `Esc` cancels)
- `a` / `p` / `o`: Analyze · Paste Path (live validated) · **Default Options** (saved to `~/.config/gitanalyzer/config.json` with restore-to-defaults)
- `Esc`: Open Quit confirmation popup · `Ctrl+Q` (twice): Quit · `Ctrl+C`: Copy selected text (never quits)

Stats report controls (grouped as **View** | **Export** | **Navigate**):
- **View**: `o` Sort (session only) · `r` Refresh
- **Export**: `p` Plot · `s` Save PNG · `j` JSON
- **Navigate**: `f` **Analysis Options** (this run only) · `m` / `Esc` Home · `Ctrl+Q` (twice) Quit

### 2. Static Rich CLI Report (Original Mode)
```bash
gitanalyzer --cli
```

### 3. Analyze a Specific Repository Path
```bash
gitanalyzer C:/path/to/my-repo
# or static CLI: gitanalyzer C:/path/to/my-repo --cli
```

### 4. Open Interactive GitHub-Style Chart
```bash
gitanalyzer . -p
# or: gitanalyzer . --plot
```

### 5. Export Chart to Image Without Opening Window
```bash
gitanalyzer . --save-plot contributions.png
```

### 6. Skip Specific Files or Folders
```bash
gitanalyzer . -i "tests/*" "docs/*" "*.min.js"
```

### 7. Sort by Current Surviving Code Lines (Ownership)
```bash
gitanalyzer . --sort lines
```

### 8. Filter by Date Range or Branch
```bash
gitanalyzer . --since "2024-01-01" --until "2024-12-31" -b main
```

### 9. Instant Blameless Mode (Fast on Huge Monorepos)
```bash
gitanalyzer . --no-blame
```

### 10. Machine-Readable JSON Output
```bash
gitanalyzer . --json
```

---

## Global Install, Run & Uninstall *(Optional)*

You can run GitAnalyzer straight from this folder without installing it globally (`python analyzer.py`). If you'd like the `gitanalyzer` command available from any directory:

### Install globally
```bash
pip install -e .
```
*(Editable install keeps the command in sync with this repo. Make sure your Python `Scripts` folder on Windows — or `~/.local/bin` on macOS/Linux — is on your `PATH`.)*

### Run from anywhere
```bash
gitanalyzer                  # open Home menu
gitanalyzer .                # analyze current repository
gitanalyzer C:/path/to/repo  # analyze a specific repository
gitanalyzer --cli            # static CLI report
```

### Update
```bash
git pull
```
*(Editable installs pick up code changes immediately. Only re-run `pip install -e .` if dependencies or `pyproject.toml` change.)*

### Uninstall
```bash
pip uninstall gitanalyzer
```
*(Optional: delete `~/.config/gitanalyzer/config.json` if you also want to clear saved Default Options.)*

---

## CLI Options & Flags

| Flag | Short | Description |
|------|-------|-------------|
| `repo_path` | | Path to the Git repository (omit for TUI Home menu; default `.` in `--cli`) |
| `--branch` | `-b` | Specific branch or commit ref to analyze (default: HEAD) |
| `--since` | `-s` | Include commits after date or git revision (e.g. `2024-01-01`, `3 months ago`) |
| `--until` | `-u` | Include commits before date or git revision |
| `--ignore` | `-i` | Skip files or folders matching patterns (e.g. `-i 'tests/*' 'docs/' '*.min.js'`) |
| `--no-gitignore` | | Do not ignore files in `.gitignore` (`.gitignore` is respected by default) |
| `--tui` | | Force interactive full-screen TUI mode (default in TTY) |
| `--cli` | | Print static Rich CLI report instead of launching TUI |
| `--plot` | `-p` | Open interactive Matplotlib contribution chart window |
| `--save-plot PATH` | | Export chart to an image file (PNG, SVG, PDF) |
| `--sort METRIC` | | Sort table by: `commits`, `additions`, `deletions`, `lines`, `net`, `churn` |
| `--top N` | | Limit contributor table to top N authors (default: all in TUI, 20 in `--cli`; 0 for all) |
| `--by-email` | | Group contributors by email instead of author name |
| `--no-blame` | | Skip blame line ownership analysis for instant speed |
| `--all-files` | | Disable smart filtering and blame all tracked files |
| `--ext .py .js` | `-e` | Only calculate line ownership for specified file extensions |
| `--workers N` | `-w` | Number of worker threads for parallel blame (default: 16) |
| `--json` | | Output report as structured JSON |
| `--help` | `-h` | Show intuitive help guide with cheatsheet and exit |
