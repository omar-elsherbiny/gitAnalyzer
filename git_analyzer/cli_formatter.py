"""
Terminal UI formatting and reporting using Rich.
Provides GitHub-inspired CLI tables, summary cards, language distribution bars,
and VSCodeCounter-style folder code breakdowns with sleek rounded cards.
"""

from typing import Optional

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .models import LanguageStats, RepoSummary

console = Console()


def format_number(n: int) -> str:
    """Format integer with thousands separator."""
    return f"{n:,}"


def render_mini_bar(ratio: float, width: int = 10, fill_char: str = "█", empty_char: str = "░") -> str:
    """Render a compact horizontal bar string based on a ratio between 0.0 and 1.0."""
    ratio = max(0.0, min(1.0, ratio))
    filled_len = int(round(ratio * width))
    empty_len = width - filled_len
    return f"{fill_char * filled_len}{empty_char * empty_len}"


def build_header_panel(summary: RepoSummary, filter_desc: Optional[str] = None, width: int = 120) -> Panel:
    """Build top-level repository overview panel with balanced repo info and metadata."""
    left = Text()
    left.append(summary.repo_name, style="bold cyan")
    left.append(f"\n{summary.repo_path}\n", style="dim")
    left.append("● ", style="dim")
    if summary.head_hash:
        left.append(summary.head_hash, style="cyan")
    else:
        left.append("none", style="dim")
    if summary.head_message:
        max_msg = max(24, min(58, width - 48))
        msg = summary.head_message[:max_msg] + ("…" if len(summary.head_message) > max_msg else "")
        left.append(" — ", style="dim")
        left.append(msg)

    date_range_str = "All time"
    if summary.first_commit_date and summary.last_commit_date:
        d1 = summary.first_commit_date.strftime("%Y-%m-%d")
        d2 = summary.last_commit_date.strftime("%Y-%m-%d")
        date_range_str = f"{d1} → {d2}"

    blame_status = (
        "[yellow]Skipped (no-blame)[/yellow]"
        if summary.blame_skipped
        else f"[green]{summary.blamed_files_count}[/green] [dim]of {summary.total_files_count} files[/dim]"
    )

    if width >= 82:
        meta = Table.grid(padding=(0, 2))
        meta.add_column(justify="right", style="dim", no_wrap=True)
        meta.add_column(justify="left", no_wrap=True)
        meta.add_row("Branch", Text(summary.current_branch, style="bold green"))
        meta.add_row("Dates", date_range_str)
        meta.add_row("Analyzed", blame_status)

        grid = Table.grid(expand=True, padding=(0, 2))
        grid.add_column(justify="left", ratio=1)
        grid.add_column(justify="right", no_wrap=True)
        grid.add_row(left, meta)
        body = grid
    else:
        meta_narrow = Text()
        meta_narrow.append("\nBranch: ", style="bold")
        meta_narrow.append(summary.current_branch, style="green")
        meta_narrow.append("  │  ", style="dim")
        meta_narrow.append("Analyzed: ", style="bold")
        meta_narrow.append_text(Text.from_markup(blame_status))
        meta_narrow.append("\nDates:  ", style="bold")
        meta_narrow.append(date_range_str)
        left.append_text(meta_narrow)
        body = left

    return Panel(
        body,
        title="[bold magenta]⚡ GitAnalyzer • Repository Overview[/bold magenta]",
        title_align="left",
        border_style="cyan",
        box=box.ROUNDED,
        padding=(0, 2),
    )


def build_summary_cards(summary: RepoSummary, width: int):
    """Build high-level statistics cards, reflowing 4 -> 2x2 -> 1 by width."""
    n_c = len(summary.contributors)
    p1 = Panel(
        f"[bold cyan]{format_number(summary.total_commits)}[/bold cyan]\n[dim]across {n_c} contributor{'s' if n_c != 1 else ''}[/dim]",
        title="[bold]Total Commits[/bold]",
        border_style="blue",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    net_color = "green" if summary.total_net_lines >= 0 else "red"
    net_sign = "+" if summary.total_net_lines >= 0 else ""
    p2 = Panel(
        f"[green]+{format_number(summary.total_additions)}[/green]  [dim]/[/dim]  [red]-{format_number(summary.total_deletions)}[/red]\n[dim]Net: [{net_color}]{net_sign}{format_number(summary.total_net_lines)}[/{net_color}][/dim]",
        title="[bold]Lines Changed[/bold]",
        border_style="green",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    p3 = Panel(
        f"[bold magenta]{format_number(summary.total_current_lines)}[/bold magenta]\n[dim]lines in tracked code[/dim]",
        title="[bold]Lines of Code[/bold]",
        border_style="magenta",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    if summary.contributors:
        top_committer = max(summary.contributors.values(), key=lambda c: c.commits)
        cw = "commit" if top_committer.commits == 1 else "commits"
        p4_content = f"[bold]{top_committer.name[:16]}[/bold]\n[dim]{format_number(top_committer.commits)} {cw}[/dim]"
    else:
        p4_content = "[dim]None[/dim]"

    p4 = Panel(
        p4_content,
        title="[bold]Top Contributor[/bold]",
        border_style="yellow",
        box=box.ROUNDED,
        padding=(0, 1),
    )

    if width >= 100:
        table = Table.grid(expand=True, padding=(0, 1))
        for _ in range(4):
            table.add_column(justify="center", ratio=1)
        table.add_row(p1, p2, p3, p4)
        return table
    if width >= 58:
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(justify="center", ratio=1)
        table.add_column(justify="center", ratio=1)
        table.add_row(p1, p2)
        table.add_row(p3, p4)
        return table
    return Group(p1, p2, p3, p4)


def build_language_distribution(summary: RepoSummary, bar_width: int = 55) -> Optional[Panel]:
    """Build GitHub-style language bar inside a sleek rounded panel."""
    if not summary.language_stats or summary.total_current_lines == 0:
        return None

    total_lines = summary.total_current_lines
    legend_items = []
    top_languages = []
    other_lines = 0

    for lang in summary.language_stats:
        pct = (lang.lines / total_lines) * 100
        if pct >= 1.2 or len(top_languages) < 5:
            top_languages.append((lang, pct))
        else:
            other_lines += lang.lines

    if other_lines > 0:
        other_pct = (other_lines / total_lines) * 100
        top_languages.append((LanguageStats(name="Other", color="#8b949e", lines=other_lines), other_pct))

    # Ensure every visible language gets at least 1 col without exceeding bar_width.
    segs = [max(1, int(round((pct / 100.0) * bar_width))) for _, pct in top_languages]
    diff = sum(segs) - bar_width
    while diff > 0:
        # Trim 1 col at a time from the widest segment so tiny languages stay visible.
        widest = max(range(len(segs)), key=lambda i: segs[i])
        if segs[widest] <= 1:
            break
        segs[widest] -= 1
        diff -= 1
    if diff < 0 and segs:
        widest = max(range(len(segs)), key=lambda i: segs[i])
        segs[widest] += -diff

    bar_text = Text(no_wrap=True)
    for (lang, pct), seg_len in zip(top_languages, segs):
        bar_text.append("█" * seg_len, style=lang.color)
        legend_items.append(
            f"[{lang.color}]●[/{lang.color}] [bold]{lang.name}[/bold] [dim]{pct:4.1f}%[/dim]"
        )

    return Panel(
        Group(bar_text, Text.from_markup("   ".join(legend_items))),
        title="[bold cyan]💻 Languages[/bold cyan]",
        title_align="left",
        border_style="bright_black",
        box=box.ROUNDED,
        padding=(1, 2),
    )


def build_folder_distribution(summary: RepoSummary, max_folders: int = 6) -> Optional[Table]:
    """Build rounded VSCodeCounter-style folder breakdown table."""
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
    displayed = summary.folder_stats[:max_folders]
    other_lines = sum(f.lines for f in summary.folder_stats[max_folders:])
    other_files = sum(f.files_count for f in summary.folder_stats[max_folders:])

    for f in displayed:
        pct = (f.lines / total_lines) * 100 if total_lines > 0 else 0.0
        bar = render_mini_bar(f.lines / total_lines if total_lines > 0 else 0.0, width=10)
        table.add_row(
            f"[bold]{f.folder_path}[/bold]",
            format_number(f.files_count),
            format_number(f.lines),
            f"{pct:5.1f}% [cyan]{bar}[/cyan]",
        )

    if other_lines > 0:
        other_pct = (other_lines / total_lines) * 100
        other_bar = render_mini_bar(other_lines / total_lines, width=10)
        table.add_row(
            f"[dim]Other ({len(summary.folder_stats) - max_folders} folders)[/dim]",
            format_number(other_files),
            format_number(other_lines),
            f"[dim]{other_pct:5.1f}% {other_bar}[/dim]",
        )

    return table


def build_contributors_table(
    summary: RepoSummary,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
    width: int = 120,
):
    """Build rounded contributor breakdown table, switching to compact columns when narrow."""
    if not summary.contributors:
        return Text.from_markup("[yellow]No contributors found for the specified filters.[/yellow]")

    sort_keys = {
        "commits": lambda c: c.commits,
        "additions": lambda c: c.additions,
        "deletions": lambda c: c.deletions,
        "net": lambda c: c.net_lines,
        "lines": lambda c: c.current_lines,
        "churn": lambda c: c.churn,
    }
    key_func = sort_keys.get(sort_by, lambda c: c.commits)
    sorted_contribs = sorted(summary.contributors.values(), key=key_func, reverse=True)
    total_contributors = len(sorted_contribs)
    displayed_contribs = sorted_contribs[:top_n] if top_n else sorted_contribs

    compact = width < 90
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

    if compact:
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

    total_c = max(1, summary.total_commits)
    total_l = max(1, summary.total_current_lines)

    for idx, c in enumerate(displayed_contribs, start=1):
        c_pct = (c.commits / total_c) * 100
        adds_cell = f"+{format_number(c.additions)}"
        dels_cell = f"-{format_number(c.deletions)}"

        if compact:
            curr_cell = "[dim]N/A[/dim]" if summary.blame_skipped else format_number(c.current_lines)
            table.add_row(
                f"[bold]{c.name[:22]}[/bold]",
                f"{format_number(c.commits)} [dim]({c_pct:.0f}%)[/dim]",
                adds_cell,
                dels_cell,
                curr_cell,
            )
            continue

        c_bar = render_mini_bar(c.commits / total_c, width=8)
        commits_cell = f"{format_number(c.commits)} [dim]({c_pct:4.1f}%)[/dim] [blue]{c_bar}[/blue]"

        net_val = c.net_lines
        net_sign = "+" if net_val >= 0 else ""
        net_color = "green" if net_val >= 0 else "red"
        net_cell = f"[{net_color}]{net_sign}{format_number(net_val)}[/{net_color}]"

        if summary.blame_skipped:
            curr_lines_cell = "[dim]N/A[/dim]"
        else:
            l_pct = (c.current_lines / total_l) * 100 if summary.total_current_lines > 0 else 0.0
            l_bar = render_mini_bar((c.current_lines / total_l) if summary.total_current_lines > 0 else 0.0, width=8)
            curr_lines_cell = f"{format_number(c.current_lines)} [dim]({l_pct:4.1f}%)[/dim] [magenta]{l_bar}[/magenta]"

        name_cell = f"[bold]{c.name}[/bold]"
        if c.email:
            name_cell += f"\n[dim]{c.email}[/dim]"

        span = (
            f"{c.first_commit_date.strftime('%Y/%m')}–{c.last_commit_date.strftime('%Y/%m')}"
            if c.first_commit_date and c.last_commit_date
            else "—"
        )

        table.add_row(
            str(idx),
            name_cell,
            commits_cell,
            adds_cell,
            dels_cell,
            net_cell,
            curr_lines_cell,
            span,
        )

    if top_n and total_contributors > top_n:
        note = Text.from_markup(
            f"[dim]Showing top {top_n} of {total_contributors} contributors (sorted by {sort_by}). Use --top to show more.[/dim]"
        )
        return Group(table, note)
    return table


def build_report(
    summary: RepoSummary,
    filter_desc: Optional[str] = None,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
    width: int = 120,
) -> Group:
    """Build the entire report as one cohesive rounded-card Rich renderable."""
    parts = [
        build_header_panel(summary, filter_desc, width=width),
        Text(""),
        build_summary_cards(summary, width),
        Text(""),
    ]
    # Account for Panel border (2) + padding=(0, 2) (4) = 6 cols
    langs = build_language_distribution(summary, bar_width=max(20, width - 6))
    if langs is not None:
        parts.extend([langs, Text("")])
    folders = build_folder_distribution(summary)
    if folders is not None:
        parts.extend([folders, Text("")])
    parts.append(build_contributors_table(summary, sort_by=sort_by, top_n=top_n, width=width))
    return Group(*parts)


def print_header(summary: RepoSummary, filter_desc: Optional[str] = None):
    """Print top-level repository header panel."""
    console.print(build_header_panel(summary, filter_desc, width=console.size.width))


def print_summary_cards(summary: RepoSummary):
    """Print high-level statistics cards, reflowing 4 -> 2x2 -> 1 by terminal width."""
    console.print(build_summary_cards(summary, console.size.width))
    console.print()


def print_language_distribution(summary: RepoSummary, bar_width: Optional[int] = None):
    """Render GitHub-style continuous language distribution bar inside a rounded panel."""
    if bar_width is None:
        bar_width = max(20, console.size.width - 6)
    langs = build_language_distribution(summary, bar_width=bar_width)
    if langs is not None:
        console.print(langs)
        console.print()


def print_folder_distribution(summary: RepoSummary, max_folders: int = 6):
    """Render VSCodeCounter-style brief table showing the biggest folders and their lines of code."""
    folders = build_folder_distribution(summary, max_folders=max_folders)
    if folders is not None:
        console.print(folders)
        console.print()


def print_contributors_table(
    summary: RepoSummary,
    sort_by: str = "commits",
    top_n: Optional[int] = None,
):
    """Render table of contributors showing commits distribution, churn, and ownership."""
    console.print(build_contributors_table(summary, sort_by=sort_by, top_n=top_n, width=console.size.width))
    console.print()


def print_footer_tips(plot_requested: bool):
    """Print tips on CLI flags."""
    tips = []
    if not plot_requested:
        tips.append("Pass [bold green]--plot[/bold green] (or [bold green]-p[/bold green]) to view the graphical contributions chart.")
        tips.append("Pass [bold cyan]--save-plot <file.png>[/bold cyan] to export chart without opening a window.")

    tips.append("Use [bold]--sort <commits|additions|deletions|lines|net>[/bold] to reorder the contributor table.")
    tips.append("Use [bold]-i 'tests/*' 'docs/*'[/bold] to skip files or directories from analysis.")
    tips.append("Use [bold]--no-blame[/bold] for instant analysis on massive codebases.")

    tip_text = "\n".join(f"• {t}" for t in tips)
    console.print(Panel(tip_text, title="[dim]Tips & Options[/dim]", border_style="dim", box=box.ROUNDED, padding=(0, 1)))
