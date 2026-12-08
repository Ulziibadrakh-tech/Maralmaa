"""Exercise reply.py against the contract index.html expects.

No dependencies and no deploy needed: run it with `py tests/test_reply.py`.

It lives outside api/ on purpose — Vercel turns every file in there into an
endpoint, and this one is not one.
"""
import importlib.util
import json
import os
import pathlib
import sys
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer

SRC = pathlib.Path(__file__).resolve().parents[1] / "api" / "reply.py"
spec = importlib.util.spec_from_file_location("reply", str(SRC))
reply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reply)

GOOD = {
    "door": 2, "doorName": "Canvas & Art",
    "plan": "A painting class where we each paint our own canvas.",
    "dateISO": "2026-03-14", "timeText": "7:00 pm", "timeLabel": "Evening",
    "sunsetText": None, "note": "yes :) <b>finally</b>",
    "noAttempts": 3, "caved": True,
    "rid": "11111111-2222-3333-4444-555555555555",
}

fails = []


def check(name, got, want):
    ok = got == want
    print(("  PASS  " if ok else "  FAIL  ") + name + "   got=%r want=%r" % (got, want))
    if not ok:
        fails.append(name)


print("_clean")
answer, why = reply._clean(GOOD)
check("valid payload accepted", why, None)
check("date rendered", answer["dateText"], "Saturday, 14 March 2026")
check("note kept", answer["note"], "yes :) <b>finally</b>")
check("sunset None -> empty", answer["sunsetText"], "")

for name, bad in [
    ("door 0", {**GOOD, "door": 0}),
    ("door as string", {**GOOD, "door": "2"}),
    ("date 2026-02-30", {**GOOD, "dateISO": "2026-02-30"}),
    ("date malformed", {**GOOD, "dateISO": "14/03/2026"}),
    ("timeText blank", {**GOOD, "timeText": "   "}),
    ("rid missing", {k: v for k, v in GOOD.items() if k != "rid"}),
    ("not an object", ["nope"]),
]:
    check(name + " rejected", reply._clean(bad)[0], None)

check("long note truncated",
      len(reply._clean({**GOOD, "note": "x" * 5000})[0]["note"]), 600)
check("huge noAttempts falls back to 0",
      reply._clean({**GOOD, "noAttempts": 10 ** 9})[0]["noAttempts"], 0)

print("\n_compose")
msg = reply._compose(answer, "from@gmail.com", "to@gmail.com")
check("subject", msg["Subject"], "Yes - Canvas & Art, Saturday, 14 March 2026")
plain = msg.get_body(("plain",)).get_content()
html = msg.get_body(("html",)).get_content()
check("plain has the time", "Saturday, 14 March 2026 at 7:00 pm (Evening)" in plain, True)
check("plain has the note", "yes :) <b>finally</b>" in plain, True)
check("plain counts the No presses", "No was pressed 3 times first." in plain, True)
check("plain mentions the caved yes", "once it gave up" in plain, True)
check("html escapes the note", "&lt;b&gt;finally&lt;/b&gt;" in html, True)
check("html did not inject raw tag", "<b>finally</b>" in html, False)

print("\nover HTTP")
srv = HTTPServer(("127.0.0.1", 0), reply.handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]


def post(payload, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode()
    req = urllib.request.Request(base + "/api/reply", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def get():
    try:
        with urllib.request.urlopen(base + "/api/reply", timeout=10) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code


os.environ.pop("GMAIL_USER", None)
os.environ.pop("GMAIL_APP_PASSWORD", None)
status, body = post(GOOD)
check("no env -> 500", status, 500)
check("no env -> reason the page maps to 'setup'", body.get("reason"), "not_configured")

status, _ = post({**GOOD, "door": 9})
check("bad door -> 422 ('rejected')", status, 422)
status, _ = post(None, raw=b"{not json")
check("bad json -> 422", status, 422)
status, _ = post(None, raw=b"")
check("empty body -> 422", status, 422)
status, _ = post(None, raw=b"x" * (65 * 1024))
check("oversized body -> 422", status, 422)
check("GET -> 405", get(), 405)

# Credentials present but bogus: must come back as a named Gmail reason, never a
# bare 500, so the page can tell her which of the two it was.
os.environ["GMAIL_USER"] = "nobody@example.com"
os.environ["GMAIL_APP_PASSWORD"] = "aaaabbbbccccdddd"
status, body = post(GOOD)
check("bogus creds -> 502", status, 502)
check("bogus creds -> gmail reason",
      body.get("reason") in ("gmail_login", "gmail_unreachable"), True)
print("      (reason was %r)" % body.get("reason"))

# Dedupe only remembers answers that were actually sent, so nothing above should
# have been remembered.
check("nothing sent was remembered", len(reply._seen_rids), 0)

# Prove dedupe and the rate limit with the send step stubbed out.
reply._seen_rids.clear()
reply._accepted.clear()
sent = []
reply._compose = lambda a, s, r: sent.append(a["rid"]) or msg


class FakeSMTP:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        pass

    def send_message(self, m):
        pass


reply.smtplib.SMTP_SSL = FakeSMTP
status, body = post(GOOD)
check("stubbed send -> 200", status, 200)
check("not flagged duplicate", body.get("duplicate"), None)
status, body = post(GOOD)
check("same rid again -> 200", status, 200)
check("flagged duplicate", body.get("duplicate"), True)
check("only one mail composed", len(sent), 1)

for i in range(reply.RATE_MAX + 2):
    status, _ = post({**GOOD, "rid": "rate-limit-probe-%d" % i})
check("rate limit kicks in -> 429 ('busy')", status, 429)

srv.shutdown()
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
