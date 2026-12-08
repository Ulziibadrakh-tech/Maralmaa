# Maralmaa

A one-page invitation. `index.html` is the whole thing — no build step, no
dependencies, no server. It can be served by any static host.

## The Send button

The last page POSTs the answer straight to [Web3Forms](https://web3forms.com),
which emails it on. There is no backend of our own, so there is nothing to
deploy and nothing to keep running.

The access key in `index.html` is **not a secret**. It is an alias for the inbox
the answer goes to, and Web3Forms is built for it to ship in the page. The worst
anyone can do with it is send mail to that same inbox; the key can be rotated by
asking for a new one.

### What the page shows when it fails

| Outcome | What she sees |
| --- | --- |
| couldn't reach Web3Forms | "Check your connection and try again." |
| `429` | "Too many attempts; please wait a few minutes." |
| `400`/`401`/`403`, or a `200` whose body isn't `success` | "The form key isn't set up yet." |
| `422` | "The form didn't accept the answer." |
| anything else | "Please try again in a minute." |

The key being missing or revoked names itself rather than hiding inside a
generic failure, so it gets fixed before she ever meets it.

## Setup

One step, once:

1. Go to [web3forms.com](https://web3forms.com) and enter the address the answer
   should arrive at. No account and no password — the access key is emailed to
   that address, which is also how it proves you own it.
2. Put the key in `index.html`, replacing `PASTE_WEB3FORMS_ACCESS_KEY_HERE`.

The free plan covers 250 answers a month, which is about 249 more than this
page needs.

Until the key is in, the page says "The form key isn't set up yet" rather than
pretending the answer was sent.

## Notes

Nothing dedupes at the other end. The page retries once when it can't reach
Web3Forms at all, so a reply that was lost on the way back arrives as two
emails — the `Answer id` field is what tells those two apart.

An earlier version of this did it with a Gmail-backed Python function at
`/api/reply`. It worked, but it needed a Google app password and a host that
runs Python. It lives in commit `3b5c930` if that is ever wanted again.
