"""
Pure helpers for the GitAnalyzer TUI:
- Persistent options (load/save ~/.config/gitanalyzer/config.json)
- Fast disk-only Git detection and lightweight background snapshots
- Folder browsing, Windows drive listing, and recursive fuzzy Git repo search
- Detached CLI subprocess launcher for Matplotlib charts
"""

from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Dict, List, Optional, Set, Tuple

from rich.text import Text
from textual.widgets.option_list import Option

from .git_engine import get_current_branch, is_git_repo

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SORT_METRICS = ("commits", "lines", "additions", "deletions", "net", "churn")
STARTUP_MODES = ("cwd", "last", "custom")
STARTUP_MODE_LABELS = {
    "cwd": "Current folder (where launched)",
    "last": "Last visited folder",
    "custom": "Custom folder",
}

OPTION_TABS_ANALYSIS = ("tab-history", "tab-files", "tab-report")
OPTION_TABS_GLOBAL = ("tab-history", "tab-files", "tab-report", "tab-general")
OPTION_TAB_LIST_SELECTORS = {
    "tab-history": "#list-history",
    "tab-files": "#list-files",
    "tab-report": "#list-report",
    "tab-general": "#list-general",
}

# Folders hidden in the Home folder browser.
BROWSER_SKIP_DIRS = {"__pycache__", "node_modules", ".venv", "venv"}

# Additional OS/build directories skipped during recursive fuzzy Git repo scans.
REPO_SCAN_SKIP_DIRS = BROWSER_SKIP_DIRS | {
    "AppData", "Windows", "Program Files", "Program Files (x86)", "ProgramData",
    "System Volume Information", "$Recycle.Bin", "Recovery",
    "Library", "System", "Applications", "Volumes", "private", "cores",
    "proc", "sys", "dev", "run", "snap", "tmp", "var", "usr", "etc", "lib", "lib64", "boot", "sbin",
    "target", "dist", "build", "out", "bin", "obj", "vendor",
}

DOUBLE_PRESS_WINDOW_SECONDS = 2.5

BANNER_LOGO_LINES = (
    (r"   _______ __     ___                __                     ", "bold bright_magenta"),
    (r"  / ____(_) /_   /   |  ____  ____ _/ /_  ______  ___  _____", "bold magenta"),
    (r" / / __/ / __/  / /| | / __ \/ __ `/ / / / /_  / / _ \/ ___/", "bold bright_cyan"),
    (r"/ /_/ / / /_   / ___ |/ / / / /_/ / / /_/ / / /_/  __/ /    ", "bold cyan"),
    (r"\____/_/\__/  /_/  |_/_/ /_/\__,_/_/\__, / /___/\___/_/     ", "bold blue"),
    (r"                                   /____/                   ", "bold bright_blue"),
)


# ---------------------------------------------------------------------------
# Options & Config Persistence
# ---------------------------------------------------------------------------

def get_default_save_dir() -> str:
    """Return the default folder for exported PNG and JSON files."""
    return str(Path.home() / "Downloads")


@dataclass
class AnalysisOptions:
    """Settings controlling what gets analyzed, how it's displayed, and where exports go."""

    repo_path: str = "."
    branch: Optional[str] = None
    since: Optional[str] = None
    until: Optional[str] = None
    ignore_patterns: List[str] = field(default_factory=list)
    allowed_extensions: Optional[Set[str]] = None
    respect_gitignore: bool = True
    no_blame: bool = False
    by_email: bool = False
    smart_filter: bool = True
    sort_by: str = "commits"
    top_n: int = 0
    workers: int = 16
    save_plot_path: str = ""
    save_dir: str = field(default_factory=get_default_save_dir)
    startup_mode: str = "cwd"
    startup_dir: str = ""
    last_dir: str = ""


def get_config_path() -> Path:
    """Return ~/.config/gitanalyzer/config.json (respecting XDG_CONFIG_HOME)."""
    xdg_root = os.environ.get("XDG_CONFIG_HOME")
    config_root = Path(xdg_root) if xdg_root else Path.home() / ".config"
    return config_root / "gitanalyzer" / "config.json"


def clone_options(options: AnalysisOptions, repo_path: Optional[str] = None) -> AnalysisOptions:
    """Return an isolated deep copy of AnalysisOptions (safe to edit per session)."""
    return replace(
        options,
        repo_path=options.repo_path if repo_path is None else repo_path,
        ignore_patterns=list(options.ignore_patterns),
        allowed_extensions=set(options.allowed_extensions) if options.allowed_extensions is not None else None,
    )


def load_global_options(repo_path: str = ".") -> AnalysisOptions:
    """Load saved default options from config.json, falling back safely to defaults."""
    options = AnalysisOptions(repo_path=repo_path)
    try:
        saved = json.loads(get_config_path().read_text(encoding="utf-8"))
    except Exception:
        return options
    if not isinstance(saved, dict):
        return options

    for text_field in ("branch", "since", "until"):
        setattr(options, text_field, saved.get(text_field) or None)

    if isinstance(saved.get("ignore_patterns"), list):
        options.ignore_patterns = [str(item) for item in saved["ignore_patterns"] if str(item).strip()]

    if isinstance(saved.get("allowed_extensions"), list):
        normalized_exts = {
            str(ext) if str(ext).startswith(".") else f".{ext}"
            for ext in saved["allowed_extensions"]
            if str(ext).strip()
        }
        options.allowed_extensions = normalized_exts or None

    for bool_field in ("respect_gitignore", "no_blame", "by_email", "smart_filter"):
        if isinstance(saved.get(bool_field), bool):
            setattr(options, bool_field, saved[bool_field])

    if saved.get("sort_by") in SORT_METRICS:
        options.sort_by = saved["sort_by"]
    if isinstance(saved.get("top_n"), int) and saved["top_n"] >= 0:
        options.top_n = saved["top_n"]
    if isinstance(saved.get("workers"), int) and saved["workers"] >= 1:
        options.workers = saved["workers"]
    if isinstance(saved.get("save_plot_path"), str):
        options.save_plot_path = saved["save_plot_path"]
    if isinstance(saved.get("save_dir"), str) and saved["save_dir"].strip():
        options.save_dir = saved["save_dir"].strip()
    if saved.get("startup_mode") in STARTUP_MODES:
        options.startup_mode = saved["startup_mode"]
    if isinstance(saved.get("startup_dir"), str):
        options.startup_dir = saved["startup_dir"].strip()
    if isinstance(saved.get("last_dir"), str):
        options.last_dir = saved["last_dir"].strip()

    return options


def save_global_options(options: AnalysisOptions) -> None:
    """Persist default options (excluding per-run repo_path) to config.json."""
    config_file = get_config_path()
    payload = {
        "branch": options.branch,
        "since": options.since,
        "until": options.until,
        "ignore_patterns": list(options.ignore_patterns),
        "allowed_extensions": sorted(options.allowed_extensions) if options.allowed_extensions else None,
        "respect_gitignore": options.respect_gitignore,
        "no_blame": options.no_blame,
        "by_email": options.by_email,
        "smart_filter": options.smart_filter,
        "sort_by": options.sort_by,
        "top_n": options.top_n,
        "workers": options.workers,
        "save_plot_path": options.save_plot_path,
        "save_dir": options.save_dir or get_default_save_dir(),
        "startup_mode": options.startup_mode if options.startup_mode in STARTUP_MODES else "cwd",
        "startup_dir": options.startup_dir,
        "last_dir": options.last_dir,
    }
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Fast Git & Disk Helpers
# ---------------------------------------------------------------------------

def split_csv_patterns(raw_value: str) -> List[str]:
    """Split a comma-separated input string into trimmed values."""
    return [part.strip().strip("\"'") for part in raw_value.split(",") if part.strip()]


def is_valid_git_repo(path: str) -> bool:
    """Safely check whether a path exists and belongs to a Git repository."""
    try:
        return os.path.isdir(path) and is_git_repo(path)
    except Exception:
        return False


def is_git_repo_root(folder: Path) -> bool:
    """Check whether a folder itself is a Git repository root (.git exists directly inside)."""
    return (folder / ".git").exists()


def find_git_root_fast(folder: Path) -> Optional[Path]:
    """Walk parent folders checking for .git on disk — zero subprocesses (<0.1 ms)."""
    try:
        resolved = folder.resolve()
    except Exception:
        return None
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def read_branch_fast(repo_root: Path) -> str:
    """Read the active branch directly from .git/HEAD without spawning git."""
    try:
        head_file = repo_root / ".git" / "HEAD"
        if head_file.is_file():
            content = head_file.read_text(encoding="utf-8", errors="replace").strip()
            if content.startswith("ref: refs/heads/"):
                return content[len("ref: refs/heads/"):]
            if content.startswith("ref: "):
                return content.rsplit("/", 1)[-1]
            return content[:7]
    except Exception:
        pass
    return get_current_branch(str(repo_root))


def clean_remote_url(raw_url: str) -> str:
    """Shorten a Git remote URL for display (e.g. github.com/user/repo)."""
    url = raw_url.strip().removesuffix(".git")
    if url.startswith("git@"):
        url = url[4:].replace(":", "/", 1)
    for scheme in ("https://", "http://", "ssh://"):
        if url.startswith(scheme):
            url = url[len(scheme):]
    return url


def run_git_quick(cwd: str, args: List[str]) -> str:
    """Run a short, read-only git command with a tight timeout for UI previews."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1.5,
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


def fetch_repo_snapshot(path: str, repo_root: Path) -> Dict[str, object]:
    """Gather lightweight repo info off the UI thread for the Home preview card."""
    branch = read_branch_fast(repo_root)
    commits_text = run_git_quick(path, ["rev-list", "--count", "HEAD"])
    commit_count = int(commits_text) if commits_text.isdigit() else 0

    tracked_files_text = run_git_quick(path, ["ls-files"])
    file_count = len(tracked_files_text.splitlines()) if tracked_files_text else 0

    remote_url = clean_remote_url(run_git_quick(path, ["remote", "get-url", "origin"]))

    # %x1f (unit separator) avoids collisions with commit subjects containing pipes or commas.
    log_output = run_git_quick(path, ["log", "-n", "5", "--format=%h\x1f%s\x1f%an\x1f%cr"])
    recent_commits: List[Tuple[str, str, str, str]] = []
    for line in log_output.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            recent_commits.append((parts[0], parts[1], parts[2], parts[3]))

    return {
        "kind": "repo",
        "root": repo_root,
        "branch": branch,
        "commits": commit_count,
        "files": file_count,
        "remote": remote_url,
        "recent": recent_commits,
    }


def fetch_folder_snapshot(folder: Path) -> Dict[str, object]:
    """Gather a quick non-recursive summary of a plain folder for the Home preview card."""
    repo_names: List[str] = []
    folder_names: List[str] = []
    file_count = 0
    try:
        for entry in folder.iterdir():
            if entry.name.startswith(".") or entry.name in BROWSER_SKIP_DIRS or entry.name.endswith(".egg-info"):
                continue
            if entry.is_dir():
                (repo_names if is_git_repo_root(entry) else folder_names).append(entry.name)
            else:
                file_count += 1
    except PermissionError:
        pass
    repo_names.sort(key=str.lower)
    folder_names.sort(key=str.lower)
    return {"kind": "folder", "repos": repo_names, "dirs": folder_names, "files": file_count}


# ---------------------------------------------------------------------------
# Folder Browsing & Fuzzy Repo Search
# ---------------------------------------------------------------------------

def list_connected_drives() -> List[Path]:
    """Return mounted drive roots on Windows (empty list on macOS/Linux)."""
    if os.name != "nt":
        return []
    return [
        Path(f"{chr(code)}:\\")
        for code in range(ord("A"), ord("Z") + 1)
        if os.path.exists(f"{chr(code)}:\\")
    ]


def list_folder_entries(folder: Path) -> List[Optional[Tuple[str, str, str]]]:
    """
    Build the rows shown in the Home folder browser.
    Each item is (display_label, entry_kind, payload_id), or None for a separator line.
    """
    entries: List[Optional[Tuple[str, str, str]]] = []

    repo_root = find_git_root_fast(folder)
    if repo_root is not None:
        branch = read_branch_fast(repo_root)
        repo_name = repo_root.name or str(repo_root)
        if repo_root == folder.resolve():
            label = f"▶  Analyze {repo_name}  ({branch})"
        else:
            label = f"▶  Analyze repo: {repo_name}  ({branch})"
        entries.append((label, "open", f"select:{repo_root}"))
        entries.append(None)

    if folder.parent != folder:
        entries.append(("↑  ..  (parent folder)", "up", f"cd:{folder.parent}"))
    elif os.name == "nt":
        entries.append(("↑  ..  (all drives)", "up", "drives"))

    try:
        subfolders = [
            child for child in folder.iterdir()
            if child.is_dir()
            and not child.name.startswith(".")
            and child.name not in BROWSER_SKIP_DIRS
            and not child.name.endswith(".egg-info")
        ]
    except PermissionError:
        subfolders = []

    # Show Git repositories first, followed by regular folders.
    git_repos = sorted((d for d in subfolders if is_git_repo_root(d)), key=lambda p: p.name.lower())
    plain_dirs = sorted((d for d in subfolders if not is_git_repo_root(d)), key=lambda p: p.name.lower())
    for repo in git_repos:
        entries.append((f"●  {repo.name}/   [git]", "repo", f"repo:{repo}"))
    for directory in plain_dirs:
        entries.append((f"▸  {directory.name}/", "dir", f"cd:{directory}"))
    return entries


def fuzzy_score(query: str, text: str) -> Optional[int]:
    """Return a lower-is-better score for prefix, substring, or subsequence match."""
    needle = query.strip().lower()
    if not needle:
        return 0
    haystack = text.lower()
    if haystack.startswith(needle):
        return 0
    substr_pos = haystack.find(needle)
    if substr_pos != -1:
        return 10 + substr_pos

    # Subsequence match (every query character appears in order).
    score = 100
    cursor = 0
    for ch in needle:
        found_at = haystack.find(ch, cursor)
        if found_at == -1:
            return None
        score += found_at - cursor
        cursor = found_at + 1
    return score


def fuzzy_query_score(query: str, name: str, relative_path: str = "") -> Optional[int]:
    """Score a space-separated multi-term query, prioritizing folder name over parent path."""
    terms = query.strip().split()
    if not terms:
        return 0
    total_score = 0
    for term in terms:
        name_score = fuzzy_score(term, name)
        if name_score is not None:
            total_score += name_score
            continue
        path_score = fuzzy_score(term, relative_path) if relative_path else None
        if path_score is None:
            return None
        total_score += 50 + path_score
    return total_score


def discover_git_repos(root: Path, max_depth: int = 4, max_dirs: int = 2500) -> List[Path]:
    """Breadth-first scan for Git repositories under root (including nested repos)."""
    discovered: List[Path] = []
    queue: List[Tuple[Path, int]] = [(root, 0)]
    visited_count = 0

    while queue and visited_count < max_dirs:
        current_dir, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        try:
            with os.scandir(current_dir) as entries:
                for entry in entries:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    name = entry.name
                    if name.startswith(".") or name in REPO_SCAN_SKIP_DIRS or name.endswith(".egg-info"):
                        continue
                    visited_count += 1
                    candidate = Path(entry.path)
                    if (candidate / ".git").exists():
                        discovered.append(candidate)
                    if depth + 1 < max_depth and visited_count < max_dirs:
                        queue.append((candidate, depth + 1))
                    if visited_count >= max_dirs:
                        break
        except (PermissionError, OSError):
            continue

    return discovered


# ---------------------------------------------------------------------------
# CLI Bridge & Text Formatting Helpers
# ---------------------------------------------------------------------------

def options_to_cli_args(options: AnalysisOptions, extra_flags: List[str]) -> List[str]:
    """Translate AnalysisOptions back into CLI flags for detached chart/export calls."""
    args = [options.repo_path, *extra_flags, "--sort", options.sort_by, "-w", str(options.workers)]
    if options.branch:
        args += ["-b", options.branch]
    if options.since:
        args += ["-s", options.since]
    if options.until:
        args += ["-u", options.until]
    if options.ignore_patterns:
        args += ["-i", *options.ignore_patterns]
    if options.allowed_extensions:
        args += ["-e", *sorted(options.allowed_extensions)]
    if not options.respect_gitignore:
        args.append("--no-gitignore")
    if not options.smart_filter:
        args.append("--all-files")
    if options.by_email:
        args.append("--by-email")
    if options.no_blame:
        args.append("--no-blame")
    if options.top_n > 0:
        args += ["--top", str(options.top_n)]
    return args


def launch_detached_cli(options: AnalysisOptions, extra_flags: List[str]) -> subprocess.Popen:
    """Run Matplotlib/save-plot in a child process so its GUI loop never blocks Textual."""
    cli_args = options_to_cli_args(options, extra_flags)
    return subprocess.Popen(
        [sys.executable, "-c", "import sys; from git_analyzer.cli import main; main(sys.argv[1:])", *cli_args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def build_banner_logo(available_width: int) -> Text:
    """Build the Home screen banner, falling back to a single-line title when narrow."""
    if available_width >= 64:
        logo = Text()
        for line, style in BANNER_LOGO_LINES:
            logo.append(line + "\n", style=style)
        logo.append("\nGit Insights  ·  Code Ownership  ·  Activity", style="dim")
        return logo
    return Text.assemble(
        ("⚡  G I T  A N A L Y Z E R\n\n", "bold bright_cyan"),
        ("Git Insights · Code Ownership · Activity", "dim"),
    )


def format_option_row(label: str, value: str, option_id: str) -> Option:
    """Create an OptionList row safely wrapped in Text so [ON]/[OFF] is never parsed as markup."""
    display = f"{label:<30}{value}" if value else label
    return Option(Text(display), id=option_id)


def format_folder_entry_text(label: str, kind: str) -> Text:
    """Style a Home browser row according to its entry kind."""
    if kind == "open":
        title_part, sep, branch_part = label.rpartition("  (")
        if sep:
            return Text.assemble((title_part, "bold cyan"), (f"  ({branch_part}", "dim cyan"))
        return Text(label, style="bold cyan")
    style = {"repo": "bold green", "up": "dim"}.get(kind, "")
    return Text(label, style=style)
