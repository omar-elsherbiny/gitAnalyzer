"""
Interactive terminal UI for GitAnalyzer built with Textual and Rich.

- Inherits the terminal's native ANSI colors and transparent background.
- Reflows cleanly across terminal sizes (Home bento grid, Options modal, Stats report).
- Keeps persistent Default Options (~/.config/gitanalyzer/config.json) separate from
  per-run Analysis Options on the Stats screen.
- Ctrl+Q twice quits; Ctrl+C copies selected text and never quits.
"""

import json
import os
from pathlib import Path
import time
from typing import Dict, List, Optional, Set, Tuple

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Input, Label, OptionList, ProgressBar, Static
from textual.widgets.option_list import Option
from textual.worker import get_current_worker

from .cli_formatter import build_report
from .git_engine import analyze_repository, get_git_root
from .models import RepoSummary
from .tui_helpers import (
    DOUBLE_PRESS_WINDOW_SECONDS,
    SORT_METRICS,
    AnalysisOptions,
    build_banner_logo,
    clone_options,
    discover_git_repos,
    fetch_folder_snapshot,
    fetch_repo_snapshot,
    find_git_root_fast,
    format_folder_entry_text,
    fuzzy_query_score,
    fuzzy_score,
    get_default_save_dir,
    is_valid_git_repo,
    launch_detached_cli,
    list_connected_drives,
    list_folder_entries,
    load_global_options,
    read_branch_fast,
    save_global_options,
)
from .tui_modals import (
    ClickOptionList,
    FadingReport,
    IndicatorScroll,
    OptionsScreen,
    PromptModal,
    QuitModal,
    SelectModal,
)

# Public re-exports kept for cli.py and tests.
__all__ = [
    "AnalysisOptions",
    "ClickOptionList",
    "GitAnalyzerApp",
    "HomeScreen",
    "OptionsScreen",
    "PromptModal",
    "QuitModal",
    "SelectModal",
    "StatsScreen",
    "clone_options",
    "load_global_options",
    "run_tui",
    "save_global_options",
]


# ---------------------------------------------------------------------------
# Home Screen
# ---------------------------------------------------------------------------

class HomeScreen(Screen[None]):
    """Centered logo banner + bento layout: live folder preview & buttons (left), browser (right)."""

    BINDINGS = [
        Binding("tab", "cycle_focus(1)", "Next control", show=False),
        Binding("shift+tab", "cycle_focus(-1)", "Previous control", show=False),
        Binding("left", "parent_folder", "Parent folder", show=False),
        Binding("right", "browse_highlighted", "Browse into folder", show=False),
        Binding("shift+left", "nav_back", "Back", show=False),
        Binding("shift+right", "nav_forward", "Forward", show=False),
        Binding("backspace", "backspace_key", "Parent folder", show=False),
        Binding("tilde", "home_folder", "Home folder", show=False),
        Binding("f,F", "open_find", "Find repo or folder", show=False),
        Binding("ctrl+f", "toggle_find", "Toggle find", show=False, priority=True),
        Binding("o,O", "open_options", "Default options", show=False),
        Binding("p,P", "paste_path", "Paste path", show=False),
        Binding("a,A", "analyze_selected", "Analyze", show=False),
        Binding("escape", "escape_action", "Cancel / Quit", show=False),
    ]

    CSS = """
    HomeScreen { background: transparent; padding: 1 2; }
    #home-frame { background: transparent; border: round ansi_bright_black; padding: 0 2 1 2; height: 1fr; }
    #home-banner { width: 100%; content-align: center middle; text-align: center; margin-bottom: 1; height: auto; }
    #home-panes { height: 1fr; min-height: 15; grid-size: 2; grid-gutter: 0 1; }
    HomeScreen.stacked #home-panes { grid-size: 1; grid-gutter: 1 0; }
    #pane-left { background: transparent; height: 1fr; }
    #preview-card {
        background: transparent; border: round ansi_bright_black;
        padding: 1 2; height: 1fr; min-height: 6; margin: 0;
    }
    #preview-card.is-repo { border: round ansi_green; }
    #preview-name { text-style: bold; }
    #preview-path { color: ansi_bright_black; margin-bottom: 1; }
    #preview-meta { height: auto; }
    #preview-extra { height: auto; margin-top: 1; display: none; }
    #preview-extra.visible { display: block; }
    #home-btn-grid { grid-size: 2; grid-gutter: 0 1; height: 6; margin: 0; }
    #home-btn-grid Button { width: 100%; margin: 0; }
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
        initial_path = os.path.expanduser(options.repo_path or ".")
        self.browse_dir = Path(initial_path if os.path.isdir(initial_path) else ".").resolve()
        self.at_drives = False

        self._find_query = ""
        self._block_backspace_until = 0.0
        self._preview_cache: Dict[str, Dict[str, object]] = {}
        self._repo_scan_cache: Dict[str, List[Path]] = {}
        self._preview_target: Optional[Path] = None
        self._preview_debounce_timer = None
        self._back_history: List[Optional[Path]] = []
        self._forward_history: List[Optional[Path]] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="home-frame"):
            yield Static(build_banner_logo(80), id="home-banner")
            with Grid(id="home-panes"):
                with Vertical(id="pane-left"):
                    with Vertical(id="preview-card") as preview_card:
                        preview_card.border_title = "Selected Folder"
                        yield Static("", id="preview-name")
                        yield Static("", id="preview-path")
                        yield Static("", id="preview-meta")
                        yield Static("", id="preview-extra")
                    with Grid(id="home-btn-grid"):
                        yield Button(Text.assemble(("Analyze ", "bold"), ("[a]", "dim")), id="btn-analyze", classes="primary-btn")
                        yield Button(Text.assemble("Paste Path ", ("[p]", "dim")), id="btn-paste")
                        yield Button(Text.assemble("Options ", ("[o]", "dim")), id="btn-options")
                        yield Button(Text.assemble("Quit ", ("[Ctrl+Q]", "dim")), id="btn-quit", classes="danger-btn")
                with Vertical(id="pane-right") as browser_pane:
                    browser_pane.border_title = "Browse Folders"
                    with Horizontal(id="browser-bar"):
                        yield Static("", id="browser-path")
                        yield Static("~ Home", id="chip-home", classes="nav-chip")
                    yield Input(
                        placeholder="Find Git repo or folder… (Enter open · Esc cancel)",
                        select_on_focus=False,
                        id="jump-input",
                    )
                    yield ClickOptionList(id="folder-list")
            yield Static(
                "↑/↓ move  ·  ← up  ·  → browse  ·  f find  ·  Enter analyze/open",
                id="home-footer",
            )

    def on_mount(self) -> None:
        self._apply_responsive_layout(self.size.width)
        self._refresh_folders()
        self.call_after_refresh(self._render_preview_extra)
        self.query_one("#folder-list", ClickOptionList).focus()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_responsive_layout(event.size.width)
        self.call_after_refresh(self._render_preview_extra)

    # --- Layout & Preview Card ---

    def _apply_responsive_layout(self, width: int) -> None:
        inner_width = max(40, width - 10)
        self.set_class(width < 84, "stacked")
        self.query_one("#home-banner", Static).update(build_banner_logo(inner_width))
        self._update_browser_header(inner_width)

    def _update_browser_header(self, width: int) -> None:
        if self.at_drives:
            self.query_one("#browser-path", Static).update("Connected Drives")
            return
        pane_width = width if width < 74 else width // 2
        max_chars = max(14, pane_width - 22)
        path_text = str(self.browse_dir)
        if len(path_text) > max_chars:
            path_text = "…" + path_text[-(max_chars - 1):]
        self.query_one("#browser-path", Static).update(path_text)

    @staticmethod
    def _build_repo_meta_text(
        target: Path,
        repo_root: Path,
        branch: str,
        latest_commit: Optional[Tuple[str, str]] = None,
    ) -> Text:
        meta = Text()
        if repo_root == target.resolve():
            meta.append("● Git repository", style="green")
            meta.append("  ")
            meta.append(branch, style="cyan")
        else:
            meta.append("● Inside repo: ", style="green")
            meta.append(repo_root.name, style="bold")
            meta.append("  ")
            meta.append(branch, style="cyan")
            meta.append(f"\nAnalyzes whole repo at {repo_root}", style="dim")

        if latest_commit:
            commit_hash, subject = latest_commit
            short_subject = subject[:44] + ("…" if len(subject) > 44 else "")
            meta.append("\nLatest: ", style="dim")
            meta.append(f"{commit_hash} {short_subject}")
        return meta

    def _cancel_preview_timer(self) -> None:
        if self._preview_debounce_timer is not None:
            self._preview_debounce_timer.stop()
            self._preview_debounce_timer = None

    def _update_preview(self, target: Path) -> None:
        """Update the left preview card immediately from disk/cache, then load details async."""
        self._preview_target = target
        self._cancel_preview_timer()

        path_key = str(target)
        repo_root = find_git_root_fast(target)
        is_repo = repo_root is not None

        self.query_one("#preview-card", Vertical).set_class(is_repo, "is-repo")
        self.query_one("#preview-name", Static).update(Text(f"{'● ' if is_repo else '▸ '}{target.name or path_key}"))
        self.query_one("#preview-path", Static).update(Text(path_key))
        self.query_one("#btn-analyze", Button).disabled = not is_repo

        cached = self._preview_cache.get(path_key)
        if cached is not None:
            if is_repo and repo_root is not None:
                recent: List[Tuple[str, str, str, str]] = cached.get("recent", [])  # type: ignore[assignment]
                latest = (recent[0][0], recent[0][1]) if recent else None
                meta_text = self._build_repo_meta_text(target, repo_root, str(cached.get("branch", "")), latest)
                self.query_one("#preview-meta", Static).update(meta_text)
            else:
                self.query_one("#preview-meta", Static).update("[dim]Folder — click again or press Enter to browse inside[/]")
            self._render_preview_extra()
            return

        if is_repo and repo_root is not None:
            branch = read_branch_fast(repo_root)
            self.query_one("#preview-meta", Static).update(self._build_repo_meta_text(target, repo_root, branch))
        else:
            self.query_one("#preview-meta", Static).update("[dim]Folder — click again or press Enter to browse inside[/]")

        self.query_one("#preview-extra", Static).remove_class("visible")
        # Debounce on the UI loop so holding ↑/↓ spawns zero threads or git processes.
        self._preview_debounce_timer = self.set_timer(0.12, lambda t=target, r=repo_root: self._load_preview_async(t, r))

    @staticmethod
    def _build_repo_snapshot_text(snapshot: Dict[str, object], card_height: int, card_width: int) -> Text:
        out = Text()
        out.append("─" * card_width + "\n", style="dim")

        commits = int(snapshot.get("commits", 0))
        files = int(snapshot.get("files", 0))
        remote = str(snapshot.get("remote", ""))
        recent: List[Tuple[str, str, str, str]] = snapshot.get("recent", [])  # type: ignore[assignment]

        out.append(f"{commits:,}", style="bold cyan")
        out.append(" commits   ")
        out.append("·", style="dim")
        out.append("   ")
        out.append(f"{files:,}", style="bold magenta")
        out.append(" tracked files")

        if recent:
            _, _, author, rel_time = recent[0]
            out.append("\nUpdated  ", style="dim")
            out.append(rel_time)
            out.append(" by ", style="dim")
            out.append(author[:24], style="bold")

        if remote:
            max_remote = card_width - 10
            short_remote = remote if len(remote) <= max_remote else "…" + remote[-(max_remote - 1):]
            out.append("\nRemote   ", style="dim")
            out.append(short_remote, style="cyan")

        visible_commits = min(len(recent), max(0, card_height - 11))
        if visible_commits >= 2:
            out.append("\n\nRecent commits", style="dim")
            for commit_hash, subject, _, rel_time in recent[:visible_commits]:
                msg_budget = max(12, card_width - len(commit_hash) - len(rel_time) - 6)
                short_msg = subject[:msg_budget] + ("…" if len(subject) > msg_budget else "")
                out.append("\n")
                out.append(commit_hash, style="cyan")
                out.append(f"  {short_msg}  ")
                out.append(rel_time, style="dim")
        return out

    @staticmethod
    def _build_folder_snapshot_text(snapshot: Dict[str, object], card_height: int, card_width: int) -> Text:
        out = Text()
        out.append("─" * card_width + "\n", style="dim")

        repos: List[str] = snapshot.get("repos", [])  # type: ignore[assignment]
        dirs: List[str] = snapshot.get("dirs", [])  # type: ignore[assignment]
        files = int(snapshot.get("files", 0))

        if not (repos or dirs or files):
            out.append("Empty folder", style="dim")
            return out

        has_prior = False
        if repos:
            out.append(str(len(repos)), style="bold green")
            out.append(f" Git repo{'s' if len(repos) != 1 else ''}")
            has_prior = True
        if dirs:
            if has_prior:
                out.append("   ·   ", style="dim")
            out.append(f"{len(dirs)} folder{'s' if len(dirs) != 1 else ''}")
            has_prior = True
        if files:
            if has_prior:
                out.append("   ·   ", style="dim")
            out.append(f"{files} file{'s' if files != 1 else ''}")

        visible_items = min(len(repos) + len(dirs), max(0, card_height - 10))
        if visible_items >= 2:
            out.append("\n\nInside", style="dim")
            preview_items = [(f"●  {r}/", "green") for r in repos] + [(f"▸  {d}/", "") for d in dirs]
            for label, style in preview_items[:visible_items]:
                out.append("\n")
                out.append(label, style=style)
        return out

    def _render_preview_extra(self) -> None:
        """Show extra repo/folder details only when the preview card has enough vertical space."""
        extra_widget = self.query_one("#preview-extra", Static)
        card = self.query_one("#preview-card", Vertical)
        card_height = card.size.height
        card_width = max(24, card.size.width - 2)

        if self.at_drives or self._preview_target is None or card_height < 10:
            extra_widget.remove_class("visible")
            return

        snapshot = self._preview_cache.get(str(self._preview_target))
        if snapshot is None:
            extra_widget.remove_class("visible")
            return

        if snapshot.get("kind") == "repo":
            content = self._build_repo_snapshot_text(snapshot, card_height, card_width)
        else:
            content = self._build_folder_snapshot_text(snapshot, card_height, card_width)
        extra_widget.update(content)
        extra_widget.add_class("visible")

    @work(thread=True, exclusive=True, group="preview")
    def _load_preview_async(self, target: Path, repo_root: Optional[Path]) -> None:
        worker = get_current_worker()
        path_key = str(target)
        snapshot = fetch_repo_snapshot(path_key, repo_root) if repo_root is not None else fetch_folder_snapshot(target)
        if worker.is_cancelled:
            return
        self._preview_cache[path_key] = snapshot
        self.app.call_from_thread(self._apply_loaded_preview, target)

    def _apply_loaded_preview(self, target: Path) -> None:
        if self._preview_target == target and not self.at_drives:
            self._update_preview(target)

    # --- Folder List & Fuzzy Search ---

    def _build_search_options(self, query: str, direct_entries: List[Optional[Tuple[str, str, str]]]) -> List[Option]:
        """Combine cached recursive Git repos and direct subfolders, sorted by fuzzy score."""
        matches: List[Tuple[int, int, str, Text, str]] = []
        seen_paths: Set[str] = set()

        scan_key = str(self.browse_dir)
        scanned_repos = self._repo_scan_cache.get(scan_key)
        if scanned_repos is None:
            self._scan_repos_async(self.browse_dir)
            scanned_repos = []

        for repo_path in scanned_repos:
            seen_paths.add(str(repo_path))
            try:
                rel_parent = repo_path.parent.relative_to(self.browse_dir)
                rel_str = str(repo_path.relative_to(self.browse_dir)).replace("\\", "/")
                parent_hint = "" if str(rel_parent) == "." else str(rel_parent).replace("\\", "/") + "/"
            except ValueError:
                rel_str, parent_hint = repo_path.name, ""

            score = fuzzy_query_score(query, repo_path.name, rel_str)
            if score is None:
                continue
            if parent_hint:
                row_text = Text.assemble((f"●  {repo_path.name}/   [git]", "bold green"), (f"   {parent_hint}", "dim"))
            else:
                row_text = Text(f"●  {repo_path.name}/   [git]", style="bold green")
            matches.append((0, score, repo_path.name.lower(), row_text, f"repo:{repo_path}"))

        # Include direct children right away (instant while scan runs, plus plain folders).
        for entry in direct_entries:
            if entry is None or entry[1] in ("up", "open"):
                continue
            label, kind, payload = entry
            entry_path = payload.split(":", 1)[1]
            if entry_path in seen_paths:
                continue
            name = Path(entry_path).name
            score = fuzzy_query_score(query, name)
            if score is not None:
                priority = 0 if kind == "repo" else 1
                matches.append((priority, score, name.lower(), format_folder_entry_text(label, kind), payload))

        matches.sort(key=lambda item: (item[0], item[1], item[2]))
        return [Option(text, id=payload) for _, _, _, text, payload in matches[:60]]

    def _refresh_folders(self) -> None:
        folder_list = self.query_one("#folder-list", ClickOptionList)
        previous_index = folder_list.highlighted if folder_list.highlighted is not None else 0
        folder_list.clear_options()
        query = self._find_query.strip()

        if self.at_drives:
            drives = list_connected_drives()
            if query:
                scored = [(sc, d) for d in drives if (sc := fuzzy_score(query, str(d))) is not None]
                drives = [d for _, d in sorted(scored, key=lambda pair: (pair[0], str(pair[1]).lower()))]
            folder_list.add_options([Option(Text(f"▪  {drive}"), id=f"cd:{drive}") for drive in drives])
        else:
            direct_entries = list_folder_entries(self.browse_dir)
            if query:
                folder_list.add_options(self._build_search_options(query, direct_entries))
            else:
                for entry in direct_entries:
                    if entry is None:
                        folder_list.add_option(None)
                    else:
                        label, kind, payload = entry
                        folder_list.add_option(Option(format_folder_entry_text(label, kind), id=payload))

        if folder_list.option_count:
            folder_list.highlighted = 0 if query else min(previous_index, folder_list.option_count - 1)
        self._update_browser_header(self.size.width)

        if self.at_drives:
            self._show_drives_preview()
        elif query and folder_list.option_count:
            top_payload = folder_list.get_option_at_index(0).id or ""
            target = Path(top_payload.split(":", 1)[1]) if top_payload.startswith(("repo:", "cd:")) else self.browse_dir
            self._update_preview(target)
        else:
            self._update_preview(self.browse_dir)

    def _show_drives_preview(self) -> None:
        self._preview_target = None
        self.query_one("#preview-card", Vertical).remove_class("is-repo")
        self.query_one("#preview-name", Static).update("▪ Connected Drives")
        self.query_one("#preview-path", Static).update("Select a drive to browse")
        self.query_one("#preview-meta", Static).update("[dim]Click again or press Enter to open a drive[/]")
        self.query_one("#preview-extra", Static).remove_class("visible")
        self.query_one("#btn-analyze", Button).disabled = True

    @work(thread=True, exclusive=True, group="repo_scan")
    def _scan_repos_async(self, root: Path) -> None:
        worker = get_current_worker()
        repos = discover_git_repos(root)
        if worker.is_cancelled:
            return
        self._repo_scan_cache[str(root)] = repos
        self.app.call_from_thread(self._apply_repo_scan, root)

    def _apply_repo_scan(self, root: Path) -> None:
        if not self.at_drives and self.browse_dir == root and self._find_query.strip():
            self._refresh_folders()

    # --- Navigation & History ---

    def _save_location(self) -> None:
        self.app.last_browse_dir = self.browse_dir  # type: ignore[attr-defined]
        self.app.last_at_drives = self.at_drives  # type: ignore[attr-defined]
        if not self.at_drives and self.app.global_options.startup_mode == "last":  # type: ignore[attr-defined]
            new_last = str(self.browse_dir)
            if self.app.global_options.last_dir != new_last:  # type: ignore[attr-defined]
                self.app.global_options.last_dir = new_last  # type: ignore[attr-defined]
                self.options.last_dir = new_last
                try:
                    save_global_options(self.app.global_options)  # type: ignore[attr-defined]
                except Exception:
                    pass

    def _current_location(self) -> Optional[Path]:
        return None if self.at_drives else self.browse_dir

    def _navigate_to(
        self,
        target: Optional[Path],
        record_history: bool = True,
        push_forward: bool = False,
    ) -> None:
        if target is None:
            if self.at_drives:
                return
            if push_forward:
                self._forward_history.append(self.browse_dir)
            elif record_history:
                self._back_history.append(self.browse_dir)
                self._forward_history.clear()
            self.at_drives = True
        else:
            resolved = target.resolve()
            if (not self.at_drives and resolved == self.browse_dir) or not resolved.is_dir():
                return
            if push_forward:
                self._forward_history.append(self._current_location())
            elif record_history:
                self._back_history.append(self._current_location())
                self._forward_history.clear()
            self.at_drives = False
            self.browse_dir = resolved

        self._save_location()
        find_input = self.query_one("#jump-input", Input)
        if self._find_query or find_input.has_class("visible"):
            self._find_query = ""
            find_input.value = ""
            find_input.remove_class("visible")

        self._refresh_folders()
        folder_list = self.query_one("#folder-list", ClickOptionList)
        if folder_list.option_count:
            folder_list.highlighted = 0

    def _activate_payload(self, payload: str) -> None:
        if payload == "drives":
            self._navigate_to(None, push_forward=True)
        elif payload.startswith("cd:"):
            target = Path(payload[3:])
            going_up = not self.at_drives and target.resolve() == self.browse_dir.parent
            self._navigate_to(target, push_forward=going_up)
        elif payload.startswith(("select:", "repo:")):
            self._save_location()
            repo_path = payload.split(":", 1)[1]
            self.app.open_stats(clone_options(self.options, repo_path=repo_path))  # type: ignore[attr-defined]

    def _highlighted_target(self) -> Path:
        folder_list = self.query_one("#folder-list", ClickOptionList)
        if folder_list.highlighted is not None and folder_list.highlighted < folder_list.option_count:
            payload = folder_list.get_option_at_index(folder_list.highlighted).id or ""
            if payload.startswith(("cd:", "repo:", "select:")):
                return Path(payload.split(":", 1)[1])
        return self.browse_dir

    # --- Find Bar Helpers ---

    def _open_find_bar(self) -> None:
        find_input = self.query_one("#jump-input", Input)
        if not find_input.has_class("visible"):
            find_input.add_class("visible")
            if not self.at_drives and str(self.browse_dir) not in self._repo_scan_cache:
                self._scan_repos_async(self.browse_dir)
        find_input.focus()

    def _close_find_bar(self) -> None:
        find_input = self.query_one("#jump-input", Input)
        if self._find_query or find_input.has_class("visible"):
            self._find_query = ""
            # Block held Backspace key-repeats from immediately jumping up to parent folders.
            self._block_backspace_until = time.monotonic() + 0.25
            find_input.value = ""
            find_input.remove_class("visible")
            self._refresh_folders()
            self.query_one("#folder-list", ClickOptionList).focus()

    # --- Keyboard & Button Actions ---

    def check_action(self, action: str, parameters: tuple) -> Optional[bool]:
        # While Find is open, single-letter Home shortcuts yield to typing in the Find box.
        if action in ("open_options", "paste_path", "analyze_selected", "home_folder", "open_find"):
            if self.query_one("#jump-input", Input).has_class("visible"):
                return False
        return True

    def action_open_find(self) -> None:
        self._open_find_bar()

    def action_toggle_find(self) -> None:
        if self.query_one("#jump-input", Input).has_class("visible"):
            self._close_find_bar()
        else:
            self._open_find_bar()

    def action_backspace_key(self) -> None:
        find_input = self.query_one("#jump-input", Input)
        if find_input.has_class("visible"):
            find_input.focus()
            find_input.cursor_position = len(find_input.value)
            find_input.action_delete_left()
            return
        now = time.monotonic()
        if now < self._block_backspace_until:
            # Keep extending while the user holds Backspace down so it requires a fresh press.
            self._block_backspace_until = now + 0.25
            return
        self.action_parent_folder()

    def action_parent_folder(self) -> None:
        if self.query_one("#jump-input", Input).has_focus or self.at_drives:
            return
        parent = self.browse_dir.parent
        if parent != self.browse_dir:
            self._navigate_to(parent, push_forward=True)
        elif os.name == "nt":
            self._navigate_to(None, push_forward=True)
        self.query_one("#folder-list", ClickOptionList).focus()

    def action_browse_highlighted(self) -> None:
        if self.query_one("#jump-input", Input).has_focus:
            return
        folder_list = self.query_one("#folder-list", ClickOptionList)
        if not (folder_list.has_focus and folder_list.highlighted is not None and folder_list.highlighted < folder_list.option_count):
            return
        option = folder_list.get_option_at_index(folder_list.highlighted)
        payload = option.id or ""
        label = option.prompt.plain if hasattr(option.prompt, "plain") else str(option.prompt)
        # On "↑ ..", right arrow steps forward back into the folder we came from.
        if label.startswith("↑") or payload == "drives":
            self.action_nav_forward()
            return
        # Never trigger Analyze on right arrow.
        if payload.startswith("select:"):
            return
        if payload.startswith(("repo:", "cd:")):
            self._navigate_to(Path(payload.split(":", 1)[1]))

    def action_nav_back(self) -> None:
        if self._back_history:
            target = self._back_history.pop()
            self._forward_history.append(self._current_location())
            self._navigate_to(target, record_history=False)

    def action_nav_forward(self) -> None:
        if self._forward_history:
            target = self._forward_history.pop()
            self._back_history.append(self._current_location())
            self._navigate_to(target, record_history=False)

    def action_home_folder(self) -> None:
        self._navigate_to(Path.home())

    def action_cycle_focus(self, step: int) -> None:
        enabled_buttons = [btn for btn in self.query("#home-btn-grid Button") if isinstance(btn, Button) and not btn.disabled]
        focus_ring: List = [self.query_one("#folder-list", ClickOptionList), *enabled_buttons]
        if self.focused in focus_ring:
            idx = focus_ring.index(self.focused)
            focus_ring[(idx + step) % len(focus_ring)].focus()
        else:
            focus_ring[0].focus()

    def action_analyze_selected(self) -> None:
        target = self._highlighted_target()
        if not is_valid_git_repo(str(target)):
            target = self.browse_dir
        if not is_valid_git_repo(str(target)):
            self.app.notify("Select a Git repository first.", severity="warning")
            return
        self._save_location()
        repo_root = Path(get_git_root(str(target))).resolve()
        self.app.open_stats(clone_options(self.options, repo_path=str(repo_root)))  # type: ignore[attr-defined]

    def action_paste_path(self) -> None:
        def _validate(raw: str) -> Optional[str]:
            cleaned = raw.strip()
            if not cleaned:
                return "Enter a folder path"
            return None if Path(os.path.expanduser(cleaned)).is_dir() else "Folder not found"

        def _after(raw: Optional[str]) -> None:
            self.query_one("#folder-list", ClickOptionList).focus()
            if not raw or not raw.strip():
                return
            candidate = Path(os.path.expanduser(raw.strip())).resolve()
            if is_valid_git_repo(str(candidate)):
                self.browse_dir = candidate
                self._save_location()
                repo_root = Path(get_git_root(str(candidate))).resolve()
                self.app.open_stats(clone_options(self.options, repo_path=str(repo_root)))  # type: ignore[attr-defined]
            elif candidate.is_dir():
                self._navigate_to(candidate)
                self.query_one("#folder-list", ClickOptionList).focus()

        placeholder = "C:/path/to/repo" if os.name == "nt" else "/path/to/repo"
        self.app.push_screen(PromptModal("Open Repository", "Folder path:", "", placeholder, validator=_validate), _after)

    def action_open_options(self) -> None:
        def _after(result: Optional[Tuple[AnalysisOptions, bool]]) -> None:
            self.query_one("#folder-list", ClickOptionList).focus()
            if result is None:
                return
            new_options, _ = result
            updated = clone_options(new_options, repo_path=self.options.repo_path)
            if updated == self.options:
                return
            self.options = updated
            self.app.global_options = clone_options(updated)  # type: ignore[attr-defined]
            self.app.options = self.app.global_options  # type: ignore[attr-defined]
            try:
                save_global_options(self.app.global_options)  # type: ignore[attr-defined]
                self.app.notify("Default options saved", timeout=2)
            except Exception as exc:
                self.app.notify(f"Could not save options: {exc}", severity="error")

        self.app.push_screen(OptionsScreen(self.options, is_global=True), _after)

    def action_escape_action(self) -> None:
        if self.query_one("#jump-input", Input).has_class("visible"):
            self._close_find_bar()
            return
        self.app.push_screen(
            QuitModal(),
            lambda confirmed: self.app.exit() if confirmed else self.query_one("#folder-list", ClickOptionList).focus(),
        )

    # --- Widget Events ---

    @on(events.Key)
    def _on_key(self, event: events.Key) -> None:
        if event.key != "backspace":
            self._block_backspace_until = 0.0

        find_input = self.query_one("#jump-input", Input)
        folder_list = self.query_one("#folder-list", ClickOptionList)

        # Pressing ↓ from the Find box steps into the filtered results (to item 2 if available).
        if find_input.has_focus and event.key == "down":
            if folder_list.option_count == 0:
                return
            folder_list.focus()
            if folder_list.highlighted is None:
                folder_list.highlighted = 0
            elif folder_list.option_count > 1:
                folder_list.action_cursor_down()
            event.prevent_default()
            event.stop()
            return

        if not find_input.has_class("visible"):
            return

        # Pressing ↑ at the top match jumps back up to the Find box instead of wrapping.
        if folder_list.has_focus and event.key == "up" and folder_list.highlighted == 0:
            find_input.focus()
            event.prevent_default()
            event.stop()
        # Any printable character typed while Find is open appends directly into the Find box.
        elif not find_input.has_focus and event.is_printable and event.character:
            find_input.focus()
            find_input.cursor_position = len(find_input.value)
            find_input.insert_text_at_cursor(event.character)
            event.prevent_default()
            event.stop()

    @on(Input.Changed, "#jump-input")
    def _on_find_changed(self, event: Input.Changed) -> None:
        had_query = bool(self._find_query)
        self._find_query = event.value
        if had_query and not event.value:
            self._close_find_bar()
            return
        self._refresh_folders()

    @on(Input.Submitted, "#jump-input")
    def _on_find_submitted(self) -> None:
        folder_list = self.query_one("#folder-list", ClickOptionList)
        if folder_list.option_count == 0:
            self.app.notify("No matching folders.", severity="warning", timeout=2)
            return
        payload = folder_list.get_option_at_index(folder_list.highlighted or 0).id or ""
        self._close_find_bar()
        self._activate_payload(payload)

    @on(OptionList.OptionHighlighted, "#folder-list")
    def _on_folder_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        payload = event.option.id or ""
        label = event.option.prompt.plain if hasattr(event.option.prompt, "plain") else str(event.option.prompt)
        if label.startswith("↑") or payload.startswith("select:"):
            self._update_preview(self.browse_dir)
        elif payload.startswith(("cd:", "repo:")):
            self._update_preview(Path(payload.split(":", 1)[1]))

    @on(OptionList.OptionSelected, "#folder-list")
    def _on_folder_selected(self, event: OptionList.OptionSelected) -> None:
        self._activate_payload(event.option.id or "")

    @on(events.Click, "#chip-home")
    def _on_home_chip_clicked(self) -> None:
        self.action_home_folder()

    @on(Button.Pressed, "#btn-analyze")
    def _on_analyze_clicked(self) -> None:
        self.action_analyze_selected()

    @on(Button.Pressed, "#btn-paste")
    def _on_paste_clicked(self) -> None:
        self.action_paste_path()

    @on(Button.Pressed, "#btn-options")
    def _on_options_clicked(self) -> None:
        self.action_open_options()

    @on(Button.Pressed, "#btn-quit")
    def _on_quit_clicked(self) -> None:
        self.action_escape_action()


# ---------------------------------------------------------------------------
# Analysis Report Screen
# ---------------------------------------------------------------------------

class StatsScreen(Screen[None]):
    """Scrollable rounded-card Rich report with edge fade and 3 grouped action boxes."""

    BINDINGS = [
        Binding("o,O", "open_sort_picker", "Sort", show=False, priority=True),
        Binding("r,R", "refresh", "Refresh", show=False, priority=True),
        Binding("p,P", "open_plot", "Plot", show=False, priority=True),
        Binding("s,S", "save_plot", "Save PNG", show=False, priority=True),
        Binding("j,J", "export_json", "JSON", show=False, priority=True),
        Binding("f,F", "open_options", "Options", show=False, priority=True),
        Binding("m,M", "go_home", "Home", show=False, priority=True),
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
            with Horizontal(id="box-view", classes="action-box") as view_box:
                view_box.border_title = " View "
                yield Static(Text.assemble(("[o]", "bold blue"), f" Sort ({self.options.sort_by})"), id="act-sort", classes="act-chip")
                yield Static(Text.assemble(("[r]", "bold blue"), " Refresh"), id="act-refresh", classes="act-chip")
            with Horizontal(id="box-export", classes="action-box") as export_box:
                export_box.border_title = " Export "
                yield Static(Text.assemble(("[p]", "bold green"), " Plot"), id="act-plot", classes="act-chip")
                yield Static(Text.assemble(("[s]", "bold green"), " Save PNG"), id="act-save", classes="act-chip")
                yield Static(Text.assemble(("[j]", "bold green"), " JSON"), id="act-json", classes="act-chip")
            with Horizontal(id="box-nav", classes="action-box") as nav_box:
                nav_box.border_title = " Navigate "
                yield Static(Text.assemble(("[f]", "bold magenta"), " Options"), id="act-options", classes="act-chip")
                yield Static(Text.assemble(("[m]", "bold magenta"), " Home"), id="act-home", classes="act-chip")
                yield Static(Text.assemble(("[Ctrl+Q]", "bold magenta"), " Quit"), id="act-quit", classes="act-chip")

    def on_mount(self) -> None:
        self._apply_responsive_layout(self.size.width)
        self._update_sort_chip()
        self.query_one("#stats-scroll", VerticalScroll).focus()
        self.start_analysis()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_responsive_layout(event.size.width)
        if self.summary is not None:
            self._render_report(event.size.width)

    def _apply_responsive_layout(self, width: int) -> None:
        self.set_class(width < 114, "stacked")

    def _update_sort_chip(self) -> None:
        self.query_one("#act-sort", Static).update(
            Text.assemble(("[o]", "bold blue"), f" Sort ({self.options.sort_by})")
        )

    def _render_report(self, width: Optional[int] = None) -> None:
        if self.summary is None:
            return
        # Subtract frame margin (2), borders (2), scroll padding (2), right gap (1), scrollbar (1).
        report_width = max(40, (width if width is not None else self.size.width) - 8)
        report = build_report(
            self.summary,
            sort_by=self.options.sort_by,
            top_n=self.options.top_n if self.options.top_n > 0 else None,
            width=report_width,
        )
        self.query_one("#report-view", FadingReport).update(report)
        self.call_after_refresh(self.query_one("#stats-scroll", IndicatorScroll).sync_indicators)

    # --- Background Analysis ---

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

        def on_blame_progress(completed: int, total: int, current_file: str) -> None:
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
                blame_progress_callback=on_blame_progress if not opts.no_blame else None,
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
        error_view = self.query_one("#error-view", Static)
        error_view.update(Text(f"Error: {message}"))
        error_view.add_class("visible")
        self.app.notify(message, severity="error", timeout=6)

    def _apply_summary(self, summary: RepoSummary) -> None:
        self.summary = summary
        self.query_one("#progress-wrap").remove_class("loading")
        self._render_report()

    # --- Actions & Clicks ---

    def _resolve_save_dir(self) -> str:
        raw_dir = (self.options.save_dir or "").strip() or get_default_save_dir()
        expanded = os.path.expanduser(raw_dir)
        os.makedirs(expanded, exist_ok=True)
        return expanded

    def action_open_sort_picker(self) -> None:
        def _after_sort(picked: Optional[str]) -> None:
            if picked is None or picked not in SORT_METRICS or picked == self.options.sort_by:
                return
            self.options.sort_by = picked
            self._update_sort_chip()
            self._render_report()

        self.app.push_screen(SelectModal("Sort Metric", SORT_METRICS, self.options.sort_by), _after_sort)

    def action_refresh(self) -> None:
        self.start_analysis()
        self.app.notify("Refreshing…", timeout=2)

    def action_open_options(self) -> None:
        def _after(result: Optional[Tuple[AnalysisOptions, bool]]) -> None:
            if result is None:
                return
            self.options, needs_reanalysis = result
            self._update_sort_chip()
            if needs_reanalysis:
                self.start_analysis()
            else:
                self._render_report()

        self.app.push_screen(OptionsScreen(self.options, is_global=False), _after)

    def action_go_home(self) -> None:
        self.app.show_home()  # type: ignore[attr-defined]

    def action_open_plot(self) -> None:
        try:
            launch_detached_cli(self.options, ["--plot"])
            self.app.notify("Opening Matplotlib chart window…")
        except Exception as exc:
            self.app.notify(f"Plot failed: {exc}", severity="error")

    def action_save_plot(self) -> None:
        repo_name = self.summary.repo_name if self.summary else Path(self.options.repo_path).name
        try:
            save_dir = self._resolve_save_dir()
            if self.options.save_plot_path:
                out_path = (
                    self.options.save_plot_path
                    if os.path.isabs(self.options.save_plot_path)
                    else os.path.join(save_dir, self.options.save_plot_path)
                )
            else:
                out_path = os.path.join(save_dir, f"gitanalyzer_{repo_name}.png")
            launch_detached_cli(self.options, ["--save-plot", out_path])
            self.app.notify(f"Saving chart → {out_path}")
        except Exception as exc:
            self.app.notify(f"Save failed: {exc}", severity="error")

    def action_export_json(self) -> None:
        if not self.summary:
            self.app.notify("No analysis data yet.", severity="warning")
            return
        from .cli import repo_summary_to_dict

        try:
            out_path = os.path.join(self._resolve_save_dir(), f"gitanalyzer_{self.summary.repo_name}.json")
            with open(out_path, "w", encoding="utf-8") as handle:
                json.dump(repo_summary_to_dict(self.summary), handle, indent=2)
            self.app.notify(f"Exported JSON → {out_path}")
        except Exception as exc:
            self.app.notify(f"Export failed: {exc}", severity="error")

    @on(events.Click, "#act-sort")
    def _on_sort_clicked(self) -> None:
        self.action_open_sort_picker()

    @on(events.Click, "#act-refresh")
    def _on_refresh_clicked(self) -> None:
        self.action_refresh()

    @on(events.Click, "#act-plot")
    def _on_plot_clicked(self) -> None:
        self.action_open_plot()

    @on(events.Click, "#act-save")
    def _on_save_clicked(self) -> None:
        self.action_save_plot()

    @on(events.Click, "#act-json")
    def _on_json_clicked(self) -> None:
        self.action_export_json()

    @on(events.Click, "#act-options")
    def _on_options_clicked(self) -> None:
        self.action_open_options()

    @on(events.Click, "#act-home")
    def _on_home_clicked(self) -> None:
        self.action_go_home()

    @on(events.Click, "#act-quit")
    def _on_quit_clicked(self) -> None:
        self.app.exit()


# ---------------------------------------------------------------------------
# App Entrypoint
# ---------------------------------------------------------------------------

class GitAnalyzerApp(App):
    """Main Textual app managing screens, global theme, clipboard copy, and double Ctrl+Q quit."""

    TITLE = "GitAnalyzer"

    BINDINGS = [
        Binding("ctrl+c", "handle_ctrl_key('ctrl+c')", "Copy", show=False, priority=True),
        Binding("ctrl+q", "handle_ctrl_key('ctrl+q')", "Quit", show=False, priority=True),
    ]

    CSS = """
    Screen { background: transparent; }

    /* Slim 1-column scrollbar with a full-height subtle rail */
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

    /* Transparent rounded buttons that inherit the terminal background */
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
        loaded_globals = (
            global_options
            if global_options is not None
            else load_global_options(options.repo_path if options else ".")
        )
        self.global_options = clone_options(loaded_globals)
        self.options = self.global_options
        self._initial_session_options = (
            clone_options(options) if options is not None else clone_options(self.global_options)
        )
        self.start_at_home = show_home
        self.theme = "ansi-dark"
        self._last_quit_press = 0.0

        self.last_browse_dir = self._resolve_initial_browse_dir(options, show_home)
        self.last_at_drives = False

    def _resolve_initial_browse_dir(self, explicit_options: Optional[AnalysisOptions], show_home: bool) -> Path:
        base_dir = os.path.expanduser(self._initial_session_options.repo_path or ".")
        if show_home and (explicit_options is None or explicit_options.repo_path in ("", ".")):
            mode = self.global_options.startup_mode
            if mode == "custom" and self.global_options.startup_dir:
                custom_dir = os.path.expanduser(self.global_options.startup_dir)
                if os.path.isdir(custom_dir):
                    base_dir = custom_dir
            elif mode == "last" and self.global_options.last_dir:
                last_dir = os.path.expanduser(self.global_options.last_dir)
                if os.path.isdir(last_dir):
                    base_dir = last_dir
        return Path(base_dir if os.path.isdir(base_dir) else ".").resolve()

    def _create_home_screen(self) -> HomeScreen:
        home = HomeScreen(clone_options(self.global_options))
        if self.last_at_drives:
            home.at_drives = True
        elif self.last_browse_dir.is_dir():
            home.browse_dir = self.last_browse_dir
        return home

    def on_mount(self) -> None:
        if self.start_at_home:
            self.push_screen(self._create_home_screen())
        else:
            self.push_screen(StatsScreen(clone_options(self._initial_session_options)))

    def action_handle_ctrl_key(self, key: str = "ctrl+q") -> None:
        if key == "ctrl+c":
            selected_text = self.screen.get_selected_text()
            if selected_text:
                self.copy_to_clipboard(selected_text)
            else:
                self.notify("Press Ctrl+Q twice to quit", title="GitAnalyzer", timeout=DOUBLE_PRESS_WINDOW_SECONDS)
            return

        if isinstance(self.screen, QuitModal):
            self.exit()
            return

        now = time.monotonic()
        if (now - self._last_quit_press) <= DOUBLE_PRESS_WINDOW_SECONDS:
            self.exit()
            return
        self._last_quit_press = now
        self.notify("Press Ctrl+Q again to quit", title="GitAnalyzer", timeout=DOUBLE_PRESS_WINDOW_SECONDS)

    def show_home(self) -> None:
        self.switch_screen(self._create_home_screen())

    def open_stats(self, options: AnalysisOptions) -> None:
        repo_dir = Path(os.path.expanduser(options.repo_path or ".")).resolve()
        if repo_dir.is_dir():
            self.last_browse_dir = repo_dir
            self.last_at_drives = False
            if self.global_options.startup_mode == "last" and self.global_options.last_dir != str(repo_dir):
                self.global_options.last_dir = str(repo_dir)
                try:
                    save_global_options(self.global_options)
                except Exception:
                    pass
        self.switch_screen(StatsScreen(clone_options(options)))


def run_tui(
    options: Optional[AnalysisOptions] = None,
    show_home: bool = False,
    global_options: Optional[AnalysisOptions] = None,
) -> None:
    """Launch the GitAnalyzer interactive TUI."""
    GitAnalyzerApp(options=options, show_home=show_home, global_options=global_options).run()
