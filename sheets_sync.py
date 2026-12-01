"""Pushes the patient_details table to a Google Sheet after every change.

Runs on a background thread and coalesces bursts of changes, so a slow
Google call never delays signup / login / scanning. Any failure (no
internet, sheet not shared with the service account, wrong URL) is only
printed - the app keeps working.
"""

import threading

import config

# Password hashes and raw image paths never go to the spreadsheet.
_COLUMNS = [
    "user_id", "username", "role", "is_approved", "is_locked", "failed_attempts",
    "locked_at", "name", "age", "gender", "login_count", "signup_at",
    "last_login_at", "last_logout_at", "mri_scan_count", "last_scan_label",
    "last_scan_confidence", "last_scan_prob_glioma", "last_scan_prob_meningioma",
    "last_scan_prob_pituitary", "last_scan_prob_notumor", "last_scan_at",
    "last_pdf_generated_at",
]

_state_lock = threading.Lock()
_pending = None        # newest rows waiting to be written
_running = False
_worksheet = None


def _get_worksheet():
    global _worksheet
    if _worksheet is not None:
        return _worksheet
    import gspread  # lazy: the app still runs if it is not installed

    if not config.GOOGLE_SERVICE_ACCOUNT_FILE.exists():
        raise FileNotFoundError(f"Service account key not found at {config.GOOGLE_SERVICE_ACCOUNT_FILE}")
    client = gspread.service_account(filename=str(config.GOOGLE_SERVICE_ACCOUNT_FILE))
    spreadsheet = client.open_by_url(config.GOOGLE_SHEET_URL)
    try:
        _worksheet = spreadsheet.worksheet(config.GOOGLE_SHEET_WORKSHEET_NAME)
    except gspread.WorksheetNotFound:
        _worksheet = spreadsheet.sheet1
    return _worksheet


def _write(rows):
    values = [_COLUMNS]
    for row in rows:
        values.append(["" if row.get(c) is None else row.get(c) for c in _COLUMNS])
    ws = _get_worksheet()
    ws.clear()
    ws.update(values, "A1")


def _worker():
    global _pending, _running
    while True:
        with _state_lock:
            rows, _pending = _pending, None
            if rows is None:
                _running = False
                return
        try:
            _write(rows)
        except Exception as exc:  # noqa: BLE001 - never crash the app
            print(f"[sheets_sync] Skipped Google Sheets sync: {exc}")


def sync_rows(rows):
    """rows: list of dicts straight from patient_details. Returns at once."""
    global _pending, _running
    if not config.GOOGLE_SHEETS_ENABLED:
        return
    with _state_lock:
        _pending = [dict(r) for r in rows]
        if _running:
            return
        _running = True
    threading.Thread(target=_worker, daemon=True).start()


def wait_until_idle(timeout=30):
    """Used by one-off scripts so the process does not exit mid-sync."""
    import time
    end = time.time() + timeout
    while _running and time.time() < end:
        time.sleep(0.2)
