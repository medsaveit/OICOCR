"""
Show Gemini OCR cost per file and the grand total, from logs/ocr_cost.csv.

Usage (from the project folder):
    python cost_report.py
"""

from collections import defaultdict

from rich import box
from rich.panel import Panel
from rich.table import Table

from app.ocr.cost import read_cost_log
from config.ui import console


def main():
    rows = read_cost_log()
    if not rows:
        console.print("[yellow]No cost data yet. Run ocr_main.py first.[/]")
        return

    per_file = defaultdict(lambda: {"calls": 0, "in": 0, "out": 0, "cost": 0.0, "last": ""})
    for r in rows:
        d = per_file[r["file_name"]]
        d["calls"] += 1
        d["in"] += int(r["input_tokens"])
        d["out"] += int(r["output_tokens"])
        d["cost"] += float(r["cost_inr"])
        d["last"] = r["timestamp"]

    table = Table(
        title="[bold]Gemini OCR cost per file[/]",
        box=box.ROUNDED,
        header_style="bold cyan",
        border_style="dim",
    )
    table.add_column("File", overflow="fold", style="bold #7dd3fc")
    table.add_column("Calls", justify="right")
    table.add_column("Input tokens", justify="right")
    table.add_column("Output tokens", justify="right")
    table.add_column("Cost", justify="right", style="magenta")
    table.add_column("Last run")

    for name, d in sorted(per_file.items(), key=lambda kv: kv[1]["last"]):
        table.add_row(
            name,
            str(d["calls"]),
            f"{d['in']:,}",
            f"{d['out']:,}",
            f"₹{d['cost']:.2f}",
            d["last"],
        )
    console.print(table)

    total_cost = sum(d["cost"] for d in per_file.values())
    total_calls = sum(d["calls"] for d in per_file.values())
    console.print(
        Panel(
            f"[bold magenta]Total ₹{total_cost:.2f}[/]   "
            f"[dim]{len(per_file)} file(s) · {total_calls} Gemini call(s)[/]",
            border_style="magenta",
            box=box.ROUNDED,
            expand=False,
        )
    )


if __name__ == "__main__":
    main()
