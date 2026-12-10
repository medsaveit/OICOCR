"""
Auto-insert pending policies from uploads folder into policy_master table
Run this script whenever you paste PDFs into uploads folder
"""

import os

import pyodbc
from rich.markup import escape

from config.config import DB_CONN_STR
from config.ui import console, notice

UPLOADS_FOLDER = "uploads"


def get_db_connection():
    return pyodbc.connect(DB_CONN_STR)


def file_already_exists(cursor, file_name):
    """Check if file already in policy_master"""
    cursor.execute(
        "SELECT COUNT(*) FROM policy_master WHERE file_name = ?", (file_name,)
    )
    return cursor.fetchone()[0] > 0


def insert_pending_policies():
    """Scan uploads folder and insert new PDFs into policy_master"""

    if not os.path.exists(UPLOADS_FOLDER):
        notice("✘", f"Folder not found: {UPLOADS_FOLDER}", "red")
        return

    pdf_files = sorted(f for f in os.listdir(UPLOADS_FOLDER) if f.endswith(".pdf"))

    if not pdf_files:
        notice("•", f"No PDFs in {UPLOADS_FOLDER}/", "yellow")
        return

    console.print(
        f"[bold bright_cyan]Auto-insert[/]  [dim]{UPLOADS_FOLDER}/ · {len(pdf_files)} PDF(s)[/]"
    )

    conn = get_db_connection()
    cursor = conn.cursor()

    inserted_count = 0
    skipped_count = 0

    for file_name in pdf_files:
        name = escape(file_name)

        if file_already_exists(cursor, file_name):
            console.print(f"  [yellow]↷ SKIPPED [/] [bold #7dd3fc]{name}[/] [dim]already in DB[/]")
            skipped_count += 1
            continue

        try:
            cursor.execute(
                """
                INSERT INTO policy_master (FileNames, file_name, Status, policy_no)
                VALUES (?, ?, 'PENDING', '0')
                """,
                (file_name, file_name),
            )
            conn.commit()
            console.print(f"  [green]✔ INSERTED[/] [bold #7dd3fc]{name}[/]")
            inserted_count += 1
        except Exception as e:
            conn.rollback()
            console.print(f"  [red]✘ FAILED  [/] [bold #7dd3fc]{name}[/] [red]{escape(str(e)[:120])}[/]")

    cursor.close()
    conn.close()

    console.print(
        f"[green]✔ {inserted_count} inserted[/] · [yellow]↷ {skipped_count} skipped[/]"
    )


if __name__ == "__main__":
    insert_pending_policies()
