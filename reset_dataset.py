"""
reset_dataset.py

Wipes every row out of patient_details and resets the AUTOINCREMENT
counter so the next signup gets user_id = 1 again. Also clears the
mirrored Google Sheet (if configured) so it matches the now-empty table.

Usage:
    python reset_dataset.py            # asks for confirmation first
    python reset_dataset.py --yes      # skips the confirmation prompt
"""

import sqlite3
import sys

DATABASE = 'ahv_hospital.db'


def reset_dataset():
    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    # Make sure the table actually exists before we try to touch it.
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='patient_details'"
    )
    if cursor.fetchone() is None:
        print("No 'patient_details' table found — nothing to reset.")
        conn.close()
        return

    cursor.execute('SELECT COUNT(*) FROM patient_details')
    count_before = cursor.fetchone()[0]

    # Wipe all rows.
    cursor.execute('DELETE FROM patient_details')

    # Reset the AUTOINCREMENT counter so the next inserted row starts at 1.
    # (sqlite_sequence only has a row for this table if AUTOINCREMENT has
    # fired at least once, so guard with DELETE ... WHERE rather than UPDATE.)
    cursor.execute("DELETE FROM sqlite_sequence WHERE name='patient_details'")

    conn.commit()
    conn.close()

    print(f"Deleted {count_before} row(s) from patient_details.")
    print("Auto-increment counter reset — the next new account will get user_id = 1.")

    # Mirror the now-empty table to Google Sheets, same as every other
    # write in app.py - keeps the sheet from ever drifting out of sync.
    try:
        import sheets_sync
        sheets_sync.sync_rows([])
        print("Google Sheet cleared to match.")
    except Exception as exc:  # noqa: BLE001 - never let this block the reset
        print(f"(Skipped Google Sheets sync: {exc})")


if __name__ == '__main__':
    if '--yes' not in sys.argv:
        answer = input(
            "This will permanently delete ALL rows from patient_details "
            f"in '{DATABASE}' and reset the ID counter to 1. Continue? [y/N]: "
        )
        if answer.strip().lower() not in ('y', 'yes'):
            print("Cancelled — no changes made.")
            sys.exit(0)

    reset_dataset()
