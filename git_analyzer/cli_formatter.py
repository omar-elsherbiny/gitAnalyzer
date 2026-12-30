"""
Terminal report formatting using Rich.

Shared by both the interactive TUI (build_report) and the static CLI (--cli):
- Overview panel with repo info and Branch / Dates / Analyzed metadata
- Responsive summary cards (4-across -> 2x2 -> stacked)
- Full-width non-wrapping language breakdown bar
- Folder code volume table and contributor ownership table
"""

from typing import Optional

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .models import LanguageStats, RepoSummary

console = Console()


# ---------------------------------------------------------------------------
# Small Formatting Helpers
# ---------------------------------------------------------------------------

def format_number(value: int) -> str:
    """Format an integer with thousands separators."""
    return f"{value:,}"


def render_mini_bar(ratio: float, width: int = 10, fill_char: str = "█", empty_char: str = "░") -> str:
    """Render a compact horizontal bar for a ratio clamped to [0.0, 1.0]."""
    clamped = max(0.0, min(1.0, ratio))
    filled_cols = int(round(clamped * width))
    empty_cols = width - filled_cols
    return f"{fill_char * filled_cols}{empty_char * empty_cols}"


# ---------------------------------------------------------------------------
# Report Section Builders
# ---------------------------------------------------------------------------

def build_header_panel(summary: RepoSummary, filter_desc: Optional[str] = None, width: int = 120) -> Panel:
    """Build the top Repository Overview panel (2-column when wide, stacked when narrow)."""
    left_info = Text()
    left_info.append(summary.repo_name, style="bold cyan")
    left_info.append(f"\n{summary.repo_path}\n", style="dim")
    left_info.append("● ", style="dim")
    left_info.append(summary.head_hash or "none", style="cyan" if summary.head_hash else "dim")

    if summary.head_message:
        max_msg_len = max(24, min(58, width - 48))
        trimmed_msg = summary.head_message[:max_msg_len] + ("…" if len(summary.head_message) > max_msg_len else "")
        left_info.append(" — ", style="dim")
        left_info.append(trimmed_msg)

    if summary.first_commit_date and summary.last_commit_date:
        start_date = summary.first_commit_date.strftime("%Y-%m-%d")
        end_date = summary.last_commit_date.strftime("%Y-%m-%d")
        date_span = f"{start_date} → {end_date}"
    else:
        date_span = "All time"

    analyzed_status = (
        "[yellow]Skipped (no-blame)[/yellow]"
        if summary.blame_skipped
        else f"[green]{summary.blamed_files_count}[/green] [dim]of {summary.total_files_count} files[/dim]"
    )

    if width >= 82:
        metadata_table = Table.grid(padding=(0, 2))
        metadata_table.add_column(justify="right", style="dim", no_wrap=True)
        metadata_table.add_column(justify="left", no_wrap=True)
        metadata_table.add_row("Branch", Text(summary.current_branch, style="bold green"))
        metadata_table.add_row("Dates", date_span)
        metadata_table.add_row("Analyzed", analyzed_status)

        layout = Table.grid(expand=True, padding=(0, 2))
        layout.add_column(justify="left", ratio=1)
        layout.add_column(justify="right", no_wrap=True)
        layout.add_row(left_info, metadata_table)
        body = layout
    else:
        narrow_meta = Text()
        narrow_meta.append("\nBranch: ", style="bold")
        narrow_meta.append(summary.current_branch, style="green")
        narrow_meta.append("  │  ", style="dim")
        narrow_meta.append("Analyzed: ", style="bold")
        narrow_meta.append_text(Text.from_markup(analyzed_status))
        narrow_meta.append("\nDates:  ", style="bold")
        narrow_meta.append(date_span)
        left_info.append_text(narrow_meta)
        body = left_info

    return Panel(
        body,
        title="[bold magenta]⚡ GitAnalyzer • Repository Overview[/bold magenta]",
        title_align="left",
        border_style="cyan",
        box=box.ROUNDED,
        padding=(0, 2),
    )


def build_summary_cards(summary: RepoSummary, width: int):
    """Build the 4 headline stat cards, reflowing 4 -> 2x2 -> stacked by width."""
    contributor_count = len(summary.contributors)
    commits_card = Panel(
        f"[bold cyan]{format_number(summary.total_commits)}[/bold cyan]\n"
        f"[dim]across {contributor_count} contributor{'s' if contributor_count != 1 else ''}[/dim]",
        title="[bold]Total Commits[/bold]",
        border_style="blue",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    net_color = "green" if summary.total_net_lines >= 0 else "red"
    net_sign = "+" if summary.total_net_lines >= 0 else ""
    churn_card = Panel(
        f"[green]+{format_number(summary.total_additions)}[/green]  [dim]/[/dim]  "
        f"[red]-{format_number(summary.total_deletions)}[/red]\n"
        f"[dim]Net: [{net_color}]{net_sign}{format_number(summary.total_net_lines)}[/{net_color}][/dim]",
        title="[bold]Lines Changed[/bold]",
        border_style="green",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    loc_card = Panel(
        f"[bold magenta]{format_number(summary.total_current_lines)}[/bold magenta]\n"
        f"[dim]lines in tracked code[/dim]",
        title="[bold]Lines of Code[/bold]",
        border_style="magenta",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    if summary.contributors:
        top_author = max(summary.contributors.values(), key=lambda c: c.commits)
        commit_word = "commit" if top_author.commits == 1 else "commits"
        top_body = Text.assemble(
            (top_author.name[:16], "bold"),
            (f"\n{format_number(top_author.commits)} {commit_word}", "dim"),
        )
    else:
        top_body = Text("None", style="dim")

    top_contributor_card = Panel(
        top_body,
        title="[bold]Top Contributor[/bold]",
        border_style="yellow",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    if width >= 100:
        grid = Table.grid(expand=True, padding=(0, 1))
        for _ in range(4):
            grid.add_column(justify="center", ratio=1)
        grid.add_row(commits_card, churn_card, loc_card, top_contributor_card)
        return grid
    if width >= 58:
        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(justify="center", ratio=1)
        grid.add_column(justify="center", ratio=1)
        grid.add_row(commits_card, churn_card)
        grid.add_row(loc_card, top_contributor_card)
        return grid
    return Group(commits_card, churn_card, loc_card, top_contributor_card)


def build_language_distribution(summary: RepoSummary, bar_width: int = 55) -> Optional[Panel]:
    """Build a full-width, single-row language bar inside a rounded panel."""
    if not summary.language_stats or summary.total_current_lines == 0:
        return None

    total_lines = summary.total_current_lines
    visible_languages = []
    other_lines = 0

    for language in summary.language_stats:
        percent = (language.lines / total_lines) * 100
        if percent >= 1.2 or len(visible_languages) < 5:
            visible_languages.append((language, percent))
        else:
            other_lines += language.lines

    if other_lines > 0:
        other_percent = (other_lines / total_lines) * 100
        visible_languages.append((LanguageStats(name="Other", color="#8b949e", lines=other_lines), other_percent))

    # Give every visible language at least 1 col, then adjust the widest bar to match bar_width exactly.
    segment_widths = [max(1, int(round((pct / 100.0) * bar_width))) for _, pct in visible_languages]
    overflow = sum(segment_widths) - bar_width
    while overflow > 0:
        widest_idx = max(range(len(segment_widths)), key=lambda i: segment_widths[i])
        if segment_widths[widest_idx] <= 1:
            break
        segment_widths[widest_idx] -= 1
        overflow -= 1
    if overflow < 0 and segment_widths:
        widest_idx = max(range(len(segment_widths)), key=lambda i: segment_widths[i])
        segment_widths[widest_idx] += -overflow

    bar_line = Text(no_wrap=True)
    legend_parts = []
    for (language, percent), seg_width in zip(visible_languages, segment_widths):
        bar_line.append("█" * seg_width, style=language.color)
        legend_parts.append(
            f"[{language.color}]●[/{language.color}] [bold]{language.name}[/bold] [dim]{percent:4.1f}%[/dim]"
        )

    return Panel(
        Group(bar_line, Text.from_markup("   ".join(legend_parts))),
        title="[bold cyan]💻 Languages[/bold cyan]",
        title_align="left",
        border_style="bright_black",
        box=box.ROUNDED,
        padding=(1, 2),
    )


def build_folder_distribution(summary: RepoSummary, max_folders: int = 6) -> Optional[Table]:
    """Build the rounded folder code-volume breakdown table."""
    if not summary.folder_stats or summary.total_current_lines == 0:
        return None

    table = Table(
        title="[bold cyan]📂 Code Volume by Folder[/bold cyan]",
        title_style="not italic",
        title_justify="left",
        header_style="bold cyan",
        border_style="bright_black",
        box=box.ROUNDED,
        show_lines=False,
        expand=True,
    )
    table.add_column("Folder", justify="left", ratio=3)
    table.add_column("Files", justify="right", style="cyan", ratio=1)
    table.add_column("Lines of Code", justify="right", style="magenta", ratio=2)
    table.add_column("Share", justify="right", ratio=2)

    total_lines = summary.total_current_lines
    top_folders = summary.folder_stats[:max_folders]
    remaining_folders = summary.folder_stats[max_folders:]

    for folder in top_folders:
        share_ratio = folder.lines / total_lines if total_lines > 0 else 0.0
        bar = render_mini_bar(share_ratio, width=10)
        table.add_row(
            Text(folder.folder_path, style="bold"),
            format_number(folder.files_count),
            format_number(folder.lines),
            f"{share_ratio * 100:5.1f}% [cyan]{bar}[/cyan]",
        )

    other_lines = sum(folder.lines for folder in remaining_folders)
    if other_lines > 0:
        other_files = sum(folder.files_count for folder in remaining_folders)
        other_ratio = other_lines / total_lines
        other_bar = render_mini_bar(other_ratio, width=10)
        table.add_row(
            f"[dim]Other ({len(remaining_folders)} folders)[/dim]",
            format_number(other_files),
            format_number(other_lines),
            f"[dim]{other_ratio * 100:5.1f}% {other_bar}[/dim]",
        )

    return table


def build_contributors_table(
    summary: RepoSummary,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
    width: int = 120,
):
    """Build the contributor breakdown table, switching to compact columns below 90 cols."""
    if not summary.contributors:
        return Text.from_markup("[yellow]No contributors found for the specified filters.[/yellow]")

    sort_key_map = {
        "commits": lambda c: c.commits,
        "additions": lambda c: c.additions,
        "deletions": lambda c: c.deletions,
        "net": lambda c: c.net_lines,
        "lines": lambda c: c.current_lines,
        "churn": lambda c: c.churn,
    }
    sort_key = sort_key_map.get(sort_by, lambda c: c.commits)
    ranked_contributors = sorted(summary.contributors.values(), key=sort_key, reverse=True)
    total_contributors = len(ranked_contributors)
    visible_contributors = ranked_contributors[:top_n] if top_n else ranked_contributors

    is_compact = width < 90
    table = Table(
        title="[bold cyan]👤 Contributor Breakdown & Code Ownership[/bold cyan]",
        title_style="not italic",
        title_justify="left",
        header_style="bold cyan",
        border_style="bright_black",
        box=box.ROUNDED,
        show_lines=False,
        expand=True,
    )

    if is_compact:
        table.add_column("Contributor", justify="left", ratio=2)
        table.add_column("Commits", justify="right", style="cyan", ratio=1)
        table.add_column("+", justify="right", style="green", ratio=1)
        table.add_column("-", justify="right", style="red", ratio=1)
        table.add_column("Lines", justify="right", style="magenta", ratio=1)
    else:
        table.add_column("#", justify="right", style="dim", width=4)
        table.add_column("Contributor", justify="left", ratio=2)
        table.add_column("Commits", justify="right", style="cyan", ratio=2)
        table.add_column("Added (+)", justify="right", style="green", ratio=1)
        table.add_column("Deleted (-)", justify="right", style="red", ratio=1)
        table.add_column("Net", justify="right", ratio=1)
        table.add_column("HEAD Lines", justify="right", style="magenta", ratio=2)
        table.add_column("Active", justify="center", style="dim", min_width=15, no_wrap=True)

    total_commits = max(1, summary.total_commits)
    total_lines = max(1, summary.total_current_lines)

    for rank, contributor in enumerate(visible_contributors, start=1):
        commit_pct = (contributor.commits / total_commits) * 100
        added_cell = f"+{format_number(contributor.additions)}"
        deleted_cell = f"-{format_number(contributor.deletions)}"

        if is_compact:
            lines_cell = "[dim]N/A[/dim]" if summary.blame_skipped else format_number(contributor.current_lines)
            table.add_row(
                Text(contributor.name[:22], style="bold"),
                f"{format_number(contributor.commits)} [dim]({commit_pct:.0f}%)[/dim]",
                added_cell,
                deleted_cell,
                lines_cell,
            )
            continue

        commit_bar = render_mini_bar(contributor.commits / total_commits, width=8)
        commits_cell = f"{format_number(contributor.commits)} [dim]({commit_pct:4.1f}%)[/dim] [blue]{commit_bar}[/blue]"

        net_value = contributor.net_lines
        net_sign = "+" if net_value >= 0 else ""
        net_color = "green" if net_value >= 0 else "red"
        net_cell = f"[{net_color}]{net_sign}{format_number(net_value)}[/{net_color}]"

        if summary.blame_skipped:
            ownership_cell = "[dim]N/A[/dim]"
        else:
            line_ratio = contributor.current_lines / total_lines if summary.total_current_lines > 0 else 0.0
            line_bar = render_mini_bar(line_ratio, width=8)
            ownership_cell = (
                f"{format_number(contributor.current_lines)} "
                f"[dim]({line_ratio * 100:4.1f}%)[/dim] [magenta]{line_bar}[/magenta]"
            )

        author_cell = Text(contributor.name, style="bold")
        if contributor.email:
            author_cell.append(f"\n{contributor.email}", style="dim")

        active_span = (
            f"{contributor.first_commit_date.strftime('%Y/%m')}–{contributor.last_commit_date.strftime('%Y/%m')}"
            if contributor.first_commit_date and contributor.last_commit_date
            else "—"
        )

        table.add_row(
            str(rank),
            author_cell,
            commits_cell,
            added_cell,
            deleted_cell,
            net_cell,
            ownership_cell,
            active_span,
        )

    if top_n and total_contributors > top_n:
        overflow_note = Text.from_markup(
            f"[dim]Showing top {top_n} of {total_contributors} contributors (sorted by {sort_by}). Use --top to show more.[/dim]"
        )
        return Group(table, overflow_note)
    return table


def build_report(
    summary: RepoSummary,
    filter_desc: Optional[str] = None,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
    width: int = 120,
) -> Group:
    """Assemble the full report as a single Rich renderable."""
    sections = [
        build_header_panel(summary, filter_desc, width=width),
        Text(""),
        build_summary_cards(summary, width),
        Text(""),
    ]
    # Subtract panel borders (2) and horizontal padding (4) so the bar fits on one row.
    languages_panel = build_language_distribution(summary, bar_width=max(20, width - 6))
    if languages_panel is not None:
        sections.extend([languages_panel, Text("")])

    folders_table = build_folder_distribution(summary)
    if folders_table is not None:
        sections.extend([folders_table, Text("")])

    sections.append(build_contributors_table(summary, sort_by=sort_by, top_n=top_n, width=width))
    return Group(*sections)


# ---------------------------------------------------------------------------
# Static CLI Print Wrappers
# ---------------------------------------------------------------------------

def print_header(summary: RepoSummary, filter_desc: Optional[str] = None):
    """Print the Repository Overview header panel."""
    console.print(build_header_panel(summary, filter_desc, width=console.size.width))


def print_summary_cards(summary: RepoSummary):
    """Print the 4 headline stat cards."""
    console.print(build_summary_cards(summary, console.size.width))
    console.print()


def print_language_distribution(summary: RepoSummary, bar_width: Optional[int] = None):
    """Print the rounded language distribution panel."""
    if bar_width is None:
        bar_width = max(20, console.size.width - 6)
    languages_panel = build_language_distribution(summary, bar_width=bar_width)
    if languages_panel is not None:
        console.print(languages_panel)
        console.print()


def print_folder_distribution(summary: RepoSummary, max_folders: int = 6):
    """Print the folder code-volume table."""
    folders_table = build_folder_distribution(summary, max_folders=max_folders)
    if folders_table is not None:
        console.print(folders_table)
        console.print()


def print_contributors_table(
    summary: RepoSummary,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
):
    """Print the contributor breakdown and ownership table."""
    console.print(build_contributors_table(summary, sort_by=sort_by, top_n=top_n, width=console.size.width))
    console.print()


def print_footer_tips(plot_requested: bool):
    """Print helpful CLI flag reminders at the end of a static CLI run."""
    tips = []
    if not plot_requested:
        tips.append("Pass [bold green]--plot[/bold green] (or [bold green]-p[/bold green]) to view the graphical contributions chart.")
        tips.append("Pass [bold cyan]--save-plot <file.png>[/bold cyan] to export chart without opening a window.")

    tips.append("Use [bold]--sort <commits|additions|deletions|lines|net>[/bold] to reorder the contributor table.")
    tips.append("Use [bold]-i 'tests/*' 'docs/*'[/bold] to skip files or directories from analysis.")
    tips.append("Use [bold]--no-blame[/bold] for instant analysis on massive codebases.")

    tip_text = "\n".join(f"• {tip}" for tip in tips)
    console.print(Panel(tip_text, title="[dim]Tips & Options[/dim]", border_style="dim", box=box.ROUNDED, padding=(0, 1)))
