"""
Read the policy period straight from the PDF text.

The schedule states the period as:
    FROM 00:00 ON 27/12/2026 TO MIDNIGHT OF 26/12/2027
The years printed in the document are the source of truth, so this reads them
directly instead of relying on the model's output.
"""

import re
from datetime import datetime

import pymupdf

from config.logger import get_logger

log = get_logger("pdf_period")

PERIOD_PATTERN = re.compile(
    r"FROM\s+\d{1,2}:\d{2}\s+ON\s+(\d{2}/\d{2}/\d{4})\s+TO\s+MIDNIGHT\s+OF\s+(\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)

# The period is on the first page; checking two pages covers layouts that spill over.
PAGES_TO_SCAN = 2


def _to_iso(text):
    return datetime.strptime(text, "%d/%m/%Y").strftime("%Y-%m-%d")


def extract_policy_period(pdf_path):
    """
    Return (policy_from, policy_to) as YYYY-MM-DD strings, or None when the
    period line is not found in the PDF text (for example scanned pages).
    """
    try:
        with pymupdf.open(pdf_path) as doc:
            text = " ".join(page.get_text() for page in doc[:PAGES_TO_SCAN])
    except Exception:
        log.warning(f"Could not read PDF text for period: {pdf_path}", exc_info=True)
        return None

    # Collapse line breaks so the pattern matches regardless of layout wrapping
    text = re.sub(r"\s+", " ", text)
    match = PERIOD_PATTERN.search(text)
    if not match:
        return None

    start, end = match.groups()
    return _to_iso(start), _to_iso(end)
