import re


POLICY_SCHEDULE_TYPE = "POLICY_SCHEDULE"


def _has_value(val):
    """True if a string field has real content (not blank and not '0')."""
    return str(val or "").strip() not in ("", "0")


def _to_number(val):
    try:
        return float(str(val or 0).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _is_true(val):
    return str(val).strip().lower() in ("1", "true", "yes", "y")


def normalize_pa_capital(data):
    """
    PA Capital (personal accident) cover: its per-member amounts must not be saved.
    When the flag is set, every member's sum_insured is replaced by the header-level
    'Sum Insured' from the top of the policy. Returns True when the rule was applied.

    Only runs on a dict with the flag set; leaves every other document untouched.
    """
    if not isinstance(data, dict) or not _is_true(data.get("pa_capital_present")):
        return False

    header_sum = _to_number(data.get("sum_insured"))
    if header_sum <= 0:
        # Leave the data as-is; validate_policy_data will reject it for missing sum_insured
        return True

    for member in data.get("policy_members") or []:
        if isinstance(member, dict):
            member["sum_insured"] = int(header_sum)
    return True


def validate_policy_data(data):
    """
    Decide whether an OCR result is a real policy schedule that can be saved.

    Returns (True, None) when valid, otherwise (False, reason).
    Two independent checks:
      1. Gemini must classify the document as POLICY_SCHEDULE.
      2. Core policy fields must be present (members, number, period, amount).
    """
    if not isinstance(data, dict):
        return False, "OCR returned no usable data"

    doc_type = re.sub(r"[\s\-]+", "_", str(data.get("document_type") or "").strip().upper())
    if doc_type != POLICY_SCHEDULE_TYPE:
        return False, f"Not a policy schedule (document_type={doc_type or 'missing'})"

    missing = []

    if not _has_value(data.get("policy_no")):
        missing.append("policy_no")
    if not _has_value(data.get("policy_from")):
        missing.append("policy_from")
    if not _has_value(data.get("policy_to")):
        missing.append("policy_to")

    members = data.get("policy_members") or []
    has_member = any(
        isinstance(m, dict) and _has_value(m.get("name_of_Person")) for m in members
    )
    if not has_member:
        missing.append("policy_members")

    if _to_number(data.get("gross_premium")) <= 0 and _to_number(data.get("sum_insured")) <= 0:
        missing.append("gross_premium/sum_insured")

    if missing:
        return False, "Missing required fields: " + ", ".join(missing)

    return True, None
