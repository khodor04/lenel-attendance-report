import sys
import json
import uuid
import hashlib
import secrets
import threading
import mimetypes
from datetime import date
from functools import wraps
from pathlib import Path

# Dev mode: add parent dir so config/database/etc. are importable
if not getattr(sys, 'frozen', False):
    _parent = str(Path(__file__).parent.parent)
    if _parent not in sys.path:
        sys.path.insert(0, _parent)

from flask import (Flask, render_template, redirect, url_for,
                   request, session, jsonify, flash)

# Template path differs between frozen EXE and dev
if getattr(sys, 'frozen', False):
    _tmpl = str(Path(sys._MEIPASS) / 'templates')
else:
    _tmpl = str(Path(__file__).parent / 'templates')

app = Flask(__name__, template_folder=_tmpl, static_folder=None)


# ── Secret key ────────────────────────────────────────────────────────────────

def _init_secret() -> str:
    import config as _c
    key = _c.get_setting('web_secret_key', '')
    if not key:
        key = secrets.token_hex(32)
        _c.set_setting('web_secret_key', key)
    return key


# ── Password helpers ──────────────────────────────────────────────────────────

def _hash(pw: str) -> str:
    return hashlib.sha256(pw.encode()).hexdigest()


def _check_login(username: str, password: str) -> bool:
    import config as _c
    u = _c.get_setting('web_username', 'admin')
    h = _c.get_setting('web_password_hash', _hash('admin'))
    return username == u and _hash(password) == h


# ── Auth decorator ────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return decorated


# ── Async job tracker ─────────────────────────────────────────────────────────

_jobs: dict = {}
_jobs_lock = threading.Lock()

# token -> absolute file path  (for secure download)
_download_tokens: dict = {}
_tokens_lock = threading.Lock()


def _new_job() -> str:
    jid = str(uuid.uuid4())
    with _jobs_lock:
        _jobs[jid] = {'status': 'running', 'message': 'Starting…', 'files': []}
    return jid


def _set_job(jid: str, status: str, message: str, files: list = None):
    tokens = []
    for path in (files or []):
        tok = str(uuid.uuid4())
        with _tokens_lock:
            _download_tokens[tok] = path
        tokens.append({'token': tok, 'name': Path(path).name})
    with _jobs_lock:
        _jobs[jid] = {'status': status, 'message': message, 'files': tokens}


# ── Auth routes ───────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return redirect(url_for('dashboard') if session.get('logged_in') else url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        if _check_login(request.form.get('username', ''),
                        request.form.get('password', '')):
            session['logged_in'] = True
            session['username'] = request.form['username']
            return redirect(request.args.get('next') or url_for('dashboard'))
        error = 'Invalid username or password.'
    return render_template('login.html', error=error)


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# ── Dashboard ─────────────────────────────────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    import config
    profiles = config.get_report_profiles()
    logs = config.get_activity_logs(10)
    return render_template('dashboard.html', profiles=profiles, logs=logs)


@app.route('/dashboard/run_now/<int:pid>', methods=['POST'])
@login_required
def run_now(pid):
    import config, scheduler
    profile = config.get_report_profile(pid)
    if not profile:
        return jsonify({'error': 'Profile not found'}), 404
    start_date, end_date = scheduler.get_missed_date_range(profile)
    if start_date is None:
        return jsonify({'error': 'Could not determine date range'}), 400
    jid = _new_job()

    def _run():
        ok, result, files = scheduler.generate_and_send(profile, start_date, end_date)
        if ok:
            n = len(result) if isinstance(result, list) else '?'
            _set_job(jid, 'done',
                     f'{n} records — {start_date.strftime("%d-%b-%Y")} to {end_date.strftime("%d-%b-%Y")}',
                     files=files)
        else:
            _set_job(jid, 'error', str(result))

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({'job_id': jid})


# ── Generate report ───────────────────────────────────────────────────────────

@app.route('/generate')
@login_required
def generate():
    return render_template('generate.html', companies=_get_companies())


@app.route('/generate/start', methods=['POST'])
@login_required
def generate_start():
    import config, scheduler
    data = request.get_json() or {}
    try:
        start_date = date.fromisoformat(data['start_date'])
        end_date   = date.fromisoformat(data['end_date'])
    except Exception:
        return jsonify({'error': 'Invalid date range'}), 400

    jid = _new_job()
    profile = {
        'id':              '__web__',
        'name':            data.get('title', 'Report'),
        'title':           data.get('title', 'Report'),
        'output_folder':   config.get_setting('output_folder',
                               str(Path.home() / 'Documents' / 'LenelReports')),
        'include_excel':   1 if data.get('include_excel', True)  else 0,
        'include_pdf':     1 if data.get('include_pdf',   False) else 0,
        'include_remarks': 1 if data.get('include_remarks', True) else 0,
        'recipients':      json.dumps(_parse_emails(data.get('recipients', ''))),
        'cc':              json.dumps(_parse_emails(data.get('cc', ''))),
        'email_subject':   data.get('email_subject', ''),
        'email_body':      data.get('email_body', ''),
        'companies':       json.dumps(data.get('companies', [])),
    }

    def _run():
        ok, result, files = scheduler.generate_and_send(profile, start_date, end_date)
        if ok:
            n = len(result) if isinstance(result, list) else '?'
            _set_job(jid, 'done', f'Done — {n} records generated.', files=files)
        else:
            _set_job(jid, 'error', str(result))

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({'job_id': jid})


@app.route('/generate/status/<jid>')
@login_required
def generate_status(jid):
    with _jobs_lock:
        job = dict(_jobs.get(jid, {'status': 'unknown', 'message': 'Job not found'}))
    return jsonify(job)


# ── Profiles ──────────────────────────────────────────────────────────────────

@app.route('/profiles')
@login_required
def profiles():
    import config
    return render_template('profiles.html', profiles=config.get_report_profiles())


@app.route('/profiles/new', methods=['GET', 'POST'])
@login_required
def profile_new():
    import config
    if request.method == 'POST':
        config.save_report_profile(_profile_from_form(request.form))
        flash('Profile created.', 'success')
        return redirect(url_for('profiles'))
    return render_template('profile_form.html', profile=None,
                           companies=_get_companies(), page_title='New Profile')


@app.route('/profiles/<int:pid>/edit', methods=['GET', 'POST'])
@login_required
def profile_edit(pid):
    import config
    profile = config.get_report_profile(pid)
    if not profile:
        return redirect(url_for('profiles'))
    if request.method == 'POST':
        data = _profile_from_form(request.form)
        data['id'] = pid
        config.save_report_profile(data)
        flash('Profile saved.', 'success')
        return redirect(url_for('profiles'))
    # Decode JSON lists for display in template
    for key in ('recipients', 'cc', 'companies'):
        try:
            profile[key] = json.loads(profile.get(key) or '[]')
        except Exception:
            profile[key] = []
    return render_template('profile_form.html', profile=profile,
                           companies=_get_companies(), page_title='Edit Profile')


@app.route('/profiles/<int:pid>/delete', methods=['POST'])
@login_required
def profile_delete(pid):
    import config
    config.delete_report_profile(pid)
    flash('Profile deleted.', 'success')
    return redirect(url_for('profiles'))


@app.route('/profiles/<int:pid>/toggle', methods=['POST'])
@login_required
def profile_toggle(pid):
    import config
    p = config.get_report_profile(pid)
    if p:
        p['enabled'] = 0 if p.get('enabled') else 1
        for key in ('recipients', 'cc', 'companies'):
            try:
                p[key] = json.loads(p.get(key) or '[]')
            except Exception:
                p[key] = []
        config.save_report_profile(p)
    return redirect(url_for('profiles'))


# ── Settings ──────────────────────────────────────────────────────────────────

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    import config
    if request.method == 'POST':
        _save_settings(request.form)
        flash('Settings saved.', 'success')
        return redirect(url_for('settings'))
    s = config.get_all_settings()
    return render_template('settings.html', s=s)


# ── Logs ──────────────────────────────────────────────────────────────────────

@app.route('/logs')
@login_required
def logs_page():
    import config
    return render_template('logs.html', logs=config.get_activity_logs(500))


# ── Download generated files ──────────────────────────────────────────────────

@app.route('/download/<token>')
@login_required
def download_file(token):
    from flask import send_file, abort
    with _tokens_lock:
        path = _download_tokens.get(token)
    if not path or not Path(path).is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=Path(path).name)


# ── API: test / readers ───────────────────────────────────────────────────────

@app.route('/api/test_db')
@login_required
def api_test_db():
    import database
    ok, msg = database.test_connection()
    return jsonify({'ok': ok, 'message': msg})


@app.route('/api/test_smtp')
@login_required
def api_test_smtp():
    import emailer
    ok, msg = emailer.test_smtp()
    return jsonify({'ok': ok, 'message': msg})


@app.route('/api/readers')
@login_required
def api_readers():
    import database
    try:
        readers = database.get_readers_from_view()
        return jsonify({'ok': True, 'readers': readers})
    except Exception as e:
        return jsonify({'ok': False, 'message': str(e)})


@app.route('/api/archive_threshold')
@login_required
def api_archive_threshold():
    import database
    try:
        days = database.get_archive_threshold_days()
        return jsonify({'ok': True, 'days': days})
    except Exception as e:
        return jsonify({'ok': False, 'message': str(e)})


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_companies() -> list:
    try:
        import database
        return [d['name'] for d in database.get_divisions()]
    except Exception:
        return []


def _parse_emails(raw: str) -> list:
    return [e.strip() for e in raw.replace('\n', ',').split(',') if e.strip()]


def _profile_from_form(form) -> dict:
    return {
        'name':            form.get('name', '').strip(),
        'title':           form.get('title', '').strip(),
        'frequency':       form.get('frequency', 'daily'),
        'run_time':        form.get('run_time', '00:00'),
        'day_of_week':     int(form.get('day_of_week', 0)),
        'day_of_month':    int(form.get('day_of_month', 1)),
        'output_folder':   form.get('output_folder', '').strip(),
        'include_excel':   1 if form.get('include_excel')   else 0,
        'include_pdf':     1 if form.get('include_pdf')     else 0,
        'include_remarks': 1 if form.get('include_remarks') else 0,
        'recipients':      _parse_emails(form.get('recipients', '')),
        'cc':              _parse_emails(form.get('cc', '')),
        'email_subject':   form.get('email_subject', '').strip(),
        'email_body':      form.get('email_body', '').strip(),
        'companies':       form.getlist('companies'),
        'enabled':         1 if form.get('enabled') else 0,
    }


def _save_settings(form):
    import config
    for key in ('db_server', 'db_name', 'db_auth', 'db_user',
                'smtp_server', 'smtp_port', 'smtp_use_tls', 'smtp_user', 'smtp_from',
                'output_folder', 'auto_save_enabled', 'auto_save_time', 'auto_save_folder',
                'alert_email', 'web_username'):
        if key in form:
            config.set_setting(key, form[key].strip())
    for key in ('db_password', 'smtp_password'):
        val = form.get(key, '').strip()
        if val:
            config.set_setting(key, val)
    new_pass = form.get('web_password', '').strip()
    if new_pass:
        config.set_setting('web_password_hash', _hash(new_pass))


def create_app():
    app.secret_key = _init_secret()
    return app


if __name__ == '__main__':
    app.secret_key = _init_secret()
    app.run(host='0.0.0.0', port=5000, debug=False)
