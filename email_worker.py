import time
import traceback

from config.logger import get_logger
from config.ui import notice
from app.auth.auth import get_access_token
from app.email.email_reader import process_emails

log = get_logger("email_worker")

CHECK_INTERVAL = 300


def start_email_worker():
    notice("✉", f"Email worker started · checks mailbox every {CHECK_INTERVAL // 60} min", "cyan")
    while True:
        try:
            token = get_access_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            process_emails(headers)
            log.info(f"Mailbox check done, next in {CHECK_INTERVAL // 60} min")
            time.sleep(CHECK_INTERVAL)
        except Exception as e:
            log.error(f"Mailbox check failed: {e}")
            log.debug(traceback.format_exc())
            time.sleep(60)


if __name__ == "__main__":
    start_email_worker()
