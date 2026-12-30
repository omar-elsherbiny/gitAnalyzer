"""
Reusable widgets and modal dialogs for the GitAnalyzer TUI:
- ClickOptionList: click once to highlight, click again to activate
- FadingReport / IndicatorScroll: edge fade + scroll percentage pill for the report
- PromptModal, QuitModal, SelectModal, OptionsScreen
"""

import os
from pathlib import Path
import time
from typing import Callable, Dict, List, Optional, Tuple

from rich.style import Style
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Region
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static, TabbedContent, TabPane
from textual.widgets.option_list import Option

from .tui_helpers import (
    DOUBLE_PRESS_WINDOW_SECONDS,
    OPTION_TAB_LIST_SELECTORS,
    OPTION_TABS_ANALYSIS,
    OPTION_TABS_GLOBAL,
    SORT_METRICS,
    STARTUP_MODE_LABELS,
    STARTUP_MODES,
    AnalysisOptions,
    clone_options,
    format_option_row,
    get_default_save_dir,
    split_csv_patterns,
)

# Edge fade styles applied to the top/bottom 2 rows of a scrollable report.
_SCROLL_FADE_EDGE = Style(color="bright_black", dim=True)
_SCROLL_FADE_MID = Style(dim=True)


# ---------------------------------------------------------------------------
# Reusable Widgets
# ---------------------------------------------------------------------------

class ClickOptionList(OptionList):
    """OptionList where the 1st click highlights an option and clicking it again activates it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._suppress_next_select = False

    async def _on_click(self, event: events.Click) -> None:
        # Textual dispatches _on_click down the MRO, so OptionList._on_click runs
        # right after this method and invokes action_select().
        clicked_index = event.style.meta.get("option")
        if clicked_index is None or self._options[clicked_index].disabled:
            self._suppress_next_select = False
            return
        already_highlighted = self.has_focus and self.highlighted == clicked_index
        self.focus()
        self.highlighted = clicked_index
        self._suppress_next_select = not already_highlighted

    def action_select(self) -> None:
        if self._suppress_next_select:
            self._suppress_next_select = False
            return
        super().action_select()


class FadingReport(Static):
    """Report widget that softly dims the top/bottom 2 rows whenever more content can scroll."""

    def render_lines(self, crop: Region):
        lines = super().render_lines(crop)
        scroll_container = self.parent
        if not isinstance(scroll_container, VerticalScroll) or scroll_container.max_scroll_y <= 0 or not lines:
            return lines

        line_count = len(lines)
        if scroll_container.scroll_y > 0:
            lines[0] = lines[0].apply_style(_SCROLL_FADE_EDGE)
            if line_count > 2:
                lines[1] = lines[1].apply_style(_SCROLL_FADE_MID)
        if scroll_container.scroll_y < scroll_container.max_scroll_y:
            lines[-1] = lines[-1].apply_style(_SCROLL_FADE_EDGE)
            if line_count > 2:
                lines[-2] = lines[-2].apply_style(_SCROLL_FADE_MID)
        return lines


class IndicatorScroll(VerticalScroll):
    """Scroll container that keeps border glow, edge fade, and the centered scroll % in sync."""

    def sync_indicators(self) -> None:
        try:
            frame = self.screen.query_one("#stats-frame", Vertical)
            report = self.query_one("#report-view", FadingReport)
        except Exception:
            return

        max_scroll = self.max_scroll_y
        can_scroll_up = max_scroll > 0 and self.scroll_y > 0
        can_scroll_down = max_scroll > 0 and self.scroll_y < max_scroll
        frame.set_class(can_scroll_up, "can-up")
        frame.set_class(can_scroll_down, "can-down")

        if max_scroll > 0:
            percent = int(round((self.scroll_y / max_scroll) * 100))
            up_arrow = "▲ " if can_scroll_up else ""
            down_arrow = " ▼" if can_scroll_down else ""
            frame.border_subtitle = f" {up_arrow}{percent}%{down_arrow} "
        else:
            frame.border_subtitle = ""
        report.refresh()

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self.sync_indicators()

    def on_resize(self) -> None:
        self.call_after_refresh(self.sync_indicators)


# ---------------------------------------------------------------------------
# Modal Dialogs
# ---------------------------------------------------------------------------

class PromptModal(ModalScreen[Optional[str]]):
    """Single-line text prompt with optional live validation."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    CSS = """
    PromptModal { align: center middle; background: transparent; }
    #prompt-box {
        width: 66; max-width: 94%; height: auto;
        background: ansi_default; border: round ansi_bright_cyan; padding: 1 2;
    }
    #prompt-label { margin-bottom: 1; color: ansi_bright_cyan; text-style: bold; }
    #prompt-input { background: transparent; border: round ansi_bright_black; }
    #prompt-input:focus { border: round ansi_bright_cyan; }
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
        self._initial_value = value
        self._placeholder = placeholder
        self._validator = validator

    def compose(self) -> ComposeResult:
        with Vertical(id="prompt-box") as box:
            box.border_title = self._title
            yield Label(self._prompt, id="prompt-label")
            yield Input(value=self._initial_value, placeholder=self._placeholder, id="prompt-input")
            yield Static("", id="prompt-error")
            with Horizontal(id="prompt-buttons"):
                yield Button("Cancel", id="btn-cancel")
                yield Button("OK", id="btn-ok", classes="primary-btn")
            yield Static("Enter confirm · Esc cancel", id="prompt-hint")

    def on_mount(self) -> None:
        input_widget = self.query_one("#prompt-input", Input)
        self._validate_input(input_widget.value)
        input_widget.focus()

    def _validate_input(self, value: str) -> bool:
        error_text = self._validator(value) if self._validator else None
        ok_button = self.query_one("#btn-ok", Button)
        error_label = self.query_one("#prompt-error", Static)
        ok_button.disabled = bool(error_text)
        if error_text:
            error_label.update(error_text)
            error_label.add_class("visible")
            return False
        error_label.remove_class("visible")
        return True

    @on(Input.Changed, "#prompt-input")
    def _on_input_changed(self, event: Input.Changed) -> None:
        self._validate_input(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#btn-cancel")
    def _on_cancel_clicked(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#btn-ok")
    def _on_ok_clicked(self) -> None:
        value = self.query_one("#prompt-input", Input).value
        if self._validate_input(value):
            self.dismiss(value)

    @on(Input.Submitted, "#prompt-input")
    def _on_input_submitted(self, event: Input.Submitted) -> None:
        if self._validate_input(event.value):
            self.dismiss(event.value)


class QuitModal(ModalScreen[bool]):
    """Exit confirmation popup triggered by Escape or Quit on the Home screen."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("n,N", "cancel", "Cancel"),
        Binding("y,Y", "confirm", "Quit"),
        Binding("ctrl+q", "confirm", "Quit", priority=True),
        Binding("left", "focus_cancel", "Cancel", show=False),
        Binding("right", "focus_quit", "Quit", show=False),
    ]

    CSS = """
    QuitModal { align: center middle; background: transparent; }
    #quit-box {
        width: 50; max-width: 92%; height: auto;
        background: ansi_default; border: round ansi_bright_red; padding: 1 2;
    }
    #quit-text { width: 100%; text-align: center; margin-bottom: 1; }
    #quit-buttons { height: 3; align: center middle; }
    #quit-buttons Button { margin: 0 1; }
    #quit-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="quit-box") as box:
            box.border_title = "Quit GitAnalyzer"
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
    def _on_cancel_clicked(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#btn-quit-yes")
    def _on_quit_clicked(self) -> None:
        self.dismiss(True)


class SelectModal(ModalScreen[Optional[str]]):
    """Single-choice selection popup (used for sort metric and startup folder mode)."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    CSS = """
    SelectModal { align: center middle; background: transparent; }
    #select-box {
        width: 46; max-width: 92%; height: auto;
        background: ansi_default; border: round ansi_bright_cyan; padding: 1 2;
    }
    #select-list { background: transparent; border: none; height: auto; max-height: 12; }
    #select-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    def __init__(
        self,
        title: str,
        choices: Tuple[str, ...],
        current: str,
        labels: Optional[Dict[str, str]] = None,
    ):
        super().__init__()
        self._title = title
        self._choices = choices
        self._current = current
        self._labels = labels or {}

    def compose(self) -> ComposeResult:
        with Vertical(id="select-box") as box:
            box.border_title = self._title
            yield OptionList(id="select-list")
            yield Static("↑/↓ move · Enter select · Esc cancel", id="select-hint")

    def on_mount(self) -> None:
        option_list = self.query_one("#select-list", OptionList)
        for choice in self._choices:
            marker = "● " if choice == self._current else "  "
            display_label = self._labels.get(choice, choice)
            option_list.add_option(Option(Text(f"{marker}{display_label}"), id=choice))
        if self._current in self._choices:
            option_list.highlighted = self._choices.index(self._current)
        option_list.focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(OptionList.OptionSelected, "#select-list")
    def _on_choice_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)


class OptionsScreen(ModalScreen[Optional[Tuple[AnalysisOptions, bool]]]):
    """
    Tabbed settings modal:
    - Analysis Options (3 tabs): 1 History | 2 Files | 3 Report
    - Default Options  (4 tabs): 1 History | 2 Files | 3 Report | 4 General
    """

    BINDINGS = [
        Binding("1", "switch_tab('tab-history')", "History", show=False),
        Binding("2", "switch_tab('tab-files')", "Files", show=False),
        Binding("3", "switch_tab('tab-report')", "Report", show=False),
        Binding("4", "switch_tab('tab-general')", "General", show=False),
        Binding("left", "step_tab(-1)", "Previous tab", show=False, priority=True),
        Binding("right", "step_tab(1)", "Next tab", show=False, priority=True),
        Binding("tab", "step_tab(1)", "Next tab", show=False, priority=True),
        Binding("shift+tab", "step_tab(-1)", "Previous tab", show=False, priority=True),
        Binding("r,R", "confirm_reset", "Restore defaults", show=False),
        Binding("escape", "done", "Done"),
    ]

    CSS = """
    OptionsScreen { align: center middle; background: transparent; }
    #opts-box {
        width: 78; max-width: 94%; height: auto; max-height: 90%;
        background: ansi_default; border: round ansi_bright_cyan; padding: 1 2;
    }
    #opts-tabs { height: auto; background: transparent; }
    #opts-tabs TabPane { padding: 1 0 0 0; height: auto; }
    #opts-box ClickOptionList { background: transparent; border: none; height: auto; max-height: 12; }
    #opts-actions { height: 3; align: right middle; margin-top: 1; }
    #opts-actions Button { margin-left: 1; }
    #opts-hint { width: 100%; text-align: center; color: ansi_bright_black; margin-top: 1; height: auto; }
    """

    _BOOLEAN_TOGGLES = {
        "gitignore": "respect_gitignore",
        "smart": "smart_filter",
        "noblame": "no_blame",
        "email": "by_email",
    }

    def __init__(self, options: AnalysisOptions, is_global: bool = False):
        super().__init__()
        self.opts = clone_options(options)
        self.is_global = is_global
        self.data_changed = False
        self._last_reset_press = 0.0

    def compose(self) -> ComposeResult:
        # Two spaces after ⚙ keep a visible gap in terminals that render ⚙ two cells wide.
        title = "⚙  Default Options (saved)" if self.is_global else "⚙  Analysis Options"
        with Vertical(id="opts-box") as box:
            box.border_title = title
            with TabbedContent(id="opts-tabs"):
                with TabPane("1 History", id="tab-history"):
                    yield ClickOptionList(id="list-history")
                with TabPane("2 Files", id="tab-files"):
                    yield ClickOptionList(id="list-files")
                with TabPane("3 Report", id="tab-report"):
                    yield ClickOptionList(id="list-report")
                if self.is_global:
                    with TabPane("4 General", id="tab-general"):
                        yield ClickOptionList(id="list-general")
            with Horizontal(id="opts-actions"):
                yield Button("Restore defaults", id="btn-opts-reset", classes="danger-btn")
                yield Button("Done", id="btn-opts-done", classes="primary-btn")
            tab_range = "1-4" if self.is_global else "1-3"
            yield Static(f"←/→ or {tab_range} tabs   ·   Enter edit   ·   r reset   ·   Esc done", id="opts-hint")

    def on_mount(self) -> None:
        self._refresh_all_tabs()
        self.query_one("#list-history", ClickOptionList).focus()

    # --- Rendering & Tab Navigation ---

    @staticmethod
    def _format_toggle(enabled: bool) -> str:
        return "[ON]" if enabled else "[OFF]"

    def _replace_list_rows(self, selector: str, rows: List[Option]) -> None:
        option_list = self.query_one(selector, ClickOptionList)
        previous_index = option_list.highlighted or 0
        option_list.clear_options()
        option_list.add_options(rows)
        if option_list.option_count:
            option_list.highlighted = min(previous_index, option_list.option_count - 1)

    def _refresh_all_tabs(self) -> None:
        opts = self.opts
        extensions_label = ", ".join(sorted(opts.allowed_extensions)) if opts.allowed_extensions else "(all)"
        ignores_label = ", ".join(opts.ignore_patterns) if opts.ignore_patterns else "(none)"

        self._replace_list_rows("#list-history", [
            format_option_row("Branch (-b)", opts.branch or "HEAD", "branch"),
            format_option_row("Since (-s)", opts.since or "(all time)", "since"),
            format_option_row("Until (-u)", opts.until or "(latest)", "until"),
        ])
        self._replace_list_rows("#list-files", [
            format_option_row("Respect .gitignore", self._format_toggle(opts.respect_gitignore), "gitignore"),
            format_option_row("Smart filter", self._format_toggle(opts.smart_filter), "smart"),
            format_option_row("Ignore patterns (-i)", ignores_label, "ignore"),
            format_option_row("Extensions only (-e)", extensions_label, "ext"),
        ])
        self._replace_list_rows("#list-report", [
            format_option_row("Sort metric (--sort)", opts.sort_by, "sort"),
            format_option_row("Top N (--top)", str(opts.top_n) if opts.top_n > 0 else "0 (all)", "top"),
            format_option_row("Group by email (--by-email)", self._format_toggle(opts.by_email), "email"),
            format_option_row("Skip blame (--no-blame)", self._format_toggle(opts.no_blame), "noblame"),
            format_option_row("Blame workers (-w)", str(opts.workers), "workers"),
            format_option_row("Save plot (--save-plot)", opts.save_plot_path or "(auto)", "saveplot"),
        ])
        if self.is_global:
            general_rows = [
                format_option_row("Save location", opts.save_dir or get_default_save_dir(), "savedir"),
                format_option_row("Startup folder", STARTUP_MODE_LABELS.get(opts.startup_mode, "Current folder"), "startup_mode"),
            ]
            if opts.startup_mode == "custom":
                general_rows.append(format_option_row("Custom startup path", opts.startup_dir or "(not set)", "startup_dir"))
            self._replace_list_rows("#list-general", general_rows)

    def _active_tab_ids(self) -> Tuple[str, ...]:
        return OPTION_TABS_GLOBAL if self.is_global else OPTION_TABS_ANALYSIS

    @on(TabbedContent.TabActivated, "#opts-tabs")
    def _on_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        selector = OPTION_TAB_LIST_SELECTORS.get(event.pane.id or "")
        if selector:
            option_list = self.query_one(selector, ClickOptionList)
            if option_list.option_count and option_list.highlighted is None:
                option_list.highlighted = 0
            option_list.focus()

    def action_switch_tab(self, tab_id: str) -> None:
        if tab_id in self._active_tab_ids():
            self.query_one("#opts-tabs", TabbedContent).active = tab_id

    def action_step_tab(self, step: int) -> None:
        tabs_widget = self.query_one("#opts-tabs", TabbedContent)
        tab_ids = self._active_tab_ids()
        current_index = tab_ids.index(tabs_widget.active) if tabs_widget.active in tab_ids else 0
        tabs_widget.active = tab_ids[(current_index + step) % len(tab_ids)]

    # --- Reset & Close ---

    def _get_reset_target(self) -> Tuple[AnalysisOptions, str]:
        """Default Options resets to factory defaults; Analysis Options resets to saved globals."""
        if self.is_global:
            return AnalysisOptions(repo_path=self.opts.repo_path), "Restored defaults"
        saved_globals = clone_options(self.app.global_options, repo_path=self.opts.repo_path)  # type: ignore[attr-defined]
        return saved_globals, "Restored saved defaults"

    def action_confirm_reset(self) -> None:
        target, _ = self._get_reset_target()
        if target == self.opts:
            self.app.notify("Already at defaults", timeout=2)
            return
        now = time.monotonic()
        if (now - self._last_reset_press) <= DOUBLE_PRESS_WINDOW_SECONDS:
            self._last_reset_press = 0.0
            self._on_reset_clicked()
            return
        self._last_reset_press = now
        self.app.notify("Press r again to restore defaults", timeout=DOUBLE_PRESS_WINDOW_SECONDS)

    def action_done(self) -> None:
        self.dismiss((self.opts, self.data_changed))

    @on(Button.Pressed, "#btn-opts-done")
    def _on_done_clicked(self) -> None:
        self.action_done()

    @on(Button.Pressed, "#btn-opts-reset")
    def _on_reset_clicked(self) -> None:
        target, message = self._get_reset_target()
        if target == self.opts:
            self.app.notify("Already at defaults", timeout=2)
            return
        self.opts = target
        self.data_changed = True
        self._refresh_all_tabs()
        self.app.notify(message, timeout=2)

    # --- Editing Individual Options ---

    def _prompt_text_option(
        self,
        title: str,
        prompt: str,
        current_value: str,
        placeholder: str,
        apply_value: Callable[[str], None],
        requires_reanalysis: bool = True,
    ) -> None:
        def _after_edit(result: Optional[str]) -> None:
            if result is None:
                return
            apply_value(result)
            if requires_reanalysis:
                self.data_changed = True
            self._refresh_all_tabs()

        self.app.push_screen(PromptModal(title, prompt, current_value, placeholder), _after_edit)

    def _prompt_save_dir(self) -> None:
        def _validate(raw: str) -> Optional[str]:
            cleaned = raw.strip()
            if not cleaned:
                return None
            return None if Path(os.path.expanduser(cleaned)).is_dir() else "Folder not found"

        def _after(result: Optional[str]) -> None:
            if result is None:
                return
            cleaned = result.strip()
            self.opts.save_dir = str(Path(os.path.expanduser(cleaned)).resolve()) if cleaned else get_default_save_dir()
            self._refresh_all_tabs()

        self.app.push_screen(
            PromptModal(
                "Save Location",
                "Folder for exported PNG / JSON (blank = Downloads):",
                self.opts.save_dir,
                get_default_save_dir(),
                validator=_validate,
            ),
            _after,
        )

    def _prompt_startup_mode(self) -> None:
        def _after(picked: Optional[str]) -> None:
            if picked is None or picked not in STARTUP_MODES:
                return
            self.opts.startup_mode = picked
            self._refresh_all_tabs()
            if picked == "custom" and not self.opts.startup_dir:
                self._prompt_startup_dir()

        self.app.push_screen(
            SelectModal("Startup Folder", STARTUP_MODES, self.opts.startup_mode, labels=STARTUP_MODE_LABELS),
            _after,
        )

    def _prompt_startup_dir(self) -> None:
        def _validate(raw: str) -> Optional[str]:
            cleaned = raw.strip()
            if not cleaned:
                return "Enter a folder path"
            return None if Path(os.path.expanduser(cleaned)).is_dir() else "Folder not found"

        def _after(result: Optional[str]) -> None:
            if result is not None and result.strip():
                self.opts.startup_dir = str(Path(os.path.expanduser(result.strip())).resolve())
                self._refresh_all_tabs()

        self.app.push_screen(
            PromptModal(
                "Startup Folder",
                "Folder to open on Home screen:",
                self.opts.startup_dir,
                str(Path.home()),
                validator=_validate,
            ),
            _after,
        )

    @on(OptionList.OptionSelected)
    def _on_option_selected(self, event: OptionList.OptionSelected) -> None:
        option_id = event.option.id
        opts = self.opts

        if option_id in self._BOOLEAN_TOGGLES:
            attr_name = self._BOOLEAN_TOGGLES[option_id]
            setattr(opts, attr_name, not getattr(opts, attr_name))
            self.data_changed = True
            self._refresh_all_tabs()
        elif option_id == "sort":
            def _after_sort(picked: Optional[str]) -> None:
                if picked is not None and picked in SORT_METRICS:
                    opts.sort_by = picked
                    self._refresh_all_tabs()

            self.app.push_screen(SelectModal("Sort Metric", SORT_METRICS, opts.sort_by), _after_sort)
        elif option_id == "branch":
            self._prompt_text_option("Branch", "Branch or ref (blank = HEAD):", opts.branch or "", "main", lambda v: setattr(opts, "branch", v.strip() or None))
        elif option_id == "since":
            self._prompt_text_option("Since", "Date or ref (blank = all time):", opts.since or "", "2024-01-01", lambda v: setattr(opts, "since", v.strip() or None))
        elif option_id == "until":
            self._prompt_text_option("Until", "Date or ref (blank = latest):", opts.until or "", "2024-12-31", lambda v: setattr(opts, "until", v.strip() or None))
        elif option_id == "ignore":
            self._prompt_text_option("Ignore", "Comma-separated patterns:", ", ".join(opts.ignore_patterns), "tests/*, docs/*", lambda v: setattr(opts, "ignore_patterns", split_csv_patterns(v)))
        elif option_id == "ext":
            current_exts = ", ".join(sorted(opts.allowed_extensions)) if opts.allowed_extensions else ""
            self._prompt_text_option(
                "Extensions",
                "Comma-separated extensions (blank = all):",
                current_exts,
                ".py, .ts",
                lambda v: setattr(opts, "allowed_extensions", {e if e.startswith(".") else f".{e}" for e in split_csv_patterns(v)} or None),
            )
        elif option_id == "workers":
            self._prompt_text_option("Workers", "Parallel git blame threads:", str(opts.workers), "16", lambda v: setattr(opts, "workers", max(1, int(v.strip())) if v.strip().isdigit() else 16))
        elif option_id == "top":
            self._prompt_text_option("Top N", "Max contributors (0 = all):", str(opts.top_n), "0", lambda v: setattr(opts, "top_n", int(v.strip()) if v.strip().isdigit() else 0), requires_reanalysis=False)
        elif option_id == "saveplot":
            self._prompt_text_option("Save Plot", "Filename or full path (blank = auto):", opts.save_plot_path, "chart.png", lambda v: setattr(opts, "save_plot_path", v.strip()), requires_reanalysis=False)
        elif option_id == "savedir":
            self._prompt_save_dir()
        elif option_id == "startup_mode":
            self._prompt_startup_mode()
        elif option_id == "startup_dir":
            self._prompt_startup_dir()
