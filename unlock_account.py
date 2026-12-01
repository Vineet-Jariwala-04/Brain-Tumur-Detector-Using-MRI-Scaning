"""Emergency unlock, run on the computer that hosts the database.

Normally an approved admin unlocks accounts from the Admin console. Use this
only if NO admin can log in (for example the only admin locked themselves out).

Usage:  python unlock_account.py admin@example.com
"""
import sqlite3
import sys

DATABASE = 'ahv_hospital.db'


def main(email):
    conn = sqlite3.connect(DATABASE)
    row = conn.execute('SELECT user_id, is_locked FROM patient_details WHERE lower(username) = ?',
                       (email.strip().lower(),)).fetchone()
    if row is None:
        return f'No account found for {email}.'
    if not row[1]:
        return f'{email} is not locked.'
    conn.execute('UPDATE patient_details SET is_locked = 0, failed_attempts = 0, locked_at = NULL WHERE user_id = ?', (row[0],))
    conn.commit()
    return f'Unlocked {email}. They can log in again (the Google Sheet updates on the next change).'


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python unlock_account.py <email>')
    print(main(sys.argv[1]))
