"""
Terminal-native interactive TUI for GitAnalyzer built with Textual.

- Inherits the terminal's native ANSI palette and transparent background.
- Live resize reflow across Home, Options, and Stats screens.
- Persistent default options (~/.config/gitanalyzer/config.json) isolated from
  per-run analysis options on the Stats screen.
- Ctrl+Q twice quits (Ctrl+C copies selected text and never quits).
"""

from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

from rich.style import Style
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.geometry import Region
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Input,
    Label,
    OptionList,
    ProgressBar,
    Static,
    TabbedContent,
    TabPane,
)
from textual.widgets.option_list import Option
from textual.worker import get_current_worker

from .cli_formatter import build_report
from .git_engine import analyze_repository, get_current_branch, get_git_root, get_head_commit_info, is_git_repo
from .models import RepoSummary

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SORT_METRICS = ("commits", "lines", "additions", "deletions", "net", "churn")
OPT_TAB_IDS = ("tab-filters", "tab-speed", "tab-output")
OPT_LIST_MAP = {
    "tab-filters": "#list-filters",
    "tab-speed": "#list-speed",
    "tab-output": "#list-output",
}
_SKIP_DIRS = {"__pycache__", "node_modules", ".venv", "venv"}
_FADE_EDGE = Style(color="bright_black", dim=True)
_FADE_MID = Style(dim=True)
_QUIT_CONFIRM_WINDOW = 2.5

LOGO_LINES = (
    (r"   _______ __     ___                __                     ", "bold bright_magenta"),
    (r"  / ____(_) /_   /   |  ____  ____ _/ /_  ______  ___  _____", "bold magenta"),
    (r" / / __/ / __/  / /| | / __ \/ __ `/ / / / /_  / / _ \/ ___/", "bold bright_cyan"),
    (r"/ /_/ / / /_   / ___ |/ / / / /_/ / / /_/ / / /_/  __/ /    ", "bold cyan"),
    (r"\____/_/\__/  /_/  |_/_/ /_/\__,_/_/\__, / /___/\___/_/     ", "bold blue"),
    (r"                                   /____/                   ", "bold bright_blue"),
)


# ---------------------------------------------------------------------------
# Options & persistence
# ---------------------------------------------------------------------------

@dataclass
class AnalysisOptions:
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


def _config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "gitanalyzer" / "config.json"


def _clone_options(opts: AnalysisOptions, repo_path: Optional[str] = None) -> AnalysisOptions:
    return replace(
        opts,
        repo_path=opts.repo_path if repo_path is None else repo_path,
        ignore_patterns=list(opts.ignore_patterns),
        allowed_extensions=set(opts.allowed_extensions) if opts.allowed_extensions is not None else None,
    )


def load_global_options(repo_path: str = ".") -> AnalysisOptions:
    """Load persisted default options from config.json, falling back to defaults."""
    opts = AnalysisOptions(repo_path=repo_path)
    try:
        data = json.loads(_config_path().read_text(encoding="utf-8"))
    except Exception:
        return opts
    if not isinstance(data, dict):
        return opts

    for key in ("branch", "since", "until"):
        opts.__dict__[key] = data.get(key) or None
    if isinstance(data.get("ignore_patterns"), list):
        opts.ignore_patterns = [str(x) for x in data["ignore_patterns"] if str(x).strip()]
    if isinstance(data.get("allowed_extensions"), list):
        exts = {str(x) if str(x).startswith(".") else f".{x}" for x in data["allowed_extensions"] if str(x).strip()}
        opts.allowed_extensions = exts or None
    for key in ("respect_gitignore", "no_blame", "by_email", "smart_filter"):
        if isinstance(data.get(key), bool):
            setattr(opts, key, data[key])
    if data.get("sort_by") in SORT_METRICS:
        opts.sort_by = data["sort_by"]
    if isinstance(data.get("top_n"), int) and data["top_n"] >= 0:
        opts.top_n = data["top_n"]
    if isinstance(data.get("workers"), int) and data["workers"] >= 1:
        opts.workers = data["workers"]
    if isinstance(data.get("save_plot_path"), str):
        opts.save_plot_path = data["save_plot_path"]
    return opts


def save_global_options(opts: AnalysisOptions) -> None:
    """Persist default options (excluding repo_path) to config.json."""
    path = _config_path()
    payload = {
        "branch": opts.branch,
        "since": opts.since,
        "until": opts.until,
        "ignore_patterns": list(opts.ignore_patterns),
        "allowed_extensions": sorted(opts.allowed_extensions) if opts.allowed_extensions else None,
        "respect_gitignore": opts.respect_gitignore,
        "no_blame": opts.no_blame,
        "by_email": opts.by_email,
        "smart_filter": opts.smart_filter,
        "sort_by": opts.sort_by,
        "top_n": opts.top_n,
        "workers": opts.workers,
        "save_plot_path": opts.save_plot_path,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _split_csv(value: str) -> List[str]:
    return [p.strip().strip("\"'") for p in value.split(",") if p.strip()]


def _safe_is_git_repo(path: str) -> bool:
    try:
        return os.path.isdir(path) and is_git_repo(path)
    except Exception:
        return False


def _is_git_root(folder: Path) -> bool:
    """Fast check for actual Git repo roots (skips subfolders like __pycache__)."""
    return (folder / ".git").exists()


def _format_filters(opts: AnalysisOptions) -> Optional[str]:
    parts = []
    if opts.branch:
        parts.append(f"branch={opts.branch}")
    if opts.since:
        parts.append(f"since={opts.since}")
    if opts.until:
        parts.append(f"until={opts.until}")
    if opts.allowed_extensions:
        parts.append(f"ext={', '.join(sorted(opts.allowed_extensions))}")
    if opts.ignore_patterns:
        parts.append(f"ignore={', '.join(opts.ignore_patterns)}")
    if not opts.respect_gitignore:
        parts.append(".gitignore=off")
    if not opts.smart_filter:
        parts.append("all-files")
    if opts.no_blame:
        parts.append("no-blame")
    if opts.by_email:
        parts.append("by-email")
    if opts.workers != 16:
        parts.append(f"workers={opts.workers}")
    return ", ".join(parts) if parts else None


def _active_option_count(opts: AnalysisOptions) -> int:
    return sum(
        bool(x)
        for x in (
            opts.branch, opts.since, opts.until, opts.ignore_patterns,
            opts.allowed_extensions, not opts.respect_gitignore,
            not opts.smart_filter, opts.no_blame, opts.by_email,
            opts.sort_by != "commits", opts.top_n > 0,
            opts.workers != 16, opts.save_plot_path,
        )
    )


def _options_summary_line(opts: AnalysisOptions) -> str:
    parts = [
        f"sort: {opts.sort_by}",
        f"gitignore: {'on' if opts.respect_gitignore else 'off'}",
        f"blame: {'off' if opts.no_blame else 'on'}",
    ]
    if opts.branch:
        parts.append(f"branch: {opts.branch}")
    if opts.since:
        parts.append(f"since: {opts.since}")
    if opts.ignore_patterns:
        parts.append(f"ignore: {len(opts.ignore_patterns)}")
    return "  ·  ".join(parts)


def _options_to_cli_args(opts: AnalysisOptions, extra: List[str]) -> List[str]:
    args = [opts.repo_path, *extra, "--sort", opts.sort_by, "-w", str(opts.workers)]
    if opts.branch:
        args += ["-b", opts.branch]
    if opts.since:
        args += ["-s", opts.since]
    if opts.until:
        args += ["-u", opts.until]
    if opts.ignore_patterns:
        args += ["-i", *opts.ignore_patterns]
    if opts.allowed_extensions:
        args += ["-e", *sorted(opts.allowed_extensions)]
    if not opts.respect_gitignore:
        args.append("--no-gitignore")
    if not opts.smart_filter:
        args.append("--all-files")
    if opts.by_email:
        args.append("--by-email")
    if opts.no_blame:
        args.append("--no-blame")
    if opts.top_n > 0:
        args += ["--top", str(opts.top_n)]
    return args


def _run_detached_cli(opts: AnalysisOptions, extra: List[str]) -> subprocess.Popen:
    """Launch Matplotlib/save-plot in a child process so its GUI loop never blocks Textual."""
    args = _options_to_cli_args(opts, extra)
    return subprocess.Popen(
        [sys.executable, "-c", "import sys; from git_analyzer.cli import main; main(sys.argv[1:])", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _build_logo(width: int) -> Text:
    if width >= 64:
        logo = Text()
        for line, style in LOGO_LINES:
            logo.append(line + "\n", style=style)
        logo.append("Git Insights  ·  Code Ownership  ·  Activity", style="dim")
        return logo
    return Text.assemble(
        ("⚡  G I T  A N A L Y Z E R\n", "bold bright_cyan"),
        ("Git Insights · Code Ownership · Activity", "dim"),
    )


def _option_row(label: str, value: str, option_id: str) -> Option:
    # Wrap in Text(...) so literal brackets like [ON]/[OFF] are never parsed as Rich markup.
    return Option(Text(f"{label:<30}{value}" if value else label), id=option_id)


def _list_connected_drives() -> List[Path]:
    """Return mounted drive roots on Windows (empty list on POSIX)."""
    if os.name != "nt":
        return []
    return [Path(f"{chr(c)}:\\") for c in range(ord("A"), ord("Z") + 1) if os.path.exists(f"{chr(c)}:\\")]


def _list_folder_entries(folder: Path) -> List[Optional[Tuple[str, str, str]]]:
    """Return (label, kind, payload) entries; None marks a horizontal separator."""
    entries: List[Optional[Tuple[str, str, str]]] = []
    if _safe_is_git_repo(str(folder)):
        root = Path(get_git_root(str(folder))).resolve()
        branch = get_current_branch(str(folder))
        if root == folder.resolve():
            label = f"▶  Analyze {root.name or str(root)}  ({branch})"
        else:
            label = f"▶  Analyze repo: {root.name or str(root)}  ({branch})"
        entries.append((label, "open", f"select:{root}"))
        entries.append(None)

    if folder.parent != folder:
        entries.append(("↑  ..  (parent folder)", "up", f"cd:{folder.parent}"))
    elif os.name == "nt":
        entries.append(("↑  ..  (all drives)", "up", "drives"))

    try:
        subdirs = [
            p for p in folder.iterdir()
            if p.is_dir()
            and not p.name.startswith(".")
            and p.name not in _SKIP_DIRS
            and not p.name.endswith(".egg-info")
        ]
    except PermissionError:
        subdirs = []

    repos = sorted((d for d in subdirs if _is_git_root(d)), key=lambda p: p.name.lower())
    plain = sorted((d for d in subdirs if not _is_git_root(d)), key=lambda p: p.name.lower())
    for d in repos:
        entries.append((f"●  {d.name}/   [git]", "repo", f"repo:{d}"))
    for d in plain:
        entries.append((f"▸  {d.name}/", "dir", f"cd:{d}"))
    return entries


def _fuzzy_score(query: str, text: str) -> Optional[int]:
    """Return lower-is-better score for prefix, substring, or subsequence match."""
    q = query.strip().lower()
    if not q:
        return 0
    t = text.lower()
    if t.startswith(q):
        return 0
    pos = t.find(q)
    if pos != -1:
        return 10 + pos
    score, ti = 100, 0
    for ch in q:
        found = t.find(ch, ti)
        if found == -1:
            return None
        score += found - ti
        ti = found + 1
    return score


def _entry_style(kind: str) -> str:
    return {"open": "bold bright_cyan", "repo": "bold green", "up": "dim"}.get(kind, "")


# ---------------------------------------------------------------------------
# Reusable widgets
# ---------------------------------------------------------------------------

class ClickOptionList(OptionList):
    """OptionList where the 1st click highlights an option and clicking it again opens it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._suppress_next_select = False

    async def _on_click(self, event: events.Click) -> None:
        # Textual dispatches _on_click across the full MRO, so OptionList._on_click
        # runs immediately after this and invokes action_select().
        clicked = event.style.meta.get("option")
        if clicked is None or self._options[clicked].disabled:
            self._suppress_next_select = False
            return
        already_selected = self.has_focus and self.highlighted == clicked
        self.focus()
        self.highlighted = clicked
        self._suppress_next_select = not already_selected

    def action_select(self) -> None:
        if self._suppress_next_select:
            self._suppress_next_select = False
            return
        super().action_select()


class FadingReport(Static):
    """Static report with a 2-row foreground fade at scrollable top/bottom edges."""

    def render_lines(self, crop: Region):
        lines = super().render_lines(crop)
        sc = self.parent
        if not isinstance(sc, VerticalScroll) or sc.max_scroll_y <= 0 or not lines:
            return lines
        n = len(lines)
        if sc.scroll_y > 0:
            lines[0] = lines[0].apply_style(_FADE_EDGE)
            if n > 2:
                lines[1] = lines[1].apply_style(_FADE_MID)
        if sc.scroll_y < sc.max_scroll_y:
            lines[-1] = lines[-1].apply_style(_FADE_EDGE)
            if n > 2:
                lines[-2] = lines[-2].apply_style(_FADE_MID)
        return lines


class IndicatorScroll(VerticalScroll):
    """VerticalScroll syncing edge foreground fade, border glow, and scroll % pill."""

    def sync_indicators(self) -> None:
        try:
            frame = self.screen.query_one("#stats-frame", Vertical)
            report = self.query_one("#report-view", FadingReport)
        except Exception:
            return
        max_y = self.max_scroll_y
        can_up = max_y > 0 and self.scroll_y > 0
        can_down = max_y > 0 and self.scroll_y < max_y
        frame.set_class(can_up, "can-up")
        frame.set_class(can_down, "can-down")
        if max_y > 0:
            pct = int(round((self.scroll_y / max_y) * 100))
            frame.border_subtitle = f" {'▲ ' if can_up else ''}{pct}%{' ▼' if can_down else ''} "
        else:
            frame.border_subtitle = ""
        report.refresh()

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self.sync_indicators()

    def on_resize(self) -> None:
        self.call_after_refresh(self.sync_indicators)


# ---------------------------------------------------------------------------
# Modals
# ---------------------------------------------------------------------------

class PromptModal(ModalScreen[Optional[str]]):
    """Single-line input modal with optional live validation."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    CSS = """
    PromptModal { align: center middle; background: transparent; }
    #prompt-box {
        width: 64; max-width: 94%; height: auto;
        background: ansi_default; border: round ansi_cyan; padding: 1 2;
    }
    #prompt-label { margin-bottom: 1; color: ansi_cyan; text-style: bold; }
    #prompt-input { background: transparent; border: round ansi_bright_black; }
    #prompt-input:focus { border: round ansi_cyan; }
    #prompt-error { color: ansi_red; height: auto; display: none; }
    #prompt-error.visible { display: block; }
    #prompt-buttons { height: 3; align: right middle; margin-top: 1; }
    #prompt-buttons Button { margin-left: 1; }
    #prompt-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def __init__(
        self,
        title: str,
        prompt: str,
        value: str = "",
        placeholder: str = "",
        validator: Optional[Callable[[str], Optional[str]]] = None,
    ):
        super().__init__()
        self._title = title
        self._prompt = prompt
        self._value = value
        self._placeholder = placeholder
        self._validator = validator

    def compose(self) -> ComposeResult:
        with Vertical(id="prompt-box") as box:
            box.border_title = f" {self._title} "
            yield Label(self._prompt, id="prompt-label")
            yield Input(value=self._value, placeholder=self._placeholder, id="prompt-input")
            yield Static("", id="prompt-error")
            with Horizontal(id="prompt-buttons"):
                yield Button("Cancel", id="btn-cancel")
                yield Button("OK", id="btn-ok", classes="primary-btn")
            yield Static("Enter confirm · Esc cancel", id="prompt-hint")

    def on_mount(self) -> None:
        inp = self.query_one("#prompt-input", Input)
        self._validate(inp.value)
        inp.focus()

    def _validate(self, value: str) -> bool:
        err = self._validator(value) if self._validator else None
        btn = self.query_one("#btn-ok", Button)
        msg = self.query_one("#prompt-error", Static)
        btn.disabled = bool(err)
        if err:
            msg.update(err)
            msg.add_class("visible")
            return False
        msg.remove_class("visible")
        return True

    @on(Input.Changed, "#prompt-input")
    def _on_changed(self, event: Input.Changed) -> None:
        self._validate(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#btn-cancel")
    def _on_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#btn-ok")
    def _on_ok(self) -> None:
        val = self.query_one("#prompt-input", Input).value
        if self._validate(val):
            self.dismiss(val)

    @on(Input.Submitted, "#prompt-input")
    def _on_submit(self, event: Input.Submitted) -> None:
        if self._validate(event.value):
            self.dismiss(event.value)


class QuitModal(ModalScreen[bool]):
    """Quit confirmation popup triggered by Escape on HomeScreen."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("n", "cancel", "Cancel"),
        Binding("y", "confirm", "Quit"),
        Binding("ctrl+q", "confirm", "Quit", priority=True),
        Binding("left", "focus_cancel", "Cancel", show=False),
        Binding("right", "focus_quit", "Quit", show=False),
    ]

    CSS = """
    QuitModal { align: center middle; background: transparent; }
    #quit-box {
        width: 48; max-width: 92%; height: auto;
        background: ansi_default; border: round ansi_red; padding: 1 2;
    }
    #quit-text { width: 100%; text-align: center; margin-bottom: 1; }
    #quit-buttons { height: 3; align: center middle; }
    #quit-buttons Button { margin: 0 1; }
    #quit-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="quit-box") as box:
            box.border_title = " Quit GitAnalyzer "
            yield Static("Are you sure you want to exit?", id="quit-text")
            with Horizontal(id="quit-buttons"):
                yield Button("Cancel", id="btn-quit-cancel")
                yield Button("Quit", id="btn-quit-yes", classes="danger-btn")
            yield Static("←/→ select · Enter confirm · Esc cancel", id="quit-hint")

    def on_mount(self) -> None:
        self.query_one("#btn-quit-cancel", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_focus_cancel(self) -> None:
        self.query_one("#btn-quit-cancel", Button).focus()

    def action_focus_quit(self) -> None:
        self.query_one("#btn-quit-yes", Button).focus()

    @on(Button.Pressed, "#btn-quit-cancel")
    def _on_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#btn-quit-yes")
    def _on_yes(self) -> None:
        self.dismiss(True)


class SelectModal(ModalScreen[Optional[str]]):
    """Clean selection popup for choosing a single value (e.g. sort metric)."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    CSS = """
    SelectModal { align: center middle; background: transparent; }
    #select-box {
        width: 44; max-width: 92%; height: auto;
        background: ansi_default; border: round ansi_cyan; padding: 1 2;
    }
    #select-list { background: transparent; border: none; height: auto; max-height: 12; }
    #select-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def __init__(self, title: str, choices: Tuple[str, ...], current: str):
        super().__init__()
        self._title = title
        self._choices = choices
        self._current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="select-box") as box:
            box.border_title = f" {self._title} "
            yield OptionList(id="select-list")
            yield Static("↑/↓ move · Enter select · Esc cancel", id="select-hint")

    def on_mount(self) -> None:
        lst = self.query_one("#select-list", OptionList)
        for choice in self._choices:
            marker = "● " if choice == self._current else "  "
            lst.add_option(Option(Text(f"{marker}{choice}"), id=choice))
        if self._current in self._choices:
            lst.highlighted = self._choices.index(self._current)
        lst.focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(OptionList.OptionSelected, "#select-list")
    def _on_pick(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)


class OptionsScreen(ModalScreen[Optional[Tuple[AnalysisOptions, bool]]]):
    """3-tab Options modal: [1] Filters | [2] Speed | [3] Output."""

    BINDINGS = [
        Binding("1", "tab('tab-filters')", "Filters", show=False),
        Binding("2", "tab('tab-speed')", "Speed", show=False),
        Binding("3", "tab('tab-output')", "Output", show=False),
        Binding("left", "step_tab(-1)", "Previous tab", show=False, priority=True),
        Binding("right", "step_tab(1)", "Next tab", show=False, priority=True),
        Binding("tab", "step_tab(1)", "Next tab", show=False, priority=True),
        Binding("shift+tab", "step_tab(-1)", "Previous tab", show=False, priority=True),
        Binding("escape", "done", "Done"),
    ]

    CSS = """
    OptionsScreen { align: center middle; background: transparent; }
    #opts-box {
        width: 78; max-width: 96%; height: auto; max-height: 90%;
        background: ansi_default; border: round ansi_cyan; padding: 1 2;
    }
    #opts-tabs { height: auto; background: transparent; }
    #opts-tabs TabPane { padding: 1 0 0 0; height: auto; }
    #opts-box ClickOptionList { background: transparent; border: none; height: auto; max-height: 12; }
    #opts-actions { height: 3; align: right middle; margin-top: 1; }
    #opts-actions Button { margin-left: 1; }
    #opts-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def __init__(self, options: AnalysisOptions, is_global: bool = False):
        super().__init__()
        self.opts = _clone_options(options)
        self.is_global = is_global
        self.data_changed = False

    def compose(self) -> ComposeResult:
        title = " ⚙  Default Options (saved) " if self.is_global else " ⚙  Analysis Options (this run only) "
        with Vertical(id="opts-box") as box:
            box.border_title = title
            with TabbedContent(id="opts-tabs"):
                with TabPane("1 Filters", id="tab-filters"):
                    yield ClickOptionList(id="list-filters")
                with TabPane("2 Speed", id="tab-speed"):
                    yield ClickOptionList(id="list-speed")
                with TabPane("3 Output", id="tab-output"):
                    yield ClickOptionList(id="list-output")
            with Horizontal(id="opts-actions"):
                yield Button("Restore defaults", id="btn-opts-reset", classes="danger-btn")
                yield Button("Done", id="btn-opts-done", classes="primary-btn")
            yield Static("←/→ or 1-3 tabs · Click again/Enter edit · Esc done", id="opts-hint")

    def on_mount(self) -> None:
        self._refresh_all()
        self.query_one("#list-filters", ClickOptionList).focus()

    def _onoff(self, val: bool) -> str:
        return "[ON]" if val else "[OFF]"

    def _set_list(self, selector: str, rows: List[Option]) -> None:
        lst = self.query_one(selector, ClickOptionList)
        prev = lst.highlighted or 0
        lst.clear_options()
        lst.add_options(rows)
        if lst.option_count:
            lst.highlighted = min(prev, lst.option_count - 1)

    def _refresh_all(self) -> None:
        o = self.opts
        ext_val = ", ".join(sorted(o.allowed_extensions)) if o.allowed_extensions else "(all)"
        ign_val = ", ".join(o.ignore_patterns) if o.ignore_patterns else "(none)"
        self._set_list("#list-filters", [
            _option_row("Branch (-b)", o.branch or "HEAD", "branch"),
            _option_row("Since (-s)", o.since or "(all time)", "since"),
            _option_row("Until (-u)", o.until or "(latest)", "until"),
            _option_row("Ignore patterns (-i)", ign_val, "ignore"),
            _option_row("Extensions only (-e)", ext_val, "ext"),
        ])
        self._set_list("#list-speed", [
            _option_row("Respect .gitignore", self._onoff(o.respect_gitignore), "gitignore"),
            _option_row("Smart filter", self._onoff(o.smart_filter), "smart"),
            _option_row("Skip blame (--no-blame)", self._onoff(o.no_blame), "noblame"),
            _option_row("Blame workers (-w)", str(o.workers), "workers"),
        ])
        self._set_list("#list-output", [
            _option_row("Sort metric (--sort)", o.sort_by, "sort"),
            _option_row("Top N (--top)", str(o.top_n) if o.top_n > 0 else "0 (all)", "top"),
            _option_row("Group by email (--by-email)", self._onoff(o.by_email), "email"),
            _option_row("Save plot (--save-plot)", o.save_plot_path or "(auto)", "saveplot"),
        ])

    @on(TabbedContent.TabActivated, "#opts-tabs")
    def _on_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id in OPT_LIST_MAP:
            lst = self.query_one(OPT_LIST_MAP[event.pane.id], ClickOptionList)
            if lst.option_count and lst.highlighted is None:
                lst.highlighted = 0
            lst.focus()

    def action_tab(self, tab_id: str) -> None:
        self.query_one("#opts-tabs", TabbedContent).active = tab_id

    def action_step_tab(self, delta: int) -> None:
        tc = self.query_one("#opts-tabs", TabbedContent)
        idx = OPT_TAB_IDS.index(tc.active) if tc.active in OPT_TAB_IDS else 0
        tc.active = OPT_TAB_IDS[(idx + delta) % len(OPT_TAB_IDS)]

    def action_done(self) -> None:
        self.dismiss((self.opts, self.data_changed))

    @on(Button.Pressed, "#btn-opts-done")
    def _on_done_btn(self) -> None:
        self.action_done()

    @on(Button.Pressed, "#btn-opts-reset")
    def _on_reset_btn(self) -> None:
        self.opts = AnalysisOptions(repo_path=self.opts.repo_path)
        self.data_changed = True
        self._refresh_all()
        self.app.notify("Restored defaults", timeout=2)

    def _edit(self, title: str, prompt: str, value: str, placeholder: str, apply_fn: Callable[[str], None], rerun: bool = True) -> None:
        def _after(res: Optional[str]) -> None:
            if res is not None:
                apply_fn(res)
                if rerun:
                    self.data_changed = True
                self._refresh_all()

        self.app.push_screen(PromptModal(title, prompt, value, placeholder), _after)

    @on(OptionList.OptionSelected)
    def _on_selected(self, event: OptionList.OptionSelected) -> None:
        oid = event.option.id
        o = self.opts
        toggles = {
            "gitignore": "respect_gitignore",
            "smart": "smart_filter",
            "noblame": "no_blame",
            "email": "by_email",
        }
        if oid in toggles:
            attr = toggles[oid]
            setattr(o, attr, not getattr(o, attr))
            self.data_changed = True
            self._refresh_all()
        elif oid == "sort":
            def _after_sort(picked: Optional[str]) -> None:
                if picked is not None and picked in SORT_METRICS:
                    o.sort_by = picked
                    self._refresh_all()

            self.app.push_screen(SelectModal("Sort Metric", SORT_METRICS, o.sort_by), _after_sort)
        elif oid == "branch":
            self._edit("Branch", "Branch or ref (blank = HEAD):", o.branch or "", "main", lambda v: setattr(o, "branch", v.strip() or None))
        elif oid == "since":
            self._edit("Since", "Date or ref (blank = all time):", o.since or "", "2024-01-01", lambda v: setattr(o, "since", v.strip() or None))
        elif oid == "until":
            self._edit("Until", "Date or ref (blank = latest):", o.until or "", "2024-12-31", lambda v: setattr(o, "until", v.strip() or None))
        elif oid == "ignore":
            self._edit("Ignore", "Comma-separated patterns:", ", ".join(o.ignore_patterns), "tests/*, docs/*", lambda v: setattr(o, "ignore_patterns", _split_csv(v)))
        elif oid == "ext":
            cur = ", ".join(sorted(o.allowed_extensions)) if o.allowed_extensions else ""
            self._edit(
                "Extensions", "Comma-separated extensions (blank = all):", cur, ".py, .ts",
                lambda v: setattr(o, "allowed_extensions", {e if e.startswith(".") else f".{e}" for e in _split_csv(v)} or None),
            )
        elif oid == "workers":
            self._edit("Workers", "Parallel git blame threads:", str(o.workers), "16", lambda v: setattr(o, "workers", max(1, int(v.strip())) if v.strip().isdigit() else 16))
        elif oid == "top":
            self._edit("Top N", "Max contributors (0 = all):", str(o.top_n), "0", lambda v: setattr(o, "top_n", int(v.strip()) if v.strip().isdigit() else 0), rerun=False)
        elif oid == "saveplot":
            self._edit("Save Plot", "Output image path (blank = auto):", o.save_plot_path, "chart.png", lambda v: setattr(o, "save_plot_path", v.strip()), rerun=False)


# ---------------------------------------------------------------------------
# Screens
# ---------------------------------------------------------------------------

class HomeScreen(Screen[None]):
    """Framed centered Slant banner + live Repo Preview (left) + Browse Folders (right)."""

    BINDINGS = [
        Binding("tab", "toggle_focus", "Switch pane", show=False),
        Binding("left", "parent_folder", "Parent folder", show=False),
        Binding("right", "open_highlighted", "Browse into folder", show=False),
        Binding("shift+left", "nav_back", "Back", show=False),
        Binding("shift+right", "nav_forward", "Forward", show=False),
        Binding("backspace", "parent_folder", "Parent folder", show=False),
        Binding("tilde", "home_folder", "Home folder", show=False),
        Binding("f", "toggle_find", "Find folder", show=False),
        Binding("o", "open_options", "Default options", show=False),
        Binding("p", "paste_path", "Paste path", show=False),
        Binding("a", "analyze_selected", "Analyze", show=False),
        Binding("escape", "escape_action", "Cancel / Quit", show=False),
    ]

    CSS = """
    HomeScreen { background: transparent; padding: 1 2; }
    #home-frame { background: transparent; border: round ansi_bright_black; padding: 1 2; height: 1fr; }
    #home-banner { width: 100%; content-align: center middle; text-align: center; margin-bottom: 1; height: auto; }
    #home-panes { height: 1fr; min-height: 12; grid-size: 2; grid-gutter: 0 2; }
    HomeScreen.stacked #home-panes { grid-size: 1; grid-gutter: 1 0; }
    #pane-left { background: transparent; height: 1fr; }
    #preview-card {
        background: transparent; border: round ansi_bright_black;
        padding: 1 2; height: 1fr; min-height: 6; margin-bottom: 1;
    }
    #preview-card.is-repo { border: round ansi_green; }
    #preview-name { text-style: bold; }
    #preview-path { color: ansi_bright_black; margin-bottom: 1; }
    #preview-meta { height: auto; }
    #home-btn-grid { grid-size: 2; grid-gutter: 0 1; height: auto; }
    #home-btn-grid Button { width: 100%; margin: 0; }
    #opts-strip { color: ansi_bright_black; text-align: center; margin-top: 1; height: auto; }
    #pane-right { background: transparent; border: round ansi_bright_black; padding: 0 1; height: 1fr; }
    #pane-right:focus-within { border: round ansi_cyan; }
    #browser-bar { height: 1; margin: 0 0 1 0; align-vertical: middle; }
    #browser-path { width: 1fr; color: ansi_bright_black; }
    .nav-chip { width: auto; height: 1; margin-left: 1; color: ansi_cyan; }
    .nav-chip:hover { text-style: bold underline; }
    #jump-input { background: transparent; border: round ansi_cyan; height: 3; margin: 0; display: none; }
    #jump-input.visible { display: block; }
    #folder-list { background: transparent; border: none; height: 1fr; }
    #folder-list > .option-list--separator { color: ansi_bright_black; }
    #home-footer { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def __init__(self, options: AnalysisOptions):
        super().__init__()
        self.options = options
        base = os.path.expanduser(options.repo_path or ".")
        self.browse_dir = Path(base if os.path.isdir(base) else ".").resolve()
        self.at_drives = False
        self._jump_query = ""
        self._info_cache: Dict[str, Tuple[bool, str, str]] = {}
        self._back_stack: List[Optional[Path]] = []
        self._forward_stack: List[Optional[Path]] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="home-frame"):
            yield Static(_build_logo(80), id="home-banner")
            with Grid(id="home-panes"):
                with Vertical(id="pane-left"):
                    with Vertical(id="preview-card") as pc:
                        pc.border_title = " Selected Folder "
                        yield Static("", id="preview-name")
                        yield Static("", id="preview-path")
                        yield Static("", id="preview-meta")
                    with Grid(id="home-btn-grid"):
                        yield Button(Text.assemble(("Analyze ", "bold"), ("[a]", "dim")), id="btn-analyze", classes="primary-btn")
                        yield Button(Text.assemble("Paste Path ", ("[p]", "dim")), id="btn-paste")
                        yield Button(Text.assemble("Options ", ("[o]", "dim")), id="btn-options")
                        yield Button(Text.assemble("Quit ", ("[Ctrl+Q]", "dim")), id="btn-quit", classes="danger-btn")
                    yield Static("", id="opts-strip")
                with Vertical(id="pane-right") as right_box:
                    right_box.border_title = " Browse Folders "
                    with Horizontal(id="browser-bar"):
                        yield Static("", id="browser-path")
                        yield Static("~ Home", id="chip-home", classes="nav-chip")
                    yield Input(placeholder="Find folder… (Enter open · Esc cancel)", id="jump-input")
                    yield ClickOptionList(id="folder-list")
            yield Static(
                "↑/↓ move  ·  ← up  ·  → browse  ·  f find  ·  Enter analyze/open",
                id="home-footer",
            )

    def on_mount(self) -> None:
        self._apply_layout(self.size.width)
        self._refresh_folders()
        self._refresh_opts_strip()
        self.query_one("#folder-list", ClickOptionList).focus()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_layout(event.size.width)

    def _apply_layout(self, width: int) -> None:
        inner_w = max(40, width - 10)
        self.set_class(width < 84, "stacked")
        self.query_one("#home-banner", Static).update(_build_logo(inner_w))
        self._update_folder_title(inner_w)

    def _update_folder_title(self, width: int) -> None:
        if self.at_drives:
            self.query_one("#browser-path", Static).update("Connected Drives")
            return
        pane_w = width if width < 74 else width // 2
        max_dir = max(14, pane_w - 22)
        short = str(self.browse_dir)
        if len(short) > max_dir:
            short = "…" + short[-(max_dir - 1):]
        self.query_one("#browser-path", Static).update(short)

    def _get_repo_preview(self, folder: Path) -> Tuple[bool, str, str]:
        key = str(folder)
        if key not in self._info_cache:
            if _safe_is_git_repo(key):
                root = Path(get_git_root(key)).resolve()
                branch = get_current_branch(key)
                h, msg, _, _ = get_head_commit_info(key)
                if root == folder.resolve():
                    detail = f"[green]● Git repository[/]  [cyan]{branch}[/]"
                else:
                    detail = f"[green]● Inside repo:[/] [bold]{root.name}[/]  [cyan]{branch}[/]\n[dim]Analyzes whole repo at {root}[/]"
                if h:
                    detail += f"\n[dim]Latest:[/] {h} {msg[:40] + ('…' if len(msg) > 40 else '')}"
                self._info_cache[key] = (True, detail, key)
            else:
                self._info_cache[key] = (False, "[dim]Folder — click again or press Enter to browse inside[/]", key)
        return self._info_cache[key]

    def _update_preview(self, target: Path) -> None:
        is_repo, detail, path_str = self._get_repo_preview(target)
        self.query_one("#preview-card", Vertical).set_class(is_repo, "is-repo")
        self.query_one("#preview-name", Static).update(f"{'● ' if is_repo else '▸ '}{target.name or str(target)}")
        self.query_one("#preview-path", Static).update(path_str)
        self.query_one("#preview-meta", Static).update(detail)
        self.query_one("#btn-analyze", Button).disabled = not is_repo

    def _refresh_opts_strip(self) -> None:
        n = _active_option_count(self.options)
        self.query_one("#btn-options", Button).label = Text.assemble(f"Options ({n}) " if n else "Options ", ("[o]", "dim"))
        self.query_one("#opts-strip", Static).update(_options_summary_line(self.options))

    def _refresh_folders(self) -> None:
        fl = self.query_one("#folder-list", ClickOptionList)
        prev = fl.highlighted if fl.highlighted is not None else 0
        fl.clear_options()
        query = self._jump_query.strip()

        if self.at_drives:
            drives = _list_connected_drives()
            if query:
                scored = [(sc, d) for d in drives if (sc := _fuzzy_score(query, str(d))) is not None]
                drives = [d for _, d in sorted(scored, key=lambda x: (x[0], str(x[1]).lower()))]
            fl.add_options([Option(Text(f"▪  {d}"), id=f"cd:{d}") for d in drives])
        else:
            raw = _list_folder_entries(self.browse_dir)
            if query:
                matches = []
                for entry in raw:
                    if entry is None or entry[1] in ("up", "open"):
                        continue
                    label, kind, payload = entry
                    name = Path(payload.split(":", 1)[1]).name
                    sc = _fuzzy_score(query, name)
                    if sc is not None:
                        matches.append((sc, label, kind, payload))
                matches.sort(key=lambda x: (x[0], x[1].lower()))
                fl.add_options([Option(Text(lbl, style=_entry_style(k)), id=p) for _, lbl, k, p in matches])
            else:
                for entry in raw:
                    if entry is None:
                        fl.add_option(None)
                    else:
                        lbl, k, p = entry
                        fl.add_option(Option(Text(lbl, style=_entry_style(k)), id=p))

        if fl.option_count:
            fl.highlighted = 0 if query else min(prev, fl.option_count - 1)
        self._update_folder_title(self.size.width)

        if self.at_drives:
            self.query_one("#preview-card", Vertical).remove_class("is-repo")
            self.query_one("#preview-name", Static).update("▪ Connected Drives")
            self.query_one("#preview-path", Static).update("Select a drive to browse")
            self.query_one("#preview-meta", Static).update("[dim]Click again or press Enter to open a drive[/]")
            self.query_one("#btn-analyze", Button).disabled = True
        else:
            self._update_preview(self.browse_dir)

    def _save_location(self) -> None:
        self.app.last_browse_dir = self.browse_dir  # type: ignore[attr-defined]
        self.app.last_at_drives = self.at_drives  # type: ignore[attr-defined]

    def _activate_payload(self, payload: str) -> None:
        if payload == "drives":
            self._navigate_to(None)
        elif payload.startswith("cd:"):
            self._navigate_to(Path(payload[3:]))
        elif payload.startswith(("select:", "repo:")):
            self._save_location()
            self.app.open_stats(_clone_options(self.options, repo_path=payload.split(":", 1)[1]))  # type: ignore[attr-defined]

    def _current_location(self) -> Optional[Path]:
        return None if self.at_drives else self.browse_dir

    def _navigate_to(self, target: Optional[Path], record_history: bool = True) -> None:
        if target is None:
            if self.at_drives:
                return
            if record_history:
                self._back_stack.append(self.browse_dir)
                self._forward_stack.clear()
            self.at_drives = True
        else:
            resolved = target.resolve()
            if (not self.at_drives and resolved == self.browse_dir) or not resolved.is_dir():
                return
            if record_history:
                self._back_stack.append(self._current_location())
                self._forward_stack.clear()
            self.at_drives = False
            self.browse_dir = resolved
        self._save_location()
        self._refresh_folders()
        fl = self.query_one("#folder-list", ClickOptionList)
        if fl.option_count:
            fl.highlighted = 0

    def _close_find(self) -> None:
        inp = self.query_one("#jump-input", Input)
        if self._jump_query or inp.has_class("visible"):
            self._jump_query = ""
            inp.value = ""
            inp.remove_class("visible")
            self._refresh_folders()
            self.query_one("#folder-list", ClickOptionList).focus()

    def _highlighted_target(self) -> Path:
        fl = self.query_one("#folder-list", ClickOptionList)
        if fl.highlighted is not None and fl.highlighted < fl.option_count:
            payload = fl.get_option_at_index(fl.highlighted).id or ""
            if payload.startswith(("cd:", "repo:", "select:")):
                return Path(payload.split(":", 1)[1])
        return self.browse_dir

    # --- Actions ---

    def action_toggle_find(self) -> None:
        inp = self.query_one("#jump-input", Input)
        if inp.has_class("visible"):
            self._close_find()
        else:
            inp.add_class("visible")
            inp.focus()

    def action_parent_folder(self) -> None:
        if self.at_drives:
            return
        parent = self.browse_dir.parent
        if parent != self.browse_dir:
            self._navigate_to(parent)
        elif os.name == "nt":
            self._navigate_to(None)

    def action_open_highlighted(self) -> None:
        fl = self.query_one("#folder-list", ClickOptionList)
        if not (fl.has_focus and fl.highlighted is not None and fl.highlighted < fl.option_count):
            return
        opt = fl.get_option_at_index(fl.highlighted)
        payload = opt.id or ""
        prompt = opt.prompt.plain if hasattr(opt.prompt, "plain") else str(opt.prompt)
        # Right arrow only dives into folders/drives — never triggers Analyze or "↑ ..".
        if prompt.startswith("↑") or payload == "drives" or payload.startswith("select:"):
            return
        if payload.startswith(("repo:", "cd:")):
            self._navigate_to(Path(payload.split(":", 1)[1]))

    def action_nav_back(self) -> None:
        if self._back_stack:
            target = self._back_stack.pop()
            self._forward_stack.append(self._current_location())
            self._navigate_to(target, record_history=False)

    def action_nav_forward(self) -> None:
        if self._forward_stack:
            target = self._forward_stack.pop()
            self._back_stack.append(self._current_location())
            self._navigate_to(target, record_history=False)

    def action_home_folder(self) -> None:
        self._navigate_to(Path.home())

    def action_toggle_focus(self) -> None:
        fl = self.query_one("#folder-list", ClickOptionList)
        if fl.has_focus:
            target = "#btn-paste" if self.query_one("#btn-analyze", Button).disabled else "#btn-analyze"
            self.query_one(target, Button).focus()
        else:
            fl.focus()

    def action_analyze_selected(self) -> None:
        target = self._highlighted_target()
        if not _safe_is_git_repo(str(target)):
            target = self.browse_dir
        if not _safe_is_git_repo(str(target)):
            self.app.notify("Select a Git repository first.", severity="warning")
            return
        self._save_location()
        root = Path(get_git_root(str(target))).resolve()
        self.app.open_stats(_clone_options(self.options, repo_path=str(root)))  # type: ignore[attr-defined]

    def action_paste_path(self) -> None:
        def _validate(raw: str) -> Optional[str]:
            cleaned = raw.strip()
            if not cleaned:
                return "Enter a folder path"
            if not Path(os.path.expanduser(cleaned)).is_dir():
                return "Folder not found"
            return None

        def _after(raw: Optional[str]) -> None:
            if not raw or not raw.strip():
                return
            candidate = Path(os.path.expanduser(raw.strip())).resolve()
            if _safe_is_git_repo(str(candidate)):
                self.browse_dir = candidate
                self._save_location()
                root = Path(get_git_root(str(candidate))).resolve()
                self.app.open_stats(_clone_options(self.options, repo_path=str(root)))  # type: ignore[attr-defined]
            elif candidate.is_dir():
                self._navigate_to(candidate)
                self.query_one("#folder-list", ClickOptionList).focus()

        self.app.push_screen(PromptModal("Open Repository", "Folder path:", "", "C:/path/to/repo", validator=_validate), _after)

    def action_open_options(self) -> None:
        def _after(result: Optional[Tuple[AnalysisOptions, bool]]) -> None:
            if result is None:
                return
            new_opts, _ = result
            updated = _clone_options(new_opts, repo_path=self.options.repo_path)
            if updated == self.options:
                return
            self.options = updated
            self.app.global_options = _clone_options(updated)  # type: ignore[attr-defined]
            self.app.options = self.app.global_options  # type: ignore[attr-defined]
            try:
                save_global_options(self.app.global_options)  # type: ignore[attr-defined]
                self.app.notify("Default options saved", timeout=2)
            except Exception as exc:
                self.app.notify(f"Could not save options: {exc}", severity="error")
            self._refresh_opts_strip()

        self.app.push_screen(OptionsScreen(self.options, is_global=True), _after)

    def action_escape_action(self) -> None:
        if self.query_one("#jump-input", Input).has_class("visible"):
            self._close_find()
            return
        self.app.push_screen(QuitModal(), lambda ok: self.app.exit() if ok else None)

    # --- Events ---

    @on(Input.Changed, "#jump-input")
    def _on_find_changed(self, event: Input.Changed) -> None:
        had_query = bool(self._jump_query)
        self._jump_query = event.value
        if had_query and not event.value:
            self._close_find()
            return
        self._refresh_folders()

    @on(Input.Submitted, "#jump-input")
    def _on_find_submitted(self) -> None:
        fl = self.query_one("#folder-list", ClickOptionList)
        if fl.option_count == 0:
            self.app.notify("No matching folders.", severity="warning", timeout=2)
            return
        payload = fl.get_option_at_index(fl.highlighted or 0).id or ""
        self._close_find()
        self._activate_payload(payload)

    @on(OptionList.OptionHighlighted, "#folder-list")
    def _on_folder_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        payload = event.option.id or ""
        prompt = event.option.prompt.plain if hasattr(event.option.prompt, "plain") else str(event.option.prompt)
        if prompt.startswith("↑") or payload.startswith("select:"):
            self._update_preview(self.browse_dir)
        elif payload.startswith(("cd:", "repo:")):
            self._update_preview(Path(payload.split(":", 1)[1]))

    @on(OptionList.OptionSelected, "#folder-list")
    def _on_folder_selected(self, event: OptionList.OptionSelected) -> None:
        self._activate_payload(event.option.id or "")

    @on(events.Click, "#chip-home")
    def _click_home(self) -> None:
        self.action_home_folder()

    @on(Button.Pressed, "#btn-analyze")
    def _btn_analyze(self) -> None:
        self.action_analyze_selected()

    @on(Button.Pressed, "#btn-paste")
    def _btn_paste(self) -> None:
        self.action_paste_path()

    @on(Button.Pressed, "#btn-options")
    def _btn_options(self) -> None:
        self.action_open_options()

    @on(Button.Pressed, "#btn-quit")
    def _btn_quit(self) -> None:
        self.action_escape_action()


class StatsScreen(Screen[None]):
    """Rounded-card Rich report with foreground scroll fade and grouped action boxes."""

    BINDINGS = [
        Binding("o", "cycle_sort", "Sort", show=False, priority=True),
        Binding("r", "refresh", "Refresh", show=False, priority=True),
        Binding("p", "open_plot", "Plot", show=False, priority=True),
        Binding("s", "save_plot", "Save PNG", show=False, priority=True),
        Binding("j", "export_json", "JSON", show=False, priority=True),
        Binding("f", "open_options", "Options", show=False, priority=True),
        Binding("m", "go_home", "Home", show=False, priority=True),
        Binding("escape", "go_home", "Home", show=False, priority=True),
        Binding("backspace", "go_home", "Home", show=False, priority=True),
    ]

    CSS = """
    StatsScreen { background: transparent; }
    #stats-frame {
        height: 1fr; margin: 0 1; border: round ansi_bright_black;
        border-subtitle-color: ansi_cyan; border-subtitle-align: center;
        background: transparent;
    }
    #stats-frame.can-up { border-top: round ansi_cyan; }
    #stats-frame.can-down { border-bottom: round ansi_cyan; }
    #stats-scroll { height: 1fr; padding: 0 1; border: none; background: transparent; }
    #progress-wrap { height: auto; padding: 1 2; display: none; }
    #progress-wrap.loading { display: block; }
    #progress-label { color: ansi_cyan; text-style: bold; }
    #analyze-progress { width: 100%; }
    #report-view { height: auto; padding-right: 1; background: transparent; }
    #error-view {
        height: auto; color: ansi_red; border: round ansi_red;
        padding: 0 2; margin: 1 0; display: none;
    }
    #error-view.visible { display: block; }
    #action-groups { height: auto; grid-size: 3; grid-gutter: 0 1; padding: 0 1; background: transparent; }
    StatsScreen.stacked #action-groups { grid-size: 1; }
    .action-box { height: auto; background: transparent; padding: 0 1; align: center middle; }
    #box-view { border: round ansi_blue; }
    #box-export { border: round ansi_green; }
    #box-nav { border: round ansi_magenta; }
    .act-chip { width: auto; height: 1; margin: 0 1; }
    .act-chip:hover { text-style: bold underline; }
    """

    def __init__(self, options: AnalysisOptions):
        super().__init__()
        self.options = options
        self.summary: Optional[RepoSummary] = None

    def compose(self) -> ComposeResult:
        with Vertical(id="stats-frame"):
            with IndicatorScroll(id="stats-scroll"):
                with Vertical(id="progress-wrap"):
                    yield Label("Scanning repository…", id="progress-label")
                    yield ProgressBar(total=100, show_eta=False, id="analyze-progress")
                yield Static("", id="error-view")
                yield FadingReport("", id="report-view")

        with Grid(id="action-groups"):
            with Horizontal(id="box-view", classes="action-box") as bv:
                bv.border_title = " View "
                yield Static(Text.assemble(("[o]", "bold blue"), f" Sort ({self.options.sort_by})"), id="act-sort", classes="act-chip")
                yield Static(Text.assemble(("[r]", "bold blue"), " Refresh"), id="act-refresh", classes="act-chip")
            with Horizontal(id="box-export", classes="action-box") as be:
                be.border_title = " Export "
                yield Static(Text.assemble(("[p]", "bold green"), " Plot"), id="act-plot", classes="act-chip")
                yield Static(Text.assemble(("[s]", "bold green"), " Save PNG"), id="act-save", classes="act-chip")
                yield Static(Text.assemble(("[j]", "bold green"), " JSON"), id="act-json", classes="act-chip")
            with Horizontal(id="box-nav", classes="action-box") as bn:
                bn.border_title = " Navigate "
                yield Static(Text.assemble(("[f]", "bold magenta"), " Options"), id="act-options", classes="act-chip")
                yield Static(Text.assemble(("[m]", "bold magenta"), " Home"), id="act-home", classes="act-chip")
                yield Static(Text.assemble(("[Ctrl+Q]", "bold magenta"), " Quit"), id="act-quit", classes="act-chip")

    def on_mount(self) -> None:
        self._apply_layout(self.size.width)
        self._update_sort_label()
        self.query_one("#stats-scroll", VerticalScroll).focus()
        self.start_analysis()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_layout(event.size.width)
        if self.summary is not None:
            self._render_report(event.size.width)

    def _apply_layout(self, width: int) -> None:
        self.set_class(width < 114, "stacked")

    def _update_sort_label(self) -> None:
        self.query_one("#act-sort", Static).update(
            Text.assemble(("[o]", "bold blue"), f" Sort ({self.options.sort_by})")
        )

    def _render_report(self, width: Optional[int] = None) -> None:
        if self.summary is None:
            return
        # Account for frame margin (2), border (2), scroll padding (2), pad-right (1), slim scrollbar (1).
        w = max(40, (width if width is not None else self.size.width) - 8)
        report = build_report(
            self.summary,
            filter_desc=_format_filters(self.options),
            sort_by=self.options.sort_by,
            top_n=self.options.top_n if self.options.top_n > 0 else None,
            width=w,
        )
        self.query_one("#report-view", FadingReport).update(report)
        self.call_after_refresh(self.query_one("#stats-scroll", IndicatorScroll).sync_indicators)

    @work(thread=True, exclusive=True, group="analyze")
    def start_analysis(self) -> None:
        worker = get_current_worker()
        opts = self.options

        def _show_loading() -> None:
            self.query_one("#error-view", Static).remove_class("visible")
            self.query_one("#progress-wrap").add_class("loading")
            self.query_one("#progress-label", Label).update("Scanning commit history…")
            self.query_one("#analyze-progress", ProgressBar).update(total=None, progress=0)

        self.app.call_from_thread(_show_loading)

        def on_progress(completed: int, total: int, current_file: str) -> None:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._update_progress, completed, total, os.path.basename(current_file))

        try:
            summary = analyze_repository(
                repo_path=opts.repo_path,
                branch=opts.branch,
                since=opts.since,
                until=opts.until,
                by_email=opts.by_email,
                no_blame=opts.no_blame,
                smart_filter=opts.smart_filter,
                allowed_extensions=opts.allowed_extensions,
                custom_ignore_patterns=opts.ignore_patterns,
                respect_gitignore=opts.respect_gitignore,
                blame_progress_callback=on_progress if not opts.no_blame else None,
                max_workers=opts.workers,
            )
        except Exception as exc:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._show_error, str(exc))
            return

        if not worker.is_cancelled:
            self.app.call_from_thread(self._apply_summary, summary)

    def _update_progress(self, completed: int, total: int, filename: str) -> None:
        self.query_one("#progress-label", Label).update(f"Analyzing code ownership… ({completed}/{total}) [dim]{filename}[/]")
        self.query_one("#analyze-progress", ProgressBar).update(total=max(1, total), progress=completed)

    def _show_error(self, message: str) -> None:
        self.query_one("#progress-wrap").remove_class("loading")
        err = self.query_one("#error-view", Static)
        err.update(f"Error: {message}")
        err.add_class("visible")
        self.app.notify(message, severity="error", timeout=6)

    def _apply_summary(self, summary: RepoSummary) -> None:
        self.summary = summary
        self.query_one("#progress-wrap").remove_class("loading")
        self._render_report()

    # --- Actions & clicks ---

    def action_cycle_sort(self) -> None:
        self.options.sort_by = SORT_METRICS[(SORT_METRICS.index(self.options.sort_by) + 1) % len(SORT_METRICS)]
        self._update_sort_label()
        self._render_report()
        self.app.notify(f"Sorted by {self.options.sort_by}", timeout=2)

    def action_refresh(self) -> None:
        self.start_analysis()
        self.app.notify("Refreshing…", timeout=2)

    def action_open_options(self) -> None:
        def _after(result: Optional[Tuple[AnalysisOptions, bool]]) -> None:
            if result is None:
                return
            self.options, changed = result
            self._update_sort_label()
            self.start_analysis() if changed else self._render_report()

        self.app.push_screen(OptionsScreen(self.options, is_global=False), _after)

    def action_go_home(self) -> None:
        self.app.show_home()  # type: ignore[attr-defined]

    def action_open_plot(self) -> None:
        try:
            _run_detached_cli(self.options, ["--plot"])
            self.app.notify("Opening Matplotlib chart window…")
        except Exception as exc:
            self.app.notify(f"Plot failed: {exc}", severity="error")

    def action_save_plot(self) -> None:
        name = self.summary.repo_name if self.summary else Path(self.options.repo_path).name
        out = self.options.save_plot_path or os.path.join(os.getcwd(), f"gitanalyzer_{name}.png")
        try:
            _run_detached_cli(self.options, ["--save-plot", out])
            self.app.notify(f"Saving chart → {out}")
        except Exception as exc:
            self.app.notify(f"Save failed: {exc}", severity="error")

    def action_export_json(self) -> None:
        if not self.summary:
            self.app.notify("No analysis data yet.", severity="warning")
            return
        from .cli import repo_summary_to_dict

        out = os.path.join(os.getcwd(), f"gitanalyzer_{self.summary.repo_name}.json")
        try:
            with open(out, "w", encoding="utf-8") as f:
                json.dump(repo_summary_to_dict(self.summary), f, indent=2)
            self.app.notify(f"Exported JSON → {out}")
        except Exception as exc:
            self.app.notify(f"Export failed: {exc}", severity="error")

    @on(events.Click, "#act-sort")
    def _click_sort(self) -> None:
        self.action_cycle_sort()

    @on(events.Click, "#act-refresh")
    def _click_refresh(self) -> None:
        self.action_refresh()

    @on(events.Click, "#act-plot")
    def _click_plot(self) -> None:
        self.action_open_plot()

    @on(events.Click, "#act-save")
    def _click_save(self) -> None:
        self.action_save_plot()

    @on(events.Click, "#act-json")
    def _click_json(self) -> None:
        self.action_export_json()

    @on(events.Click, "#act-options")
    def _click_options(self) -> None:
        self.action_open_options()

    @on(events.Click, "#act-home")
    def _click_home(self) -> None:
        self.action_go_home()

    @on(events.Click, "#act-quit")
    def _click_quit(self) -> None:
        self.app.exit()


# ---------------------------------------------------------------------------
# App entrypoint
# ---------------------------------------------------------------------------

class GitAnalyzerApp(App):
    """Terminal-native Textual TUI preserving live reflow, copy, and double Ctrl+Q quit."""

    TITLE = "GitAnalyzer"

    BINDINGS = [
        Binding("ctrl+c", "confirm_quit('ctrl+c')", "Copy", show=False, priority=True),
        Binding("ctrl+q", "confirm_quit('ctrl+q')", "Quit", show=False, priority=True),
    ]

    CSS = """
    Screen { background: transparent; }

    /* Sleek 1-col scrollbar with subtle full-height rail */
    * {
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
        scrollbar-color: ansi_bright_black;
        scrollbar-color-hover: ansi_cyan;
        scrollbar-color-active: ansi_bright_cyan;
        scrollbar-background: ansi_black;
        scrollbar-background-hover: ansi_black;
        scrollbar-background-active: ansi_black;
        scrollbar-corner-color: transparent;
    }

    /* Clean transparent rounded buttons */
    Button {
        background: transparent; border: round ansi_bright_black;
        color: ansi_white; height: 3; min-width: 10; padding: 0 2; text-style: none;
    }
    Button:hover { background: transparent; border: round ansi_cyan; color: ansi_cyan; }
    Button:focus { background: transparent; border: round ansi_bright_cyan; color: ansi_bright_cyan; text-style: bold; }
    Button.primary-btn { background: transparent; border: round ansi_blue; color: ansi_bright_white; text-style: bold; }
    Button.primary-btn:hover { background: transparent; border: round ansi_cyan; color: ansi_cyan; }
    Button.primary-btn:focus { background: transparent; border: round ansi_bright_cyan; color: ansi_bright_cyan; text-style: bold; }
    Button.danger-btn:hover, Button.danger-btn:focus { background: transparent; border: round ansi_red; color: ansi_red; }
    Button:disabled { background: transparent; border: round ansi_bright_black; color: ansi_bright_black; text-style: dim; }

    /* High-contrast selection bar */
    OptionList > .option-list--option-highlighted,
    OptionList:focus > .option-list--option-highlighted {
        background: ansi_blue; color: ansi_bright_white; text-style: bold;
    }
    """

    def __init__(
        self,
        options: Optional[AnalysisOptions] = None,
        show_home: bool = False,
        global_options: Optional[AnalysisOptions] = None,
    ):
        super().__init__(ansi_color=True)
        loaded = global_options if global_options is not None else load_global_options(options.repo_path if options else ".")
        self.global_options = _clone_options(loaded)
        self.options = self.global_options
        self._initial_session_options = _clone_options(options) if options is not None else _clone_options(self.global_options)
        self.start_at_home = show_home
        self.theme = "ansi-dark"
        self._last_quit_press = 0.0
        base = os.path.expanduser(self._initial_session_options.repo_path or ".")
        self.last_browse_dir: Path = Path(base if os.path.isdir(base) else ".").resolve()
        self.last_at_drives: bool = False

    def _make_home(self) -> HomeScreen:
        home = HomeScreen(_clone_options(self.global_options))
        if self.last_at_drives:
            home.at_drives = True
        elif self.last_browse_dir.is_dir():
            home.browse_dir = self.last_browse_dir
        return home

    def on_mount(self) -> None:
        if self.start_at_home:
            self.push_screen(self._make_home())
        else:
            self.push_screen(StatsScreen(_clone_options(self._initial_session_options)))

    def action_confirm_quit(self, key: str = "ctrl+q") -> None:
        if key == "ctrl+c":
            selected = self.screen.get_selected_text()
            if selected:
                self.copy_to_clipboard(selected)
            else:
                self.notify("Press Ctrl+Q twice to quit", title="GitAnalyzer", timeout=_QUIT_CONFIRM_WINDOW)
            return
        if isinstance(self.screen, QuitModal):
            self.exit()
            return
        now = time.monotonic()
        if (now - self._last_quit_press) <= _QUIT_CONFIRM_WINDOW:
            self.exit()
            return
        self._last_quit_press = now
        self.notify("Press Ctrl+Q again to quit", title="GitAnalyzer", timeout=_QUIT_CONFIRM_WINDOW)

    def show_home(self) -> None:
        self.switch_screen(self._make_home())

    def open_stats(self, options: AnalysisOptions) -> None:
        self.switch_screen(StatsScreen(_clone_options(options)))


def run_tui(
    options: Optional[AnalysisOptions] = None,
    show_home: bool = False,
    global_options: Optional[AnalysisOptions] = None,
) -> None:
    """Launch the GitAnalyzer interactive TUI."""
    GitAnalyzerApp(options=options, show_home=show_home, global_options=global_options).run()
