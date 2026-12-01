"""App-wide configuration."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --- Google Sheets live sync -------------------------------------------
# Every time a patient/admin row is created or updated, the whole
# patient_details table is pushed to this sheet so it always mirrors the
# database instantly.
#
# Reuses the same service account as the aiot and aimdd projects, but
# points at a brand new, separate spreadsheet for this app.
#
# SETUP (one-time):
#   1. Create a new Google Sheet.
#   2. Share it (Editor access) with this service account's email:
#        ahv-sheets-writer@erudite-marker-505605-i6.iam.gserviceaccount.com
#   3. Paste the sheet's URL below as GOOGLE_SHEET_URL.
GOOGLE_SHEETS_ENABLED = True
GOOGLE_SERVICE_ACCOUNT_FILE = BASE_DIR / "config" / "google_service_account.json"
GOOGLE_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/1vHzUvjSSea6x6p4Ktd1KOcVIMN_a-Q1f6P_D4N-G3Bk/edit?usp=sharing"
)
GOOGLE_SHEET_WORKSHEET_NAME = "Sheet1"

# --- Security / app settings -------------------------------------------
# Values come from the .env file (see .env.example). SECRET_KEY is generated
# once and saved to instance/secret_key so sessions survive restarts without
# a key ever being hard-coded in the source.
MAX_FAILED_ATTEMPTS = 3          # wrong passwords before the account locks
OTP_MINUTES = 10                 # how long an emailed code stays valid
OTP_MAX_WRONG = 5                # wrong codes before a new one is needed
OTP_RESEND_SECONDS = 45          # minimum gap between two codes
OTP_MAX_SENDS = 5                # codes per email per hour
MAX_UPLOAD_MB = 8
