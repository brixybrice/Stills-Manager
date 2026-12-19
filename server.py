from flask import Flask, jsonify, request, send_from_directory, send_file
import os, json, re, threading, webbrowser, base64, io, subprocess, sys
from urllib.parse import unquote

try:
    from PIL import Image
except ImportError:
    subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'Pillow'], stdout=subprocess.DEVNULL)
    from PIL import Image

app = Flask(__name__, static_folder='.', static_url_path='')
current_dir    = None
recursive_mode = False
opened_dirs    = {}   # every folder opened since the server started: { path: recursive }
IMAGE_EXTS     = {'.jpg', '.jpeg', '.png', '.tif', '.tiff'}
JSON_FILE      = '.stills-selections.json'

def nat_key(s):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', s)]

# ── Persistent prefs (survive updates / port changes) ─────────────────────
# localStorage is per-origin (host:port) and the app folder may be replaced on
# update, so the UI mirrors its `stills-*` keys into a file in the user's home.
PREFS_FILE = os.path.join(os.path.expanduser('~'), '.stills-manager', 'settings.json')

@app.route('/api/prefs', methods=['GET'])
def get_prefs():
    try:
        with open(PREFS_FILE, encoding='utf-8') as f:
            return jsonify(json.load(f))
    except (OSError, ValueError):
        return jsonify({})

@app.route('/api/prefs', methods=['POST'])
def save_prefs():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'invalid'}), 400
    data = {k: v for k, v in data.items() if k.startswith('stills-') and isinstance(v, str)}
    os.makedirs(os.path.dirname(PREFS_FILE), exist_ok=True)
    tmp = PREFS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    os.replace(tmp, PREFS_FILE)
    return jsonify({'ok': True})

# ── Gmail sending (OAuth, scope gmail.send only) ──────────────────────────
# Secrets and the recipients list live in ~/.stills-manager/mail/ — never in the project
# folder, which may sit in Dropbox / git.
MAIL_DIR         = os.path.join(os.path.expanduser('~'), '.stills-manager', 'mail')
CLIENT_SECRET_FP = os.path.join(MAIL_DIR, 'client_secret.json')
TOKEN_FP         = os.path.join(MAIL_DIR, 'token.json')
ACCOUNT_FP       = os.path.join(MAIL_DIR, 'account.json')
RECIPIENTS_FP    = os.path.join(MAIL_DIR, 'recipients.json')
MAIL_LOG_FP      = os.path.join(MAIL_DIR, 'mail-log.jsonl')
MAIL_SCOPES      = ['https://www.googleapis.com/auth/gmail.send',
                    'https://www.googleapis.com/auth/userinfo.email', 'openid']
MAIL_MAX_BYTES   = 24 * 1024 * 1024   # Gmail limit is 25 MB per message, base64 included
EMAIL_RE         = re.compile(r'^[^@\s<>",;]+@[^@\s<>",;]+\.[^@\s<>",;]+$')
_MAIL_AUTH_LOCK  = threading.Lock()

def _mail_write(path, data, mode=0o600):
    os.makedirs(MAIL_DIR, mode=0o700, exist_ok=True)
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, path)

def _mail_read(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default

def _mail_guard():
    """Sending mail is sensitive: only answer the app's own page on this machine
    (rejects requests triggered from another website open in the browser)."""
    allowed = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
    if request.host not in allowed:
        return jsonify({'error': 'Forbidden host'}), 403
    origin = request.headers.get('Origin')
    if origin and origin.split('://', 1)[-1] not in allowed:
        return jsonify({'error': 'Forbidden origin'}), 403
    return None

def _mail_libs():
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        return Credentials, Request, InstalledAppFlow, build
    except ImportError:
        return None

def _mail_credentials():
    libs = _mail_libs()
    if not libs or not os.path.exists(TOKEN_FP):
        return None
    Credentials, Request, _, _ = libs
    creds = Credentials.from_authorized_user_file(TOKEN_FP, MAIL_SCOPES)
    if not creds.valid:
        if creds.refresh_token:
            creds.refresh(Request())
            _mail_write(TOKEN_FP, creds.to_json())
        else:
            return None
    return creds

@app.route('/api/mail/status')
def mail_status():
    bad = _mail_guard()
    if bad: return bad
    libs = _mail_libs() is not None
    account = _mail_read(ACCOUNT_FP, {}) or {}
    return jsonify({'libs': libs, 'has_client_secret': os.path.exists(CLIENT_SECRET_FP),
                    'connected': libs and os.path.exists(TOKEN_FP) and bool(account.get('email')),
                    'email': account.get('email', '')})

@app.route('/api/mail/client-secret', methods=['POST'])
def mail_client_secret():
    bad = _mail_guard()
    if bad: return bad
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('installed'), dict) \
            or not data['installed'].get('client_id') or not data['installed'].get('client_secret'):
        return jsonify({'error': 'Not a Google OAuth "Desktop app" client_secret.json'}), 400
    _mail_write(CLIENT_SECRET_FP, data)
    return jsonify({'ok': True})

@app.route('/api/mail/auth', methods=['POST'])
def mail_auth():
    bad = _mail_guard()
    if bad: return bad
    libs = _mail_libs()
    if not libs:
        return jsonify({'error': 'Google libraries missing — run: pip install -r requirements.txt'}), 501
    if not os.path.exists(CLIENT_SECRET_FP):
        return jsonify({'error': 'Import client_secret.json first'}), 400
    if not _MAIL_AUTH_LOCK.acquire(blocking=False):
        return jsonify({'error': 'A connection is already in progress'}), 409
    try:
        _, _, InstalledAppFlow, build = libs
        flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_FP, MAIL_SCOPES)
        creds = flow.run_local_server(host='127.0.0.1', port=0, open_browser=True, timeout_seconds=180)
        email = build('oauth2', 'v2', credentials=creds, cache_discovery=False).userinfo().get().execute().get('email', '')
        _mail_write(TOKEN_FP, creds.to_json())
        _mail_write(ACCOUNT_FP, {'email': email})
        return jsonify({'ok': True, 'email': email})
    except Exception as e:
        return jsonify({'error': f'Connection failed: {e}'}), 500
    finally:
        _MAIL_AUTH_LOCK.release()

@app.route('/api/mail/disconnect', methods=['POST'])
def mail_disconnect():
    bad = _mail_guard()
    if bad: return bad
    for fp in (TOKEN_FP, ACCOUNT_FP):
        try: os.remove(fp)
        except OSError: pass
    return jsonify({'ok': True})

@app.route('/api/mail/send', methods=['POST'])
def mail_send():
    bad = _mail_guard()
    if bad: return bad
    from email.message import EmailMessage
    from email.utils import formataddr
    d = request.get_json(silent=True) or {}
    to, name = str(d.get('to', '')).strip(), str(d.get('name', '')).strip()
    subject, body = str(d.get('subject', '')), str(d.get('body', ''))
    if not EMAIL_RE.match(to):
        return jsonify({'error': f'Invalid address: {to}'}), 400
    atts = d.get('attachments') or []
    try:
        raws = [(re.sub(r'[\\/\r\n]', '_', str(a.get('filename') or 'attachment.pdf')),
                 base64.b64decode(str(a.get('data', '')).split(',', 1)[-1])) for a in atts]
    except Exception:
        return jsonify({'error': 'Invalid attachment'}), 400
    if sum(len(r) for _, r in raws) > MAIL_MAX_BYTES * 3 // 4:
        return jsonify({'error': 'Attachments too large for Gmail (25 MB limit)'}), 413
    creds = _mail_credentials()
    if not creds:
        return jsonify({'error': 'Gmail not connected (Settings › Email)'}), 401
    msg = EmailMessage()
    try:
        msg['To'] = formataddr((name, to)) if name else to
        msg['Subject'] = subject
        msg.set_content(body)
        for fn, raw in raws:
            msg.add_attachment(raw, maintype='application', subtype='pdf', filename=fn)
    except ValueError as e:
        return jsonify({'error': f'Invalid message: {e}'}), 400
    entry = {'ts': __import__('time').strftime('%Y-%m-%d %H:%M:%S'), 'to': to, 'subject': subject,
             'files': [fn for fn, _ in raws]}
    try:
        build = _mail_libs()[3]
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        res = build('gmail', 'v1', credentials=creds, cache_discovery=False) \
            .users().messages().send(userId='me', body={'raw': raw}).execute()
        entry['status'] = 'sent'
        _mail_log(entry)
        return jsonify({'ok': True, 'id': res.get('id')})
    except Exception as e:
        entry['status'] = f'error: {e}'
        _mail_log(entry)
        return jsonify({'error': f'Gmail refused the message: {e}'}), 502

def _mail_log(entry):
    try:
        os.makedirs(MAIL_DIR, mode=0o700, exist_ok=True)
        with open(MAIL_LOG_FP, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except OSError:
        pass

@app.route('/api/mail/recipients', methods=['GET'])
def mail_get_recipients():
    bad = _mail_guard()
    if bad: return bad
    return jsonify(_mail_read(RECIPIENTS_FP, {'recipients': []}))

@app.route('/api/mail/recipients', methods=['POST'])
def mail_save_recipients():
    bad = _mail_guard()
    if bad: return bad
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or not isinstance(d.get('recipients'), list):
        return jsonify({'error': 'Invalid recipients file'}), 400
    clean = []
    for r in d['recipients']:
        if not isinstance(r, dict):
            return jsonify({'error': 'Invalid recipient entry'}), 400
        email = str(r.get('email', '')).strip()
        if email and not EMAIL_RE.match(email):
            return jsonify({'error': f'Invalid address: {email}'}), 400
        clean.append({'name': str(r.get('name', '')).strip(), 'email': email,
                      'enabled': bool(r.get('enabled', True)),
                      'watermark': bool(r.get('watermark', True)),
                      'closedSet': bool(r.get('closedSet', False))})
    _mail_write(RECIPIENTS_FP, {'recipients': clean}, 0o600)
    return jsonify({'ok': True, 'recipients': clean})

# ── Static ────────────────────────────────────────────────────────────────
@app.route('/api/ping')
def ping():
    return jsonify({'ok': True})

@app.route('/')
@app.route('/stills')
@app.route('/report')
def index():
    return send_from_directory('.', 'index.html')

# ── Browse filesystem ─────────────────────────────────────────────────────
@app.route('/api/browse')
def browse():
    path = request.args.get('path', os.path.expanduser('~'))
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        path = os.path.dirname(path)
    try:
        dirs = []
        for name in sorted(os.listdir(path), key=nat_key):
            if name.startswith('.'): continue
            full = os.path.join(path, name)
            if os.path.isdir(full):
                dirs.append({'name': name, 'path': full})
        parent = os.path.dirname(path)
        img_count = sum(1 for f in os.listdir(path)
                        if os.path.splitext(f)[1].lower() in IMAGE_EXTS)
        return jsonify({'path': path, 'parent': parent if parent != path else None,
                        'dirs': dirs, 'image_count': img_count})
    except PermissionError:
        return jsonify({'path': path, 'parent': os.path.dirname(path), 'dirs': [], 'error': 'Permission denied'})

# ── Open folder ───────────────────────────────────────────────────────────
@app.route('/api/open', methods=['POST'])
def open_dir():
    global current_dir, recursive_mode
    path = os.path.abspath(os.path.expanduser(request.json.get('path', '')))
    if not os.path.isdir(path):
        return jsonify({'error': 'Not a directory'}), 400
    current_dir    = path
    recursive_mode = bool(request.json.get('recursive', False))
    opened_dirs[path] = recursive_mode
    return jsonify({'ok': True, 'path': path, 'name': os.path.basename(path), 'recursive': recursive_mode})

def request_folder():
    """(folder, recursive) of the calling tab. Each tab names its own folder, so two tabs on two
    folders don't serve or save into each other's; only folders opened through /api/open are accepted."""
    asked = request.args.get('dir') or unquote(request.headers.get('X-Stills-Dir', ''))
    if asked:
        return (asked, opened_dirs[asked]) if asked in opened_dirs else (None, False)
    return current_dir, recursive_mode

# ── List images ───────────────────────────────────────────────────────────
@app.route('/api/images')
def list_images():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'error': 'No folder open'}), 400
    images = []
    if recursive_mode:
        for root, dirs, files in os.walk(current_dir):
            dirs[:] = sorted([d for d in dirs if not d.startswith('.')], key=nat_key)
            for name in sorted(files, key=nat_key):
                if os.path.splitext(name)[1].lower() in IMAGE_EXTS:
                    rel = os.path.relpath(os.path.join(root, name), current_dir)
                    images.append(rel)
    else:
        images = [n for n in os.listdir(current_dir)
                  if os.path.splitext(n)[1].lower() in IMAGE_EXTS]
        images.sort(key=nat_key)
    return jsonify({'images': images, 'folder': current_dir, 'name': os.path.basename(current_dir)})

# ── Serve image ───────────────────────────────────────────────────────────
@app.route('/api/image/<path:filename>')
def get_image(filename):
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'error': 'No folder open'}), 400
    ext = os.path.splitext(filename)[1].lower()
    if ext in ('.tif', '.tiff'):
        try:
            full = os.path.join(current_dir, filename)
            with Image.open(full) as img:
                img = img.convert('RGB')
                buf = io.BytesIO()
                img.save(buf, format='JPEG', quality=92)
                buf.seek(0)
            return send_file(buf, mimetype='image/jpeg')
        except Exception as e:
            return jsonify({'error': str(e)}), 500
    return send_from_directory(current_dir, filename)

# ── Selections ────────────────────────────────────────────────────────────
@app.route('/api/selections', methods=['GET'])
def get_selections():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({}), 200
    p = os.path.join(current_dir, JSON_FILE)
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f:
                return jsonify(json.load(f))
        except Exception:
            pass
    return jsonify({})

@app.route('/api/selections', methods=['POST'])
def save_selections():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'error': 'No folder open'}), 400
    p = os.path.join(current_dir, JSON_FILE)
    try:
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(request.json, f, indent=2, ensure_ascii=False)
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── Stills metadata ──────────────────────────────────────────────────────
@app.route('/api/metadata')
def get_metadata():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify(None), 200
    combined = {}
    walk_dirs = []
    force_recursive = request.args.get('recursive', '0') == '1'
    if recursive_mode or force_recursive:
        for root, dirs, _ in os.walk(current_dir):
            dirs[:] = sorted([d for d in dirs if not d.startswith('.')], key=nat_key)
            walk_dirs.append(root)
    else:
        walk_dirs = [current_dir]
    try:
        for dirpath in walk_dirs:
            for name in sorted(os.listdir(dirpath)):
                if not name.startswith('.'):
                    continue
                if not (name.endswith('_clips.json') or name.endswith('_stills_metadata.json')):
                    continue
                p = os.path.join(dirpath, name)
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    if 'clips' in data:
                        combined.setdefault('clips', []).extend(data['clips'])
                        if 'timeline' not in combined:
                            combined['timeline'] = data.get('timeline', '')
                    if 'markers_metadata' in data:
                        # Prefix each frame key with the folder's relative path to avoid
                        # collisions when combining multiple days (each day
                        # restarts frame numbering from its own timeline origin)
                        # and the JSON name: two timelines can share one folder.
                        rel = os.path.relpath(dirpath, current_dir).replace(os.sep, '/')
                        prefix = f'{rel}/{name}/'
                        for v in data['markers_metadata'].values():
                            v['still_dir'] = '' if rel == '.' else rel
                        prefixed = {prefix + k: v for k, v in data['markers_metadata'].items()}
                        combined.setdefault('markers_metadata', {}).update(prefixed)
                except Exception:
                    pass
    except Exception:
        pass
    if combined:
        # Stills really on disk: the UI links clips to these, not to the names listed in the JSON
        combined['stills'] = [
            os.path.relpath(os.path.join(d, n), current_dir).replace(os.sep, '/')
            for d in walk_dirs for n in os.listdir(d)
            if not n.startswith('.') and os.path.splitext(n)[1].lower() in IMAGE_EXTS]
    return jsonify(combined if combined else None), 200

# ── Aggregate all sub-folder selections ──────────────────────────────────
@app.route('/api/aggregate-selections')
def aggregate_selections():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'error': 'No folder open'}), 400
    seen = set()
    images = []
    folders = []       # ordered list of source folder rel paths
    image_folder = {}  # { image_rel_path: folder_rel_path }
    for root, dirs, files in os.walk(current_dir):
        dirs[:] = sorted([d for d in dirs if not d.startswith('.')], key=nat_key)
        if root == current_dir:
            continue  # skip root — it's the merge destination, not a source
        json_path = os.path.join(root, JSON_FILE)
        if not os.path.exists(json_path):
            continue
        rel_folder = os.path.relpath(root, current_dir).replace(os.sep, '/')
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            sel_data = data.get('selections', {})
            sel_order = data.get('selOrder', list(sel_data.keys()))
            folder_imgs = []
            for tab_name in sel_order:
                for img in sel_data.get(tab_name, []):
                    abs_img = os.path.join(root, img)
                    rel = os.path.relpath(abs_img, current_dir).replace(os.sep, '/')
                    if rel not in seen and os.path.exists(abs_img):
                        seen.add(rel)
                        folder_imgs.append(rel)
                        image_folder[rel] = rel_folder
            if folder_imgs:
                folders.append(rel_folder)
                images.extend(folder_imgs)
        except Exception:
            pass
    return jsonify({'images': images, 'folder_count': len(folders),
                    'folders': folders, 'image_folder': image_folder})

# ── File modification dates ───────────────────────────────────────────────
@app.route('/api/file-dates')
def file_dates():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'dates': {}}), 200
    dates = {}
    if recursive_mode:
        for root, dirs, files in os.walk(current_dir):
            dirs[:] = sorted([d for d in dirs if not d.startswith('.')], key=nat_key)
            for name in files:
                if os.path.splitext(name)[1].lower() in IMAGE_EXTS:
                    full = os.path.join(root, name)
                    rel = os.path.relpath(full, current_dir).replace(os.sep, '/')
                    try:
                        dates[rel] = os.path.getmtime(full)
                    except Exception:
                        pass
    else:
        for name in os.listdir(current_dir):
            if os.path.splitext(name)[1].lower() in IMAGE_EXTS:
                full = os.path.join(current_dir, name)
                try:
                    dates[name] = os.path.getmtime(full)
                except Exception:
                    pass
    return jsonify({'dates': dates})

# ── Reveal file in Finder (macOS) ────────────────────────────────────────
@app.route('/api/reveal', methods=['POST'])
def reveal_file():
    current_dir, recursive_mode = request_folder()
    if not current_dir:
        return jsonify({'error': 'No folder open'}), 400
    rel = request.json.get('path', '')
    if not rel:
        return jsonify({'error': 'Missing path'}), 400
    full = os.path.abspath(os.path.join(current_dir, rel))
    if not full.startswith(current_dir):
        return jsonify({'error': 'Invalid path'}), 403
    if not os.path.exists(full):
        return jsonify({'error': 'File not found'}), 404
    try:
        subprocess.run(['open', '-R', full], check=False)
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── Save exported file ───────────────────────────────────────────────────
@app.route('/api/save-file', methods=['POST'])
def save_file():
    data     = request.json or {}
    dir_path = os.path.expanduser(data.get('path', ''))
    filename = data.get('filename', '')
    data_uri = data.get('data', '')
    subfolder= data.get('subfolder', '').strip()

    if not dir_path or not filename:
        return jsonify({'error': 'Missing path or filename'}), 400

    target = os.path.join(dir_path, subfolder) if subfolder else dir_path
    try:
        os.makedirs(target, exist_ok=True)
        full_path = os.path.join(target, filename)
        if ',' in data_uri:
            raw = base64.b64decode(data_uri.split(',', 1)[1])
        else:
            raw = base64.b64decode(data_uri)
        with open(full_path, 'wb') as f:
            f.write(raw)
        return jsonify({'ok': True, 'path': full_path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ── Start ─────────────────────────────────────────────────────────────────
# Not 5000: macOS AirPlay Receiver (ControlCenter) listens on it and answers 403, and browsers
# keep reusing that connection after our server comes back.
PORT = int(os.environ.get('STILLS_PORT', 5001))

def _open_browser():
    import time; time.sleep(0.9)
    webbrowser.open(f'http://127.0.0.1:{PORT}')

if __name__ == '__main__':
    print(f'\n  Stills Manager → http://127.0.0.1:{PORT}\n  Ctrl+C to stop\n')
    threading.Thread(target=_open_browser, daemon=True).start()
    app.run(host='127.0.0.1', port=PORT, debug=False)
