import os
import time
import shutil
import traceback
import threading

from google.genai.errors import ServerError

from config.config import (
    UPLOAD_DIR,
    PROCESSED_DIR,
    FAILED_DIR,
    CHECK_INTERVAL,
    MODEL_NAME,
    RATE_LIMIT_DELAY,
)
from config.logger import get_logger
from config.ui import (
    startup_panel,
    count_rows,
    start_batch,
    stop_batch,
    begin_file,
    finish_file,
    step,
    totals_bar,
    notice,
)

from app.db.database import (
    get_pending_bills,
    mark_completed,
    mark_failed,
    save_to_database,
    is_file_already_processed,
    insertProcessPDF,
    get_policy_statuses,
)

from app.ocr.gemini_client import extract_medical_bill
from app.ocr.validation import validate_policy_data, normalize_pa_capital
from app.ocr.pdf_period import extract_policy_period
from app.ocr.cost import cost_inr, append_cost_log
from app.email.email_sender import send_consolidated_failure_notification

log = get_logger("ocr_worker")

OCR_TIMEOUT_SECONDS = 180

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)
os.makedirs(FAILED_DIR, exist_ok=True)


def safe_move(src, dest_dir, filename):
    try:
        if os.path.exists(src):
            dest_path = os.path.join(dest_dir, filename)
            if os.path.exists(dest_path):
                os.remove(dest_path)
            shutil.move(src, dest_path)
    except Exception:
        log.warning(f"safe_move failed for {filename}:\n{traceback.format_exc()}")


def safe_mark_failed(policy_id, file_name, err):
    """
    Record a failure in the DB without letting a DB outage crash the worker.
    If the DB is unreachable even after retries, the row stays PENDING and is
    picked up again on the next cycle, so it is logged and not re-raised.
    """
    try:
        mark_failed(policy_id, err)
        return True
    except Exception:
        log.error(
            f"mark_failed gave up for {file_name} (policy_id={policy_id}); "
            f"row stays PENDING and will be retried:\n{traceback.format_exc()}"
        )
        return False


def process_single_bill(policy_id, file_name, pdf_path, result_holder):
    usage = {}
    try:
        log.info(f"Thread started for: {file_name}")
        data = extract_medical_bill(pdf_path, usage)
        log.info(f"OCR extraction completed: {file_name}")
        result_holder["data"] = data
        log.info(f"Result stored successfully: {file_name}")
    except Exception:
        log.info(f"OCR error detail for {file_name}:\n{traceback.format_exc()}")
        result_holder["error"] = traceback.format_exc()
    finally:
        result_holder["usage"] = usage


def select_actionable_bills(rows, handled_ids, missing_reported):
    """
    Keep only rows that still need work in this run.
    - handled_ids: already finished (completed/failed/duplicate) in this process
    - missing_reported: file was missing and already reported; stay silent
      until the file actually shows up in uploads
    - rows whose DB status is already COMPLETED or FAILED are skipped
    """
    candidates = []
    for policy_id, file_name in rows:
        if policy_id in handled_ids:
            continue
        if policy_id in missing_reported and not os.path.exists(
            os.path.join(UPLOAD_DIR, file_name)
        ):
            continue
        candidates.append((policy_id, file_name))

    if not candidates:
        return []

    statuses = get_policy_statuses([policy_id for policy_id, _ in candidates])
    actionable = []
    for policy_id, file_name in candidates:
        if statuses.get(policy_id) in ("COMPLETED", "FAILED"):
            handled_ids.add(policy_id)
            continue
        actionable.append((policy_id, file_name))
    return actionable


def _short_error(err):
    """Last non-empty line of a traceback, e.g. 'ValueError: ...'."""
    lines = [line for line in str(err or "").strip().splitlines() if line.strip()]
    return lines[-1] if lines else "Unknown error"


def start_ocr_worker(run_once=False):
    log.info("OCR Worker started (timeout mode)...")
    startup_panel(
        "single run" if run_once else "continuous",
        MODEL_NAME,
        OCR_TIMEOUT_SECONDS,
        RATE_LIMIT_DELAY,
    )

    run_policy_ids = set()
    handled_ids = set()
    missing_reported = set()
    run_results = []
    run_total_count = 0
    run_completed_count = 0
    run_failed_count = 0
    run_skipped_count = 0

    while True:
        try:
            bills = select_actionable_bills(
                get_pending_bills(), handled_ids, missing_reported
            )

            if not bills:
                if run_once:
                    statuses = get_policy_statuses(run_policy_ids)
                    status_counts = {
                        "COMPLETED": sum(
                            status == "COMPLETED" for status in statuses.values()
                        ),
                        "FAILED": sum(
                            status == "FAILED" for status in statuses.values()
                        ),
                        "PENDING": sum(
                            status in {"PENDING", "PROCESSING"}
                            for status in statuses.values()
                        ),
                    }
                    log.info(
                        "OCR run finished: fetched=%d, completed=%d, failed=%d, "
                        "skipped=%d | database: completed=%d, failed=%d, pending=%d",
                        run_total_count,
                        run_completed_count,
                        run_failed_count,
                        run_skipped_count,
                        status_counts["COMPLETED"],
                        status_counts["FAILED"],
                        status_counts["PENDING"],
                    )
                    log.info("OCR batch completed. Worker stopped.")
                    if not run_results:
                        notice("•", "No pending PDFs. Nothing to process.", "yellow")
                    return
                time.sleep(CHECK_INTERVAL)
                continue

            total_count = len(bills)
            completed_count = 0
            failed_count = 0
            skipped_count = 0
            failed_files = []
            batch_results = []
            usage_now = {}  # token usage of the file currently being processed

            run_total_count += total_count

            log.info(f"OCR batch started: {total_count} pending policy(s)")
            start_batch(len(bills))

            def record(file_name, status, rows, started, reason=None):
                """Store one file's outcome and print its status line."""
                seconds = time.monotonic() - started
                tokens_in = usage_now.get("input", 0)
                tokens_out = usage_now.get("output", 0)
                cost = None
                if usage_now:  # Gemini was called for this file
                    cost = cost_inr(tokens_in, tokens_out)
                    append_cost_log(file_name, status, tokens_in, tokens_out, cost)
                result = {
                    "file_name": file_name,
                    "status": status,
                    "rows": rows,
                    "seconds": seconds,
                    "reason": reason,
                    "cost": cost,
                }
                index = len(batch_results) + 1
                batch_results.append(result)
                run_results.append(result)
                finish_file(
                    index,
                    status,
                    rows,
                    seconds,
                    cost=cost,
                    tokens=(tokens_in, tokens_out) if usage_now else None,
                    reason=reason,
                )

            for policy_id, file_name in bills:
                started = time.monotonic()
                begin_file(len(batch_results) + 1, file_name)
                usage_now.clear()
                run_policy_ids.add(policy_id)
                pdf_path = os.path.join(UPLOAD_DIR, file_name)
                log.info(f"Looking for PDF: {pdf_path}")
                log.info(f"File exists: {os.path.exists(pdf_path)}")

                # Skip if already completed
                check = is_file_already_processed(file_name)
                if check["exists"] and check["status"] == "COMPLETED":
                    log.info(
                        f"Duplicate, already completed: {file_name} (policy_id={check['policy_id']})"
                    )
                    safe_move(pdf_path, PROCESSED_DIR, file_name)
                    handled_ids.add(policy_id)
                    skipped_count += 1
                    run_skipped_count += 1
                    record(file_name, "SKIPPED", 0, started, "Already completed (duplicate)")
                    log.info(
                        f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                        f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                    )
                    continue

                # Failure point 1 — File missing
                if not os.path.exists(pdf_path):
                    err = "File not found in uploads folder"
                    log.info(f"File not found on disk: {file_name}")
                    missing_reported.add(policy_id)
                    safe_mark_failed(policy_id, file_name, err)
                    failed_files.append(
                        {"file_name": file_name, "policy_id": policy_id}
                    )
                    failed_count += 1
                    run_failed_count += 1
                    record(file_name, "FAILED", 0, started, err)
                    log.info(
                        f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                        f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                    )
                    continue

                missing_reported.discard(policy_id)
                handled_ids.add(policy_id)
                log.info(f"Processing: {file_name} (timeout: {OCR_TIMEOUT_SECONDS}s)")

                result_holder = {"data": None, "error": None}

                thread = threading.Thread(
                    target=process_single_bill,
                    args=(policy_id, file_name, pdf_path, result_holder),
                    daemon=True,
                )
                step("OCR")
                thread.start()
                thread.join(timeout=OCR_TIMEOUT_SECONDS)
                usage_now.update(result_holder.get("usage") or {})

                # Failure point 2 — Timeout
                if thread.is_alive():
                    err = f"OCR timed out after {OCR_TIMEOUT_SECONDS} seconds"
                    log.info(f"OCR timeout: {file_name} | policy_id={policy_id}")
                    safe_mark_failed(policy_id, file_name, err)
                    safe_move(pdf_path, FAILED_DIR, file_name)
                    failed_files.append(
                        {"file_name": file_name, "policy_id": policy_id}
                    )
                    failed_count += 1
                    run_failed_count += 1
                    record(file_name, "FAILED", 0, started, err)
                    log.info(
                        f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                        f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                    )
                    continue

                # Failure point 3 — OCR exception
                if result_holder["error"]:
                    err = result_holder["error"]
                    log.info(f"OCR failed for {file_name} (detail logged above)")
                    safe_mark_failed(policy_id, file_name, err)
                    safe_move(pdf_path, FAILED_DIR, file_name)
                    failed_files.append(
                        {"file_name": file_name, "policy_id": policy_id}
                    )
                    failed_count += 1
                    run_failed_count += 1
                    record(file_name, "FAILED", 0, started, _short_error(err))
                    log.info(
                        f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                        f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                    )
                    continue

                # Policy period — use the dates printed in the PDF as they are
                period = extract_policy_period(pdf_path)
                if period and isinstance(result_holder["data"], dict):
                    policy_from, policy_to = period
                    if (result_holder["data"].get("policy_from"), result_holder["data"].get("policy_to")) != period:
                        log.info(
                            f"Period from PDF used for {file_name}: {policy_from} to {policy_to} "
                            f"(model returned {result_holder['data'].get('policy_from')} to "
                            f"{result_holder['data'].get('policy_to')})"
                        )
                    result_holder["data"]["policy_from"] = policy_from
                    result_holder["data"]["policy_to"] = policy_to

                # PA Capital rule — member amounts come from the header Sum Insured
                if normalize_pa_capital(result_holder["data"]):
                    log.info(f"PA Capital present, using header sum_insured: {file_name}")

                # Validation gate — reject non-policy or incomplete OCR results
                step("Validating")
                is_valid, reason = validate_policy_data(result_holder["data"])
                if not is_valid:
                    err = f"Validation failed: {reason}"
                    log.info(f"Rejected, not saved: {file_name} | {reason}")
                    safe_mark_failed(policy_id, file_name, err)
                    safe_move(pdf_path, FAILED_DIR, file_name)
                    failed_files.append(
                        {"file_name": file_name, "policy_id": policy_id, "reason": reason}
                    )
                    failed_count += 1
                    run_failed_count += 1
                    record(file_name, "FAILED", 0, started, reason)
                    log.info(
                        f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                        f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                    )
                    continue

                # OCR succeeded — save to database
                step("Saving")
                try:
                    save_to_database(policy_id, result_holder["data"])
                    safe_move(pdf_path, PROCESSED_DIR, file_name)
                    mark_completed(policy_id)
                    log.info(f"Successfully completed: {file_name}")
                    completed_count += 1
                    run_completed_count += 1
                    record(
                        file_name, "SUCCESS", count_rows(result_holder["data"]), started
                    )
                except Exception:
                    err = str(traceback.format_exc())[:500]
                    log.info(f"Database save failed for {file_name} (detail in database log)")
                    try:
                        mark_failed(policy_id, err)
                    except Exception:
                        log.error(f"mark_failed also failed:\n{traceback.format_exc()}")
                    safe_move(pdf_path, FAILED_DIR, file_name)
                    failed_files.append(
                        {"file_name": file_name, "policy_id": policy_id}
                    )
                    failed_count += 1
                    run_failed_count += 1
                    record(file_name, "FAILED", 0, started, _short_error(err))
                    log.info(f"Moved to failed directory: {file_name}")

                log.info(
                    f"Progress: {completed_count + failed_count + skipped_count}/{total_count} "
                    f"| completed={completed_count}, failed={failed_count}, skipped={skipped_count}"
                )

            # Send consolidated failure notification
            if failed_files:
                log.info(
                    f"Sending failure notification for {len(failed_files)} failed file(s)"
                )
                send_consolidated_failure_notification(failed_files)

            log.info(
                f"OCR batch finished: total={total_count}, completed={completed_count}, "
                f"failed={failed_count}, skipped={skipped_count}"
            )

            stop_batch()
            totals_bar(batch_results)

            time.sleep(CHECK_INTERVAL)

        except Exception:
            stop_batch()
            log.critical(f"Worker crash prevented:\n{traceback.format_exc()}")
            if run_once:
                # Single run must not loop forever on an error
                notice("✘", "Run stopped after an unexpected error (see logs/ocr_worker.log)", "red")
                return
            time.sleep(5)
