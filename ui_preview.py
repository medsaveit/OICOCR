"""
Preview the terminal UI with sample data.

Safe to run anytime: no database, no Gemini call, no files are written.

Usage (from the project folder):
    python ui_preview.py
"""

import time

from config.ui import (
    begin_file,
    finish_file,
    startup_panel,
    start_batch,
    step,
    stop_batch,
    totals_bar,
)

SAMPLES = [
    # file name, final status, rows, seconds, cost (INR), tokens (in, out), reason
    ("141500_48_2027_18784.pdf.pdf", "SUCCESS", 25, 22.3, 0.79, (7129, 2671), None),
    ("141500_48_2027_18785.pdf.pdf", "SUCCESS", 23, 22.0, 0.76, (7129, 2506), None),
    ("141200_48_2027_5297.pdf.pdf", "FAILED", 0, 9.4, 0.38, (7129, 600), "Not a policy schedule (NOT_POLICY)"),
]

STEPS = ["Uploading", "Waiting", "Extracting", "Parsing", "Validating", "Saving"]


def main():
    startup_panel("single run", "gemini-2.5-flash", 180, 10)

    start_batch(len(SAMPLES))
    results = []
    for index, (name, status, rows, seconds, cost, tokens, reason) in enumerate(SAMPLES, 1):
        begin_file(index, name)
        for text in STEPS:
            step(text)
            time.sleep(0.5)

        finish_file(index, status, rows, seconds, cost=cost, tokens=tokens, reason=reason)
        results.append(
            {
                "file_name": name,
                "status": status,
                "rows": rows,
                "seconds": seconds,
                "reason": reason,
                "cost": cost,
            }
        )
    stop_batch()
    totals_bar(results)


if __name__ == "__main__":
    main()
