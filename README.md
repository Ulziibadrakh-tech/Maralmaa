# Maralmaa

A one-page invitation. `index.html` is the whole front end — no build step, no
dependencies. It is served as a static file; the only moving part is the Send
button on the last page.

## The Send button

The page POSTs the answer as JSON to `/api/reply`, which `api/reply.py` handles
as a Vercel serverless function and emails on with Gmail. The page reads the
outcome from the status code, so the two files are a contract:

| Response | What the page shows |
| --- | --- |
| `200` | the confirmation page |
| `422` | "The server didn't accept the answer." |
| `429` | "Too many attempts; please wait a few minutes." |
| `404`/`405`/`501` | "There's no server behind this page." |
| other, with `{"reason": ...}` | names the setup problem — see below |

That last row is deliberate: a misconfiguration says what it is, so it gets
fixed before she ever meets it.

| `reason` | What the page shows |
| --- | --- |
| `not_configured` | "Email isn't set up on the server." |
| `gmail_login` | "Gmail refused the login." |
| `gmail_unreachable` | "The server can't reach Gmail." |

## Configuration

Three environment variables, set on the host and never committed:

| Variable | Value |
| --- | --- |
| `GMAIL_USER` | the Gmail address that sends the mail |
| `GMAIL_APP_PASSWORD` | a 16-character Google [app password](https://myaccount.google.com/apppasswords), **not** the account password |
| `REPLY_TO_EMAIL` | where the answer lands (optional; defaults to `GMAIL_USER`) |

An app password needs 2-Step Verification on the Google account. A plain
account password will come back as `gmail_login`.

On Vercel: Project → Settings → Environment Variables, add all three to
Production, then redeploy — env vars are read at request time, but an existing
deployment won't pick up new ones until it is redeployed.

Without these, the page reports "Email isn't set up on the server" rather than
pretending the answer was sent.

## Notes

Duplicate suppression and the rate limit live in the function's memory, so they
reset on a cold start. That is enough to swallow the page's own retry and a
double click, which is all this needs — there is one guest.

## Tests

`api/reply.py` is stdlib-only and importable on its own, so it can be exercised
without deploying. The suite stands up the handler on a local port and checks
every row of the tables above:

```
py tests/test_reply.py
```

It needs no credentials. With none set it asserts the `not_configured` path;
with bogus ones it asserts that the failure comes back named rather than as a
bare `500`.
