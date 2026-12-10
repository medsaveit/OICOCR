"""
Gemini cost tracking: converts token usage into INR and keeps a CSV log.

The log lives at logs/ocr_cost.csv (one row per Gemini call).
Run `python cost_report.py` to see totals per file.
"""

import csv
import os
from datetime import datetime

from config.config import (
    GEMINI_INPUT_USD_PER_M,
    GEMINI_OUTPUT_USD_PER_M,
    USD_TO_INR,
)

COST_LOG = os.path.join("logs", "ocr_cost.csv")
HEADER = ["timestamp", "file_name", "status", "input_tokens", "output_tokens", "cost_inr"]


def cost_inr(input_tokens, output_tokens):
    usd = (
        input_tokens * GEMINI_INPUT_USD_PER_M
        + output_tokens * GEMINI_OUTPUT_USD_PER_M
    ) / 1_000_000
    return usd * USD_TO_INR


def append_cost_log(file_name, status, input_tokens, output_tokens, cost):
    os.makedirs(os.path.dirname(COST_LOG), exist_ok=True)
    is_new = not os.path.exists(COST_LOG)
    with open(COST_LOG, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(HEADER)
        writer.writerow(
            [
                datetime.now().isoformat(timespec="seconds"),
                file_name,
                status,
                input_tokens,
                output_tokens,
                f"{cost:.4f}",
            ]
        )


def read_cost_log():
    if not os.path.exists(COST_LOG):
        return []
    with open(COST_LOG, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
