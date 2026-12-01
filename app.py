"""AHV Hospitals MRI Scan - Flask app.

Accounts: 'user' and 'admin'. Email OTP at signup, 3-strike lockout (only an
admin can unlock), admin-approved admin accounts (the very first admin is
auto-approved), Gmail notifications and a live Google Sheets mirror.
"""

import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from functools import wraps
from io import BytesIO
from pathlib import Path

import numpy as np
from markupsafe import escape
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import config
import mailer
import sheets_sync

from flask import (Flask, abort, flash, g, jsonify, make_response, redirect,
                   render_template, request, send_from_directory, session, url_for)

BASE = Path(__file__).resolve().parent
DATABASE = os.environ.get('AHV_DB', str(BASE / 'ahv_hospital.db'))
UPLOAD_FOLDER = BASE / 'uploads'
UPLOAD_FOLDER.mkdir(exist_ok=True)
(BASE / 'instance').mkdir(exist_ok=True)
ALLOWED_EXT = {'png', 'jpg', 'jpeg', 'bmp', 'webp'}
CLASS_NAMES = ['Glioma Tumor', 'Meningioma Tumor', 'No Tumor', 'Pituitary Tumor']
GENDERS = ('Male', 'Female', 'Other')


def _secret_key():
    """Stable random key kept outside the source code."""
    env = os.environ.get('SECRET_KEY')
    if env:
        return env
    path = BASE / 'instance' / 'secret_key'
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


app = Flask(__name__)
app.secret_key = _secret_key()
app.config.update(
    MAX_CONTENT_LENGTH=config.MAX_UPLOAD_MB * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
)

# ---------------------------------------------------------------- model ----
_model = None
_model_lock = threading.Lock()


def get_model():
    """Loads the CNN on first use so the site starts (and logs in) instantly."""
    global _model
    with _model_lock:
        if _model is None:
            import tensorflow as tf
            _model = tf.keras.models.load_model(str(BASE / 'brain_tumor_model.keras'))
        return _model


# ------------------------------------------------------------- database ----
def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
    return db


@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()


def _sync_to_sheets():
    """Mirrors patient_details to Google Sheets (background, never raises)."""
    try:
        rows = [dict(r) for r in get_db().execute(
            'SELECT * FROM patient_details ORDER BY user_id ASC').fetchall()]
        sheets_sync.sync_rows(rows)
    except Exception as exc:  # noqa: BLE001
        print(f'[sheets_sync] could not prepare rows: {exc}')


def _table_exists(cursor, table):
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (table,))
    return cursor.fetchone() is not None


def init_db():
    conn = sqlite3.connect(DATABASE)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS patient_details (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            is_approved INTEGER NOT NULL DEFAULT 1,
            name TEXT, age TEXT, gender TEXT,
            login_count INTEGER NOT NULL DEFAULT 0,
            signup_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login_at TIMESTAMP, last_logout_at TIMESTAMP,
            mri_scan_count INTEGER NOT NULL DEFAULT 0,
            last_scan_label TEXT, last_scan_confidence REAL,
            last_scan_prob_glioma REAL, last_scan_prob_meningioma REAL,
            last_scan_prob_pituitary REAL, last_scan_prob_notumor REAL,
            last_scan_image_path TEXT, last_scan_at TIMESTAMP,
            last_pdf_generated_at TIMESTAMP,
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            is_locked INTEGER NOT NULL DEFAULT 0,
            locked_at TIMESTAMP
        )""")
    # Upgrade databases made by the older version of the app.
    cols = {r[1] for r in cur.execute('PRAGMA table_info(patient_details)')}
    for col, ddl in (('failed_attempts', 'INTEGER NOT NULL DEFAULT 0'),
                     ('is_locked', 'INTEGER NOT NULL DEFAULT 0'),
                     ('locked_at', 'TIMESTAMP')):
        if col not in cols:
            cur.execute(f'ALTER TABLE patient_details ADD COLUMN {col} {ddl}')
    cur.execute("UPDATE patient_details SET role = 'user' WHERE role = 'patient'")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS email_otps (
            email TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires_at INTEGER NOT NULL,
            wrong_tries INTEGER NOT NULL DEFAULT 0, sends INTEGER NOT NULL DEFAULT 1,
            last_sent_at INTEGER NOT NULL, created_at INTEGER NOT NULL
        )""")
    conn.commit()
    conn.close()


init_db()


# ------------------------------------------------------------- security ----
def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']


app.jinja_env.globals['csrf_token'] = csrf_token


@app.before_request
def _csrf_protect():
    if request.method == 'POST':
        sent = request.form.get('_csrf') or request.headers.get('X-CSRF-Token', '')
        if not sent or not hmac.compare_digest(sent, session.get('_csrf', '')):
            if request.path.startswith('/api/'):
                return jsonify({'error': 'Session expired. Refresh the page and try again.'}), 400
            flash('Your session expired. Please try again.', 'warning')
            return redirect(url_for('login'))


@app.after_request
def _headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'same-origin'
    resp.headers['Cache-Control'] = 'no-store' if 'user_id' in session else resp.headers.get('Cache-Control', 'no-cache')
    return resp


@app.errorhandler(413)
def _too_big(_e):
    flash(f'That file is too large (max {config.MAX_UPLOAD_MB} MB).', 'danger')
    return redirect(url_for('index'))


@app.errorhandler(404)
def _not_found(_e):
    return render_template('error.html', code=404, text='That page is not on the film.'), 404


@app.errorhandler(403)
def _forbidden(_e):
    return render_template('error.html', code=403, text='You do not have access to this record.'), 403


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if 'user_id' not in session:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('login'))
        return f(*a, **kw)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if 'user_id' not in session:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('login'))
        # Re-check the database every time: a role/lock change applies at once.
        row = get_db().execute('SELECT role, is_approved, is_locked FROM patient_details WHERE user_id = ?',
                               (session['user_id'],)).fetchone()
        if not row or row['role'] != 'admin' or not row['is_approved'] or row['is_locked']:
            flash('That area is reserved for approved administrators.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*a, **kw)
    return wrapper


def _mail_user(row):
    """Row -> the dict the mailer expects (never includes the password hash)."""
    return {'user_id': row['user_id'], 'email': row['username'], 'name': row['name'] or 'there',
            'role': row['role'], 'age': row['age'] or '-', 'login_count': row['login_count'],
            'signup_at': row['signup_at'], 'is_approved': row['is_approved']}


def _user_by_email(email):
    return get_db().execute('SELECT * FROM patient_details WHERE lower(username) = ?',
                            (email.lower(),)).fetchone()


# ------------------------------------------------------------ PDF report ---
CLINICAL_NOTES = {
    'Glioma Tumor': 'Gliomas originate in the glial cells surrounding nerve cells. Requires immediate neuro-oncological evaluation and follow-up contrast MRI.',
    'Meningioma Tumor': 'Meningiomas arise from the brain meninges. Space-occupying effects require neurosurgical consultation.',
    'Pituitary Tumor': 'Pituitary adenomas affect endocrine hormone balance. Visual field and endocrinological evaluations are recommended.',
    'No Tumor': 'No significant abnormal space-occupying lesions or tissue masses detected. Baseline clear scan.',
}


def build_pdf(name, age, gender, clinician, label, confidence, probs):
    import base64
    from xhtml2pdf import pisa
    scan_id = f"AHV-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    logo = Path(app.static_folder) / 'logo-light.jpeg'
    logo_html = ''
    if logo.exists():
        b64 = base64.b64encode(logo.read_bytes()).decode()
        logo_html = f'<img src="data:image/jpeg;base64,{b64}" style="height:45px;">'
    e = lambda v: escape(str(v if v not in (None, '') else 'N/A'))  # noqa: E731
    rows = ''.join(
        f"<tr><td><strong>{escape(k)}</strong></td><td>{escape(str(probs.get(k, 0)))}%</td><td>{desc}</td></tr>"
        for k, desc in (('Glioma Tumor', 'High-grade malignant glial tissue risk indicator'),
                        ('Meningioma Tumor', 'Extra-axial dural attachment tumor indicator'),
                        ('Pituitary Tumor', 'Sellar region endocrine adenoma indicator'),
                        ('No Tumor', 'Normal physiological brain parenchyma')))
    html = f"""<html><head><style>
    @page {{ size: a4 portrait; margin: 1cm; }}
    body {{ font-family: Cambria, Georgia, serif; font-size: 10pt; color: #12181f; }}
    .t {{ font-size: 18pt; font-weight: bold; color: #0A7F78; }}
    .s {{ font-size: 12pt; font-weight: bold; color: #0A7F78; margin-top: 15px; border-bottom: 1px solid #0A7F78; }}
    table.m {{ width: 100%; border-collapse: collapse; margin-top: 5px; }}
    table.m td {{ padding: 6px; border: 1px solid #cbd5e0; font-size: 9pt; }}
    td.l {{ font-weight: bold; background-color: #edf7f5; width: 25%; }}
    .box {{ padding: 10px; background-color: #eafaf7; border: 1px solid #bee8e0; margin-top: 8px; }}
    th {{ background-color: #0A7F78; color: white; padding: 6px; font-size: 9pt; text-align: left; }}
    .d {{ font-size: 7pt; color: #718096; margin-top: 25px; border-top: 1px solid #e2e8f0; }}
    </style></head><body>
    <table style="width:100%"><tr><td style="width:70%"><div class="t">AHV Hospitals MRI Scan</div>
    <div style="font-size:8pt;color:#555">Department of Neuro-Oncology &amp; Imaging Analytics</div></td>
    <td style="text-align:right;width:30%">{logo_html}</td></tr></table><hr>
    <div style="text-align:center;font-size:13pt;font-weight:bold">CLINICAL MRI DIAGNOSTIC REPORT</div>
    <div class="s">1. Patient &amp; Examination Details</div>
    <table class="m"><tr><td class="l">Patient Name:</td><td>{e(name)}</td><td class="l">Scan Reference ID:</td><td>{scan_id}</td></tr>
    <tr><td class="l">Age / Gender:</td><td>{e(age)} / {e(gender)}</td><td class="l">Date of Analysis:</td><td>{datetime.now().strftime('%d %B %Y, %H:%M')}</td></tr>
    <tr><td class="l">Account:</td><td>{e(clinician)}</td><td class="l">Model:</td><td>MRI T1-Weighted (AHV CNN v1.0)</td></tr></table>
    <div class="s">2. Deep Learning Classification Results</div>
    <div class="box">Primary Impression: <b>{e(label)}</b><br>Model Confidence: <b>{e(confidence)}%</b></div>
    <div class="s">3. Multiclass Probability Breakdown</div>
    <table class="m"><tr><th>Category</th><th>Probability</th><th>Interpretation</th></tr>{rows}</table>
    <div class="s">4. Clinical Recommendations &amp; Remarks</div>
    <p style="font-size:9pt">{escape(CLINICAL_NOTES.get(label, ''))}</p>
    <div class="d"><b>CONFIDENTIAL:</b> Automated output of a deep CNN used as a clinical decision-support tool.
    Clinical correlation and senior radiologist review are mandatory.</div></body></html>"""
    buf = BytesIO()
    pisa.CreatePDF(html, dest=buf)
    return buf.getvalue(), scan_id


def _row_probs(row):
    return {'Glioma Tumor': row['last_scan_prob_glioma'], 'Meningioma Tumor': row['last_scan_prob_meningioma'],
            'Pituitary Tumor': row['last_scan_prob_pituitary'], 'No Tumor': row['last_scan_prob_notumor']}


# ---------------------------------------------------------- OTP (signup) ---
def _json_email():
    data = request.get_json(silent=True) or {}
    return data, (data.get('email') or '').strip().lower()


_EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+$')


def _valid_email(email):
    return len(email) <= 120 and bool(_EMAIL_RE.match(email))


_ip_hits = {}


def _ip_limited(limit=10, window=3600):
    """Stops one machine from using the OTP form to spam many inboxes."""
    now, ip = time.time(), request.remote_addr or '?'
    hits = [t for t in _ip_hits.get(ip, []) if now - t < window]
    if len(hits) >= limit:
        _ip_hits[ip] = hits
        return True
    hits.append(now)
    _ip_hits[ip] = hits
    return False


@app.post('/api/otp/send')
def otp_send():
    if _ip_limited():
        return jsonify({'error': 'Too many code requests from this device. Try again later.'}), 429
    data, email = _json_email()
    if not _valid_email(email):
        return jsonify({'error': 'Enter a valid email address first.'}), 400
    if _user_by_email(email):
        return jsonify({'error': 'That email is already registered. Try logging in.'}), 409
    db, now = get_db(), int(time.time())
    row = db.execute('SELECT * FROM email_otps WHERE email = ?', (email,)).fetchone()
    sends, created = 1, now
    if row and now - row['created_at'] < 3600:
        wait = config.OTP_RESEND_SECONDS - (now - row['last_sent_at'])
        if wait > 0:
            return jsonify({'error': f'Please wait {wait}s before asking for another code.', 'wait': wait}), 429
        if row['sends'] >= config.OTP_MAX_SENDS:
            return jsonify({'error': 'Too many codes requested for this email. Try again in an hour.'}), 429
        sends, created = row['sends'] + 1, row['created_at']
    code = f'{secrets.randbelow(1_000_000):06d}'
    ok, error = mailer.send_otp_email(email, (data.get('name') or '').strip(), code, config.OTP_MINUTES)
    if not ok:
        return jsonify({'error': error}), 502
    db.execute('INSERT OR REPLACE INTO email_otps (email, code_hash, expires_at, wrong_tries, sends, last_sent_at, created_at)'
               ' VALUES (?, ?, ?, 0, ?, ?, ?)',
               (email, generate_password_hash(code), now + config.OTP_MINUTES * 60, sends, now, created))
    db.commit()
    session.pop('otp_ok', None)
    return jsonify({'ok': True, 'wait': config.OTP_RESEND_SECONDS,
                    'message': f'We emailed a 6-digit code to {email}. It is valid for {config.OTP_MINUTES} minutes.'})


@app.post('/api/otp/verify')
def otp_verify():
    data, email = _json_email()
    code = str(data.get('code') or '').strip()
    db, now = get_db(), int(time.time())
    row = db.execute('SELECT * FROM email_otps WHERE email = ?', (email,)).fetchone()
    if not row:
        return jsonify({'error': 'Press "Send code" first to get a code for this email.'}), 400
    if now > row['expires_at']:
        return jsonify({'error': 'This code has expired. Send a new one.'}), 400
    if row['wrong_tries'] >= config.OTP_MAX_WRONG:
        return jsonify({'error': 'Too many wrong codes. Send a new one.'}), 400
    if not (code.isdigit() and len(code) == 6 and check_password_hash(row['code_hash'], code)):
        tries = row['wrong_tries'] + 1
        db.execute('UPDATE email_otps SET wrong_tries = ? WHERE email = ?', (tries, email))
        db.commit()
        left = config.OTP_MAX_WRONG - tries
        if left <= 0:
            return jsonify({'error': 'Too many wrong codes. Send a new one.'}), 400
        return jsonify({'error': f'That code is not correct. {left} attempt{"s" if left != 1 else ""} left.'}), 400
    session['otp_ok'] = {'email': email, 'exp': now + 15 * 60}
    return jsonify({'ok': True, 'message': 'Email verified. You can create your account now.'})


# ---------------------------------------------------------------- auth -----
@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    form = {}
    if request.method == 'POST':
        form = {k: request.form.get(k, '').strip() for k in ('name', 'age', 'gender', 'email', 'role')}
        email, password = form['email'].lower(), request.form.get('password', '')
        role = form['role'] if form['role'] in ('user', 'admin') else 'user'
        ok = session.get('otp_ok') or {}
        err = None
        if not (ok.get('email') == email and ok.get('exp', 0) > time.time()):
            err = 'Verify your email with the one-time code before creating the account.'
        elif not form['name'] or len(form['name']) > 80:
            err = 'Please enter your full name.'
        elif not (form['age'].isdigit() and 1 <= int(form['age']) <= 120):
            err = 'Enter a valid age (1-120).'
        elif form['gender'] not in GENDERS:
            err = 'Please select a gender.'
        elif len(password) < 8:
            err = 'Password must be at least 8 characters.'
        if err:
            flash(err, 'danger')
            return render_template('signup.html', form=form), 400

        db = get_db()
        if role == 'user':
            approved = 1
        else:  # first admin ever is auto-approved, everyone after needs approval
            first = db.execute("SELECT 1 FROM patient_details WHERE role='admin' AND is_approved=1 LIMIT 1").fetchone()
            approved = 0 if first else 1
        try:
            db.execute('INSERT INTO patient_details (username, password_hash, role, is_approved, name, age, gender)'
                       ' VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (email, generate_password_hash(password), role, approved, form['name'], form['age'], form['gender']))
            db.execute('DELETE FROM email_otps WHERE email = ?', (email,))
            db.commit()
        except sqlite3.IntegrityError:
            flash('That email is already registered. Try logging in instead.', 'danger')
            return render_template('signup.html', form=form), 409
        session.pop('otp_ok', None)
        _sync_to_sheets()
        mailer.send_signup_email(_mail_user(_user_by_email(email)), pending_approval=(role == 'admin' and not approved))
        if role == 'admin' and approved:
            flash("You are the first admin, so your account is approved automatically. Log in below.", 'success')
        elif role == 'admin':
            flash('Admin request sent. An approved admin must approve it before you can log in.', 'info')
        else:
            flash('Account created. A confirmation was emailed to you. Log in below.', 'success')
        return redirect(url_for('login'))
    return render_template('signup.html', form=form)


LOCK_MSG = 'This account is locked after 3 wrong passwords. Only an administrator can unlock it.'


@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        email, password = request.form.get('email', '').strip().lower(), request.form.get('password', '')
        db = get_db()
        user = _user_by_email(email)
        if user and user['is_locked']:
            flash(LOCK_MSG, 'locked')
            return render_template('login.html', email=email), 423
        if user and check_password_hash(user['password_hash'], password):
            if user['role'] == 'admin' and not user['is_approved']:
                flash('Your admin account is still waiting for approval from an existing administrator.', 'warning')
                return render_template('login.html', email=email)
            session.clear()
            session.update(user_id=user['user_id'], username=user['username'], role=user['role'])
            db.execute('UPDATE patient_details SET login_count = login_count + 1, last_login_at = CURRENT_TIMESTAMP,'
                       ' failed_attempts = 0 WHERE user_id = ?', (user['user_id'],))
            db.commit()
            _sync_to_sheets()
            mailer.send_login_email(_mail_user(db.execute('SELECT * FROM patient_details WHERE user_id = ?',
                                                          (user['user_id'],)).fetchone()))
            return redirect(url_for('dashboard'))
        if user:
            attempts = user['failed_attempts'] + 1
            if attempts >= config.MAX_FAILED_ATTEMPTS:
                db.execute("UPDATE patient_details SET failed_attempts = ?, is_locked = 1, locked_at = CURRENT_TIMESTAMP"
                           " WHERE user_id = ?", (attempts, user['user_id']))
                db.commit()
                _sync_to_sheets()
                mailer.send_account_locked_email(_mail_user(user))
                flash(LOCK_MSG, 'locked')
                return render_template('login.html', email=email), 423
            db.execute('UPDATE patient_details SET failed_attempts = ? WHERE user_id = ?', (attempts, user['user_id']))
            db.commit()
            left = config.MAX_FAILED_ATTEMPTS - attempts
            flash(f'Incorrect email or password. {left} attempt{"s" if left != 1 else ""} left before this account is locked.', 'danger')
        else:
            flash('Incorrect email or password.', 'danger')
        return render_template('login.html', email=email), 401
    return render_template('login.html', email='')


@app.post('/logout')
@login_required
def logout():
    db = get_db()
    uid = session['user_id']
    db.execute('UPDATE patient_details SET last_logout_at = CURRENT_TIMESTAMP WHERE user_id = ?', (uid,))
    db.commit()
    row = db.execute('SELECT * FROM patient_details WHERE user_id = ?', (uid,)).fetchone()
    _sync_to_sheets()
    scan, pdf = None, None
    if row['last_scan_label']:
        probs = _row_probs(row)
        scan = {'label': row['last_scan_label'], 'confidence': row['last_scan_confidence'],
                'probs': probs, 'at': row['last_scan_at']}
        try:
            pdf, _ = build_pdf(row['name'], row['age'], row['gender'], row['username'],
                               row['last_scan_label'], row['last_scan_confidence'], probs)
        except Exception as exc:  # noqa: BLE001
            print(f'[pdf] could not build logout report: {exc}')
    mailer.send_logout_email(_mail_user(row), scan, pdf)
    session.clear()
    flash('You have been logged out. A summary was emailed to you.', 'info')
    return redirect(url_for('login'))


# ----------------------------------------------------- user: scan + own data --
def _own_row(db, uid):
    return db.execute('SELECT * FROM patient_details WHERE user_id = ?', (uid,)).fetchone()


@app.route('/')
@app.route('/dashboard')
@login_required
def dashboard():
    """Own record + activity. Everyone (user or admin) sees only their own details here."""
    db = get_db()
    user = _own_row(db, session['user_id'])
    attention = None
    if user['role'] == 'admin':
        attention = {'pending': db.execute("SELECT COUNT(*) FROM patient_details WHERE role='admin' AND is_approved=0").fetchone()[0],
                     'locked': db.execute('SELECT COUNT(*) FROM patient_details WHERE is_locked=1').fetchone()[0],
                     'total': db.execute('SELECT COUNT(*) FROM patient_details').fetchone()[0]}
    return render_template('dashboard.html', user=user, probs=_row_probs(user), attention=attention)


@app.route('/scan', methods=['GET', 'POST'])
@login_required
def index():
    db, uid = get_db(), session['user_id']
    result = None
    if request.method == 'POST':
        file = request.files.get('file')
        ext = (file.filename.rsplit('.', 1)[-1].lower() if file and '.' in file.filename else '')
        if not file or ext not in ALLOWED_EXT:
            flash('Upload a PNG, JPG, BMP or WEBP MRI image.', 'danger')
            return redirect(url_for('index'))
        try:
            img = Image.open(file.stream)
            img.verify()
            file.stream.seek(0)
            img = Image.open(file.stream).convert('RGB')
        except Exception:  # noqa: BLE001
            flash('That file is not a readable image.', 'danger')
            return redirect(url_for('index'))
        old = _own_row(db, uid)['last_scan_image_path']
        fname = secure_filename(f'u{uid}_{int(time.time() * 1000)}.{ext}')
        img.save(UPLOAD_FOLDER / fname)
        arr = np.expand_dims(np.array(img.resize((128, 128))) / 255.0, axis=0)
        try:
            preds = get_model().predict(arr, verbose=0)[0]
        except Exception as exc:  # noqa: BLE001
            print(f'[model] prediction failed: {exc}')
            flash('The analysis model could not run. Check that TensorFlow is installed.', 'danger')
            return redirect(url_for('index'))
        top = int(np.argmax(preds))
        probs = {n: round(float(p) * 100, 2) for n, p in zip(CLASS_NAMES, preds)}
        result = {'label': CLASS_NAMES[top], 'confidence': round(float(preds[top]) * 100, 2), 'probabilities': probs}
        db.execute("""UPDATE patient_details SET mri_scan_count = mri_scan_count + 1, last_scan_label = ?,
            last_scan_confidence = ?, last_scan_prob_glioma = ?, last_scan_prob_meningioma = ?,
            last_scan_prob_pituitary = ?, last_scan_prob_notumor = ?, last_scan_image_path = ?,
            last_scan_at = CURRENT_TIMESTAMP WHERE user_id = ?""",
                   (result['label'], result['confidence'], probs['Glioma Tumor'], probs['Meningioma Tumor'],
                    probs['Pituitary Tumor'], probs['No Tumor'], fname, uid))
        db.commit()
        _sync_to_sheets()
        if old:  # keep disk use bounded: only the latest scan image is kept
            (UPLOAD_FOLDER / Path(str(old).replace('\\', '/')).name).unlink(missing_ok=True)
    return render_template('index.html', user=_own_row(db, uid), result=result)


@app.route('/scan-image/<int:user_id>')
@login_required
def scan_image(user_id):
    """Scan images are private: the owner or an approved admin only."""
    db = get_db()
    if user_id != session['user_id']:
        me = _own_row(db, session['user_id'])
        if not (me and me['role'] == 'admin' and me['is_approved'] and not me['is_locked']):
            abort(403)
    row = _own_row(db, user_id)
    if not row or not row['last_scan_image_path']:
        abort(404)
    name = Path(str(row['last_scan_image_path']).replace('\\', '/')).name
    return send_from_directory(UPLOAD_FOLDER, name)


@app.post('/download_report')
@login_required
def download_report():
    """Report is built from the stored latest scan, never from form fields."""
    db, uid = get_db(), session['user_id']
    row = _own_row(db, uid)
    if not row['last_scan_label']:
        flash('Run a scan first, then download its report.', 'warning')
        return redirect(url_for('index'))
    pdf, scan_id = build_pdf(row['name'], row['age'], row['gender'], row['username'],
                             row['last_scan_label'], row['last_scan_confidence'], _row_probs(row))
    db.execute('UPDATE patient_details SET last_pdf_generated_at = CURRENT_TIMESTAMP WHERE user_id = ?', (uid,))
    db.commit()
    _sync_to_sheets()
    resp = make_response(pdf)
    resp.headers['Content-Type'] = 'application/pdf'
    resp.headers['Content-Disposition'] = f'attachment; filename="AHV_Report_{scan_id}.pdf"'
    return resp


# ------------------------------------------------------------- admin -------
@app.route('/admin')
@admin_required
def admin_dashboard():
    db = get_db()
    accounts = db.execute('SELECT * FROM patient_details ORDER BY signup_at DESC, user_id DESC').fetchall()
    stats = {
        'users': sum(1 for a in accounts if a['role'] == 'user'),
        'admins': sum(1 for a in accounts if a['role'] == 'admin' and a['is_approved']),
        'scans': sum(a['mri_scan_count'] for a in accounts),
        'pending': [a for a in accounts if a['role'] == 'admin' and not a['is_approved']],
        'locked': [a for a in accounts if a['is_locked']],
    }
    return render_template('admin.html', accounts=accounts, stats=stats, me=_own_row(db, session['user_id']))


@app.route('/admin/user/<int:user_id>')
@admin_required
def admin_user(user_id):
    row = _own_row(get_db(), user_id)
    if not row:
        abort(404)
    return render_template('admin_user.html', acct=row, probs=_row_probs(row))


def _admin_action(sql, user_id, msg, category='success'):
    db = get_db()
    db.execute(sql, (user_id,))
    db.commit()
    _sync_to_sheets()
    flash(msg, category)


@app.post('/admin/approve/<int:user_id>')
@admin_required
def admin_approve(user_id):
    target = _own_row(get_db(), user_id)
    if not target or target['role'] != 'admin':
        abort(404)
    if target['user_id'] == session['user_id']:
        abort(403)
    _admin_action('UPDATE patient_details SET is_approved = 1 WHERE user_id = ?', user_id,
                  f"{target['username']} is now an approved administrator.")
    mailer.send_admin_approved_email(_mail_user(_own_row(get_db(), user_id)))
    return redirect(url_for('admin_dashboard'))


@app.post('/admin/reject/<int:user_id>')
@admin_required
def admin_reject(user_id):
    target = _own_row(get_db(), user_id)
    if not target or target['role'] != 'admin' or target['is_approved']:
        abort(404)
    mail = _mail_user(target)
    _admin_action('DELETE FROM patient_details WHERE user_id = ?', user_id,
                  f"Admin request from {target['username']} rejected.", 'info')
    mailer.send_admin_rejected_email(mail)
    return redirect(url_for('admin_dashboard'))


@app.post('/admin/unlock/<int:user_id>')
@admin_required
def admin_unlock(user_id):
    target = _own_row(get_db(), user_id)
    if not target or not target['is_locked']:
        abort(404)
    _admin_action('UPDATE patient_details SET is_locked = 0, failed_attempts = 0, locked_at = NULL WHERE user_id = ?',
                  user_id, f"{target['username']} is unlocked and can log in again.")
    mailer.send_account_unlocked_email(_mail_user(target))
    return redirect(url_for('admin_dashboard'))


if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG') == '1')
