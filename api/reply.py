"""The server behind the invite page's Send button.

index.html POSTs the answer here as JSON and reads the outcome from the status
code, so these are a contract with it (see SEND_ERRORS in the page):

    200              sent
    422              'rejected'  - the answer didn't look like an answer
    429              'busy'      - too many tries
    404 / 405 / 501  'noserver'  - a plain file host answered instead of this
    anything else    a JSON body {"reason": ...} naming what is misconfigured:
                     not_configured | gmail_login | gmail_unreachable

Configuration lives in environment variables, never in the repo:

    GMAIL_USER          the Gmail address that sends the mail
    GMAIL_APP_PASSWORD  a 16-character Google app password, not the password
    REPLY_TO_EMAIL      where the answer lands (defaults to GMAIL_USER)
"""

import json
import os
import re
import smtplib
import socket
import time
from datetime import date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html import escape
from http.server import BaseHTTPRequestHandler
from threading import Lock

MAX_BODY = 64 * 1024
DRAIN_CAP = 1024 * 1024  # how much of an oversized body we'll read just to answer it
MAX_NOTE = 600
RATE_WINDOW = 600  # seconds
RATE_MAX = 6       # accepted answers per window

ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June',
          'July', 'August', 'September', 'October', 'November', 'December')

# Warm-instance memory only; a cold start forgets both. That is deliberate. It is
# enough to swallow the page's own one retry and an impatient double click, and a
# real store isn't worth it for a page with one guest.
_lock = Lock()
_seen_rids = {}  # rid -> when it was accepted
_accepted = []   # timestamps, for the rate limit


def _prune(now):
    for rid, seen in list(_seen_rids.items()):
        if now - seen > 3600:
            del _seen_rids[rid]
    while _accepted and now - _accepted[0] > RATE_WINDOW:
        _accepted.pop(0)


def _date_text(iso):
    y, m, d = (int(part) for part in iso.split('-'))
    return '%s, %d %s %d' % (WEEKDAYS[date(y, m, d).weekday()], d, MONTHS[m - 1], y)


def _clean(payload):
    """Return (answer, None) when the payload is an answer, else (None, reason)."""
    if not isinstance(payload, dict):
        return None, 'not an object'

    door = payload.get('door')
    if door not in (1, 2, 3):
        return None, 'door out of range'

    iso = payload.get('dateISO')
    if not isinstance(iso, str) or not ISO_DATE.match(iso):
        return None, 'dateISO malformed'
    try:
        date(*(int(part) for part in iso.split('-')))
    except ValueError:
        return None, 'dateISO is not a real date'

    time_text = payload.get('timeText')
    if not isinstance(time_text, str) or not time_text.strip():
        return None, 'timeText missing'

    rid = payload.get('rid')
    if not isinstance(rid, str) or not 8 <= len(rid) <= 128:
        return None, 'rid missing'

    def text(key, limit):
        value = payload.get(key)
        return value.strip()[:limit] if isinstance(value, str) else ''

    attempts = payload.get('noAttempts')
    return {
        'door': door,
        'doorName': text('doorName', 80) or 'Door %d' % door,
        'plan': text('plan', 600),
        'dateISO': iso,
        'dateText': _date_text(iso),
        'timeText': time_text.strip()[:40],
        'timeLabel': text('timeLabel', 40),
        'sunsetText': text('sunsetText', 40),
        # The page already caps the note; cap it again rather than lose the answer.
        'note': text('note', MAX_NOTE),
        'noAttempts': attempts if isinstance(attempts, int) and 0 <= attempts <= 999 else 0,
        'caved': bool(payload.get('caved')),
        'rid': rid,
    }, None


def _compose(answer, sender, recipient):
    when = '%s at %s' % (answer['dateText'], answer['timeText'])
    label = answer['timeLabel']
    if label:
        when += ' (%s)' % label
    if answer['sunsetText']:
        when += ', sunset %s' % answer['sunsetText']

    lines = ['She said yes.', '', 'Door %d - %s' % (answer['door'], answer['doorName']), when]
    if answer['plan']:
        lines += ['', answer['plan']]
    if answer['note']:
        lines += ['', 'She wrote:', answer['note']]

    footnotes = []
    if answer['noAttempts']:
        footnotes.append('No was pressed %d time%s first.'
                         % (answer['noAttempts'], '' if answer['noAttempts'] == 1 else 's'))
    if answer['caved']:
        footnotes.append('The yes came from the No button once it gave up.')
    if footnotes:
        lines += [''] + footnotes

    msg = EmailMessage()
    msg['Subject'] = 'Yes - %s, %s' % (answer['doorName'], answer['dateText'])
    msg['From'] = sender
    msg['To'] = recipient
    msg['Date'] = formatdate(localtime=True)
    # Keyed on the answer id, so a mail server that sees the same answer twice
    # can tell it is the same answer.
    msg['Message-ID'] = make_msgid(idstring=answer['rid'][:64])
    msg.set_content('\n'.join(lines))

    note_html = ''
    if answer['note']:
        note_html = ('<p style="margin:24px 0 6px;color:#6b6b6b">She wrote:</p>'
                     '<blockquote style="margin:0;padding:12px 16px;border-left:2px solid #d8d4cc;'
                     'white-space:pre-wrap">%s</blockquote>' % escape(answer['note']))
    msg.add_alternative(
        '<div style="font:16px/1.55 -apple-system,Segoe UI,sans-serif;color:#1c1c1c;max-width:34em">'
        '<p style="margin:0 0 20px;font-size:20px">She said yes.</p>'
        '<p style="margin:0 0 4px;font-weight:600">Door %d - %s</p>'
        '<p style="margin:0 0 18px;color:#3d3d3d">%s</p>'
        '%s%s'
        '<p style="margin:28px 0 0;color:#8a8a8a;font-size:13px">%s</p>'
        '</div>' % (
            answer['door'], escape(answer['doorName']), escape(when),
            '<p style="margin:0;color:#3d3d3d">%s</p>' % escape(answer['plan']) if answer['plan'] else '',
            note_html,
            escape(' '.join(footnotes)),
        ), subtype='html')
    return msg


class handler(BaseHTTPRequestHandler):
    def _reply(self, status, payload=None):
        body = json.dumps(payload or {}).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            return self._reply(422, {'reason': 'bad_length'})
        if length <= 0 or length > MAX_BODY:
            # Drain what the client is still sending, so it reads the 422 instead of
            # a connection dropped under it. Vercel buffers the whole request before
            # calling us, so this costs nothing there; it matters on a direct one.
            remaining = min(length, DRAIN_CAP)
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            return self._reply(422, {'reason': 'bad_length'})

        try:
            payload = json.loads(self.rfile.read(length).decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._reply(422, {'reason': 'bad_json'})

        answer, why = _clean(payload)
        if answer is None:
            return self._reply(422, {'reason': why})

        sender = (os.environ.get('GMAIL_USER') or '').strip()
        password = (os.environ.get('GMAIL_APP_PASSWORD') or '').strip()
        recipient = (os.environ.get('REPLY_TO_EMAIL') or '').strip() or sender
        if not sender or not password:
            return self._reply(500, {'reason': 'not_configured'})

        now = time.time()
        with _lock:
            _prune(now)
            # The page retries once after a lost reply, with the same answer id. If
            # that first attempt did land, tell it yes rather than send a second mail.
            if answer['rid'] in _seen_rids:
                return self._reply(200, {'ok': True, 'duplicate': True})
            if len(_accepted) >= RATE_MAX:
                return self._reply(429, {'reason': 'busy'})

        try:
            # Gmail revokes an app password by refusing the login, so that case is
            # told apart from the network below: one needs a new password, the
            # other needs nothing but patience.
            with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20) as smtp:
                smtp.login(sender, password)
                smtp.send_message(_compose(answer, sender, recipient))
        except smtplib.SMTPAuthenticationError:
            return self._reply(502, {'reason': 'gmail_login'})
        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected,
                socket.timeout, socket.gaierror, OSError):
            return self._reply(502, {'reason': 'gmail_unreachable'})
        except smtplib.SMTPException:
            return self._reply(500, {'reason': 'smtp'})

        with _lock:
            _seen_rids[answer['rid']] = now
            _accepted.append(now)
        return self._reply(200, {'ok': True})

    # Only the page talks to this, and only with POST.
    def do_GET(self):
        self._reply(405, {'reason': 'post_only'})

    def log_message(self, fmt, *args):  # keep the answer out of the logs
        pass
