#!/usr/bin/env python3
"""Khatib Designs — "calls booked" counter, read from the live Calendly API.

The /book/ page embeds Calendly (calendly.com/khatibdesigns/30min) and the site
already fires the GA4 events `book_call` (CTA click), `book_call_time_selected`
and `book_call_scheduled` (assets/analytics.js). GA4 tells us what the browser
saw; it cannot tell us what is actually in the calendar — a booking made from
the Calendly link in an email, or one that was later cancelled, never touches
our pages. This reads the calendar itself so Growth has one number to report:

    khd_calls_booked{window="7d",status="booked"}

Output is Prometheus text (node_exporter textfile collector), written to
$METRICS_TEXTFILE_DIR/khd_calls_booked.prom and also printed to stdout.

No secrets in this file. It needs one environment variable:

    CALENDLY_TOKEN   a Calendly personal access token (read-only is enough),
                     from calendly.com → Integrations → API & webhooks.

Without the token the script exits 0, writes nothing and says so, so a
scheduled run can never fail the report it is attached to.

Counting rule: a call counts as *booked* in the window when it was CREATED in
that window (that is the marketing event — someone chose a time), whatever date
the call itself sits on. Cancellations are counted the same way, by creation,
so "booked" minus "canceled" is not a net figure and is not reported as one.

Run:  python3 scripts/calls_booked.py            # print + write the .prom file
      python3 scripts/calls_booked.py --json     # machine-readable counts
"""
import os, sys, json, datetime, urllib.request, urllib.error, urllib.parse

API = "https://api.calendly.com"
# How far either side of today to ask Calendly for events. A call booked today
# can sit months out, so the forward window is wide; the backward window only
# has to cover the longest counting window (28d) plus slack.
LOOKBACK_DAYS = 45
LOOKAHEAD_DAYS = 180
PAGE_LIMIT = 20          # safety stop: 20 pages x 100 events


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _parse(ts):
    """Calendly timestamps: 2026-12-13T09:30:00.000000Z"""
    if not ts:
        return None
    t = ts.replace("Z", "+00:00")
    try:
        d = datetime.datetime.fromisoformat(t)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def _get(url, token):
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "User-Agent": "khatibdesigns-calls-booked/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def organization(token, get=_get):
    """The org URI every scheduled_events query needs."""
    me = get(API + "/users/me", token)["resource"]
    return me.get("current_organization") or me["uri"]


def fetch_events(token, get=_get, now=None):
    """Every scheduled event (active and cancelled) in the API window."""
    now = now or _now()
    org = organization(token, get)
    qs = (
        "?organization=" + urllib.parse.quote(org, safe="") +
        "&count=100&sort=start_time:desc" +
        "&min_start_time=" + (now - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ") +
        "&max_start_time=" + (now + datetime.timedelta(days=LOOKAHEAD_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    url = API + "/scheduled_events" + qs
    events, pages = [], 0
    while url and pages < PAGE_LIMIT:
        page = get(url, token)
        events.extend(page.get("collection") or [])
        url = (page.get("pagination") or {}).get("next_page")
        pages += 1
    return events


def count(events, now=None):
    """Counts Growth can report. Booked = created in the window."""
    now = now or _now()
    out = {"booked_7d": 0, "booked_28d": 0, "canceled_7d": 0, "canceled_28d": 0,
           "upcoming": 0, "events_seen": len(events)}
    for e in events:
        created = _parse(e.get("created_at"))
        start = _parse(e.get("start_time"))
        canceled = (e.get("status") or "").lower() == "canceled"
        if created:
            age = (now - created).total_seconds() / 86400.0
            if age < 7:
                out["canceled_7d" if canceled else "booked_7d"] += 1
            if age < 28:
                out["canceled_28d" if canceled else "booked_28d"] += 1
        if start and start > now and not canceled:
            out["upcoming"] += 1
    return out


def render(counts, now=None, ok=True):
    now = now or _now()
    L = [
        "# HELP khd_calls_booked Calendly calls booked, by the date the booking was made.",
        "# TYPE khd_calls_booked gauge",
        'khd_calls_booked{window="7d",status="booked"} %d' % counts["booked_7d"],
        'khd_calls_booked{window="28d",status="booked"} %d' % counts["booked_28d"],
        'khd_calls_booked{window="7d",status="canceled"} %d' % counts["canceled_7d"],
        'khd_calls_booked{window="28d",status="canceled"} %d' % counts["canceled_28d"],
        "# HELP khd_calls_booked_upcoming Active Calendly events still in the future.",
        "# TYPE khd_calls_booked_upcoming gauge",
        "khd_calls_booked_upcoming %d" % counts["upcoming"],
        "# HELP khd_calls_booked_scrape_success 1 when the Calendly API answered.",
        "# TYPE khd_calls_booked_scrape_success gauge",
        "khd_calls_booked_scrape_success %d" % (1 if ok else 0),
        "# HELP khd_calls_booked_scrape_timestamp_seconds When this file was written.",
        "# TYPE khd_calls_booked_scrape_timestamp_seconds gauge",
        "khd_calls_booked_scrape_timestamp_seconds %d" % int(now.timestamp()),
    ]
    return "\n".join(L) + "\n"


def write_textfile(text):
    """Atomic write into the node_exporter textfile directory, if there is one."""
    d = os.environ.get("METRICS_TEXTFILE_DIR") or os.path.expanduser("~/.khatib/metrics")
    try:
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "khd_calls_booked.prom")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return path
    except OSError as e:
        return "not written (%s)" % e


def booked_counts(token=None):
    """Used by scripts/daily_report.py. Returns (counts, error_or_None)."""
    token = token or os.environ.get("CALENDLY_TOKEN")
    if not token:
        return None, "CALENDLY_TOKEN not set"
    try:
        return count(fetch_events(token)), None
    except urllib.error.HTTPError as e:
        return None, "HTTP %s from Calendly" % e.code
    except Exception as e:                      # network, JSON, missing field
        return None, "%s: %s" % (type(e).__name__, str(e)[:120])


def main(argv):
    counts, err = booked_counts()
    if err:
        print("[calls_booked] no counts: " + err)
        return 0
    if "--json" in argv:
        print(json.dumps(counts, indent=2))
        return 0
    text = render(counts)
    sys.stdout.write(text)
    print("# written: " + write_textfile(text))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
