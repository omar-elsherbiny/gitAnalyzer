<div align="center">

# GitAnalyzer

Local Git repo stats, code ownership, and contribution graphs in your terminal.

![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white) ![Git](https://img.shields.io/badge/Git-Required-F05032?style=flat-square&logo=git&logoColor=white)

</div>

![GitAnalyzer Home Screen](assets/home.jpeg)

## What it does

Point it at any local Git repo and it gives you the breakdown you'd normally open GitHub Insights for, except it runs locally on private, offline, or unpushed repos too.

It opens as an interactive TUI by default, or you can pass `--cli` for a plain one-shot report.

- Browse folders and Git repos right from the Home screen, with a quick preview of recent commits and repo info
- See commits, lines added/deleted, net change, and active dates per contributor
- Calculate surviving lines at `HEAD` with multi-threaded `git blame` (or skip it with `--no-blame` on big repos)
- View a language breakdown bar and line counts by folder
- Open Matplotlib activity timelines, save charts as PNG/SVG/PDF, or export JSON
- Respects `.gitignore` and skips binaries and lockfiles out of the box

![GitAnalyzer Analysis Page](assets/analysis.jpeg)

## Install

You'll need **Python 3.9+** and **Git** installed.

```bash
git clone https://github.com/ZiedDev/gitAnalyzer.git
cd gitAnalyzer
```

**Run from this folder** (no global install):

```bash
pip install -r requirements.txt
python analyzer.py
```

**Or install globally** so you can run `gitanalyzer` from anywhere:

```bash
pip install -e .
```

> If `gitanalyzer` isn't found after installing, add Python's `Scripts` folder (Windows) or `~/.local/bin` (macOS/Linux) to your `PATH`.

### Update

```bash
cd path/to/gitAnalyzer
git pull
```

Since `pip install -e .` is an editable install, pulling updates takes effect right away. You only need to re-run `pip install -e .` (or `pip install -r requirements.txt`) if dependencies change.

### Uninstall

```bash
pip uninstall gitanalyzer
```

If you also want to remove saved settings:
- **Windows:** delete `%USERPROFILE%\.config\gitanalyzer\config.json`
- **macOS / Linux:** `rm -rf ~/.config/gitanalyzer`

## Usage

```bash
gitanalyzer                       # Open the Home menu
gitanalyzer .                     # Analyze the current repo
gitanalyzer C:/path/to/repo       # Analyze a specific repo
gitanalyzer --cli                 # Print the static report instead of the TUI
```

Handy flags:

```bash
gitanalyzer . -p                          # Open the contribution chart window
gitanalyzer . --save-plot chart.png       # Save chart image without opening a window
gitanalyzer . --sort lines                # Sort by surviving lines at HEAD
gitanalyzer . --since "2024-01-01"        # Filter commits by date
gitanalyzer . -i "tests/*" "docs/*"       # Ignore files or folders
gitanalyzer . --no-blame                  # Fast mode (skip git blame)
gitanalyzer . --json                      # Output JSON
```

## Controls & Flags

<details>
<summary><strong>Keyboard Controls (TUI)</strong></summary>

### Home

| Key | Action |
| --- | --- |
| `↑` / `↓` | Move through folders (`[git]` repos are highlighted in green) |
| `Enter` / 2nd click | Analyze a Git repo or open a folder (`1st click` highlights) |
| `→` | Browse inside the highlighted folder |
| `←` / `Backspace` | Parent folder (shows **Connected Drives** at a Windows drive root) |
| `Shift + ←` / `Shift + →` | Back / forward through folder history |
| `~` | Jump to your home directory |
| `f` / `Ctrl + F` | Find a folder (`↓` moves into results, `↑` at top or typing returns to search, `Ctrl+F` / `Esc` closes) |
| `a` / `p` / `o` | Analyze · Paste path · Default Options |
| `Tab` / `Shift + Tab` | Move focus between the list and buttons |
| `Esc` | Quit confirmation popup |
| `Ctrl + Q` (twice) | Quit |

### Analysis Page

| Group | Key | Action |
| --- | --- | --- |
| **View** | `o` | Open sort picker (this run only) |
| **View** | `r` | Refresh |
| **Export** | `p` | Open Matplotlib chart window |
| **Export** | `s` | Save PNG (to your Save location, default `~/Downloads`) |
| **Export** | `j` | Export JSON (to your Save location, default `~/Downloads`) |
| **Navigate** | `f` | Open Analysis Options (this run only) |
| **Navigate** | `m` / `Esc` | Back to Home |
| **Navigate** | `Ctrl + Q` (twice) | Quit |

### Options Menu

| Key | Action |
| --- | --- |
| `←` / `→`, `Tab` / `Shift+Tab`, `1`–`4` | Switch tabs: **1 History**, **2 Files**, **3 Report**, **4 General** *(Default Options on Home only)* |
| `Enter` / 2nd click | Edit or toggle the highlighted option |
| `r` (twice) | Restore defaults (factory defaults on Home, saved defaults on the Analysis page) |
| `Esc` | Close |

</details>

<details>
<summary><strong>All CLI Flags</strong></summary>

| Flag | Short | Description |
| --- | --- | --- |
| `repo_path` | | Path to the repo (omit for Home screen; defaults to `.` in `--cli`) |
| `--branch` | `-b` | Branch or commit ref to analyze (default: `HEAD`) |
| `--since` | `-s` | Include commits after date or git ref (e.g. `2024-01-01`, `3 months ago`) |
| `--until` | `-u` | Include commits before date or git ref |
| `--ignore` | `-i` | Skip files or folders matching patterns |
| `--no-gitignore` | | Ignore `.gitignore` rules |
| `--ext` | `-e` | Only count ownership for specific extensions (e.g. `-e .py .ts`) |
| `--all-files` | | Disable smart filtering and blame every tracked file |
| `--no-blame` | | Skip `git blame` ownership analysis |
| `--sort` | | Sort by `commits`, `additions`, `deletions`, `lines`, `net`, or `churn` |
| `--top` | | Max contributors shown (all in TUI, `20` in `--cli`, `0` for all) |
| `--by-email` | | Group contributors by email instead of name |
| `--workers` | `-w` | Parallel blame threads (default: `16`) |
| `--plot` | `-p` | Open interactive Matplotlib chart |
| `--save-plot` | | Export chart image (PNG, SVG, PDF) |
| `--json` | | Print JSON report |
| `--tui` | | Force interactive TUI |
| `--cli` | | Force static CLI report |
| `--help` | `-h` | Show help and exit |

</details>
