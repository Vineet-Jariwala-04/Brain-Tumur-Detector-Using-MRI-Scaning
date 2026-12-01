# AHV Hospitals MRI Scan (DL-505)

Flask + CNN brain-tumour MRI classifier with a new "reading room" frontend.

## Run
    pip install -r requirements.txt
    python app.py            # http://127.0.0.1:5000

## Features
- **Two account types**: `user` (sees only their own record) and `admin` (admin console: every account, scans, approvals, unlocks).
- **First admin auto-approved**; every later admin stays pending until an approved admin approves (or rejects) them.
- **Email OTP at signup** (6 digits, 10 min, 5 wrong tries, resend cooldown). The account cannot be created without it - enforced on the server.
- **3 wrong passwords lock the account**; only an approved admin can unlock it (Admin console, or `python unlock_account.py email` if no admin can log in).
- **Gmail messages** for signup, login, logout (latest MRI result + PDF attached), OTP, admin approved/rejected, locked, unlocked. Set `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` in `.env` (see `.env.example`). Passwords are never emailed.
- **Google Sheets mirror**: every change is pushed in the background to the sheet in `config.py` (share it with the service-account email as Editor).

## Security notes
CSRF tokens on every POST, server-side role checks on every admin route, private scan images (owner or admin only), validated uploads, random SECRET_KEY stored in `instance/`, logout via POST.
Old `patient` accounts are migrated to `user` automatically on first start.
