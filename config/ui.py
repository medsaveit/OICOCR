"""
Terminal UI helpers (rich) for the OCR pipeline.

Keep all console styling here so the workers only call small functions.
"""

import sys
import time
from datetime import datetime

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

# Windows consoles often default to cp1252, which cannot draw symbols like
# ✔ → ↷. Switch stdout to UTF-8 so the status icons always render.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass


def _enable_windows_vt():
    """Turn on ANSI colour processing for this console (Windows only).

    Without it, colour codes show up as raw text like "1;96m" and eat columns,
    which breaks every table line.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        for std_handle in (-11, -12):  # stdout, stderr
            handle = kernel32.GetStdHandle(std_handle)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # VT processing
    except Exception:
        pass


_enable_windows_vt()

# Let rich auto-detect the console (legacy mode is chosen if VT is unavailable).
console = Console()

# Internal status -> what the operator sees (matches the DB wording)
DISPLAY_STATUS = {
    "PENDING": "PENDING",
    "PROCESSING": "PROCESSING",
    "SUCCESS": "COMPLETED",
    "FAILED": "FAILED",
    "SKIPPED": "SKIPPED",
}
STATUS_STYLE = {
    "PENDING": "dim",
    "PROCESSING": "bold bright_cyan",
    "SUCCESS": "bold green",
    "FAILED": "bold red",
    "SKIPPED": "bold yellow",
}
STATUS_ICON = {
    "PENDING": "○",
    "PROCESSING": "⟳",
    "SUCCESS": "✔",
    "FAILED": "✘",
    "SKIPPED": "↷",
}

# The live table shows only the latest rows so it always fits the terminal height
# (a live table taller than the screen cannot be redrawn in place).
LIVE_WINDOW = 10


def count_rows(data):
    """Number of DB rows one OCR result will create (agent, members, nominees, covers, history)."""
    if not isinstance(data, dict):
        return 0

    total = 0
    agent = data.get("agent_broker_details")
    if isinstance(agent, dict) and any(str(v or "").strip() for v in agent.values()):
        total += 1

    for key in (
        "policy_members",
        "nominee_details",
        "optional_covers",
        "policy_history_data",
    ):
        total += sum(1 for item in (data.get(key) or []) if isinstance(item, dict))

    return total


def startup_panel(mode, model, timeout, rate_limit):
    """Startup card shown once when the OCR worker starts."""
    # Header: brand on the left, live status badge pinned to the right corner
    brand = Text("◆ OICOCR · OCR PIPELINE", style="bold bright_cyan")
    badge = Text.assemble(
        ("● ONLINE", "bold bright_green"),
        ("  ·  ", "dim"),
        (str(model), "bold #a78bfa"),
    )
    header = Table.grid(expand=True)
    header.add_column(justify="left", ratio=1)
    header.add_column(justify="right", no_wrap=True)
    header.add_row(brand, badge)

    # Settings as a one-row table: styled headers, value row below
    tiles = [
        ("MODE", mode),
        ("MODEL", model),
        ("TIMEOUT", f"{timeout}s / file"),
        ("RATE LIMIT", f"{rate_limit}s / call"),
        ("STARTED", datetime.now().strftime("%H:%M:%S")),
    ]
    row = Table(
        box=box.ROUNDED,
        header_style="bold bright_cyan",
        border_style="dim",
        show_edge=True,
    )
    for label, _ in tiles:
        row.add_column(label, justify="left", no_wrap=True)
    row.add_row(*[Text(value, style="bold bright_white") for _, value in tiles])

    console.print(Group(header, Text(""), row))


def rule(text):
    console.rule(f"[bold]{escape(text)}[/]", style="cyan")


def notice(icon, text, style="cyan"):
    """One-line status message (e.g. a new mailbox PDF)."""
    console.print(f"[{style}]{icon}[/] {escape(text)}")


# ---------------- live batch table ----------------


class BatchTable:
    """
    One live table per batch. Every file is a row that changes in place:
    PROCESSING (with live step + elapsed time) -> COMPLETED / FAILED.
    A row is added only when its file starts processing.
    """

    def __init__(self, total):
        self.total = total
        self.rows = {}
        self.current = None
        self.live = Live(
            get_renderable=self._render,
            console=console,
            refresh_per_second=4,
            transient=False,
        )

    def begin(self, index, file_name):
        self.current = index
        self.rows[index] = {
            "file": file_name,
            "status": "PROCESSING",
            "step": "Starting",
            "rows": None,
            "seconds": None,
            "started": time.monotonic(),
            "tokens": None,
            "cost": None,
            "reason": None,
        }

    def set_step(self, text):
        if self.current in self.rows:
            self.rows[self.current]["step"] = text

    def finish(self, index, status, rows, seconds, cost, tokens, reason):
        row = self.rows[index]
        row.update(
            status=status,
            step="",
            rows=rows,
            seconds=seconds,
            cost=cost,
            tokens=tokens,
            reason=reason,
        )
        if self.current == index:
            self.current = None

    def _render(self):
        table = Table(
            title=f"[bold]Batch · {len(self.rows)}/{self.total} started[/]",
            box=box.ROUNDED,
            header_style="bold bright_cyan",
            border_style="dim",
        )
        table.add_column("#", justify="right", style="dim")
        table.add_column("File", no_wrap=True, style="bold #7dd3fc")
        table.add_column("Status", justify="center", no_wrap=True)
        table.add_column("Rows", justify="right")
        table.add_column("Time", justify="right")
        table.add_column("Tokens", justify="right")
        table.add_column("Cost", justify="right")
        table.add_column("Step", no_wrap=True, min_width=10)
        table.add_column("Reason", max_width=40, no_wrap=True, overflow="ellipsis")

        for index in sorted(self.rows)[-LIVE_WINDOW:]:
            r = self.rows[index]
            status = r["status"]
            if status == "PROCESSING" and r["started"] is not None:
                seconds = time.monotonic() - r["started"]
            else:
                seconds = r["seconds"]

            tokens = f"{r['tokens'][0]:,}/{r['tokens'][1]:,}" if r["tokens"] else "—"
            table.add_row(
                str(index),
                Text(r["file"]),
                Text(
                    f"{STATUS_ICON[status]} {DISPLAY_STATUS[status]}",
                    style=STATUS_STYLE[status],
                ),
                str(r["rows"]) if r["rows"] is not None else "—",
                f"{seconds:.1f}s" if seconds is not None else "—",
                tokens,
                f"₹{r['cost']:.2f}" if r["cost"] is not None else "—",
                Text(r["step"], style="yellow") if status == "PROCESSING" else Text(""),
                Text(r["reason"] or "", style="red"),
            )
        return table


_active = None  # the batch table currently on screen


def start_batch(total):
    global _active
    _active = BatchTable(total)
    _active.live.start()


def begin_file(index, file_name):
    """Add this file's row and start showing its progress."""
    if _active:
        _active.begin(index, file_name)


def step(text):
    """Update the Step cell of the file being processed."""
    if _active:
        _active.set_step(text)


def finish_file(index, status, rows, seconds, cost=None, tokens=None, reason=None):
    if _active:
        _active.finish(index, status, rows, seconds, cost, tokens, reason)


def stop_batch():
    global _active
    if _active:
        _active.live.stop()
        _active = None


def totals_bar(results):
    """One summary bar for a finished batch or run. results: list of dicts."""
    if not results:
        return

    ok = sum(r["status"] == "SUCCESS" for r in results)
    failed = sum(r["status"] == "FAILED" for r in results)
    skipped = sum(r["status"] == "SKIPPED" for r in results)
    rows_saved = sum(r["rows"] for r in results if r["status"] == "SUCCESS")
    seconds = sum(r["seconds"] for r in results)
    cost_total = sum(r.get("cost") or 0 for r in results)

    totals = (
        f"[green]✔ {ok} completed[/] · "
        f"[red]✘ {failed} failed[/] · "
        f"[yellow]↷ {skipped} skipped[/] · "
        f"[cyan]{rows_saved} rows[/] · "
        f"[magenta]₹{cost_total:.2f}[/] · "
        f"[dim]{seconds:.1f}s[/]"
    )
    console.print(
        Panel(
            totals,
            border_style="green" if failed == 0 else "red",
            box=box.ROUNDED,
            expand=False,
        )
    )
