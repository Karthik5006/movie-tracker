"""One Telegram digest of newly listed shows from verified providers."""
import argparse
import hashlib
import json
import os
import re
from html import escape
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bookmyshow import valid_schedule
from district import valid_page
from listings import CINEMAS, IST, format_order, normalized_title, portal_for, screening_key
from watch import database
from widget import SITES, widget_url


def send(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not re.fullmatch(r"\d+:[\w-]+", token) or not chat:
        raise ValueError("Missing Telegram configuration")
    request = Request("https://api.telegram.org/bot"+token+"/sendMessage",
                      data=json.dumps({"chat_id": chat, "text": message, "parse_mode": "HTML",
                                       "link_preview_options": {"is_disabled": True}}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=25) as response:
            answer = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Telegram returned HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Telegram connection failed") from None
    if not answer.get("ok"):
        raise RuntimeError("Telegram did not accept the alert")


def check_source(source, row):
    """Never forward a cinema website or an old queued notification."""
    if portal_for(row["url"]) == source:
        if source == "BookMyShow" and row["venue"] in SITES and row["url"] == widget_url(SITES[row["venue"]]):
            return
        if source == "BookMyShow" and valid_schedule(row["url"]) and row.get("cinema") and row.get("session"):
            return
        if source == "District" and valid_page(row["url"]):
            return
    raise ValueError("Unexpected listing source")


def identity(row):
    return hashlib.sha256(json.dumps(screening_key(row)).encode()).digest()[:16]


def time_slot(row):
    """Match the same start across feeds even if labels or session IDs change."""
    name = CINEMAS.get(row["venue"]) or row["cinema"]
    cinema = normalized_title(name).removesuffix(" hyderabad")
    at = datetime.fromisoformat(row["at"]).astimezone(IST)
    slot = (row["movie"].casefold(), cinema, at.isoformat())
    return hashlib.sha256(json.dumps(slot).encode()).digest()[:16]


def render(groups):
    """Share one heading and booking link across times on the same date."""
    blocks = {}
    for key, (row, sources) in sorted(groups.items(), key=lambda pair: format_order(pair[1][0])):
        heading = (row.get("format") or "Format unlisted", row.get("language") or "Language unlisted")
        at = datetime.fromisoformat(row["at"]).astimezone(IST)
        cinema = CINEMAS.get(row["venue"]) or row["cinema"]
        screen = row.get("screen")
        detail = f" · {escape(screen)}" if screen and screen.casefold() != heading[0].casefold() else ""
        links = " · ".join(f'<a href="{escape(url)}">{source}</a>' for source, url in sorted(sources.items()))
        title = f"{escape(row['movie'])} · {escape(cinema)}{detail}\n{at:%d %b}"
        blocks.setdefault((heading, title, links), []).append((key, at.strftime("%I:%M %p")))

    lines = ["🎬 New Hyderabad shows · IST"]
    included, last = [], None
    for (heading, title, links), entries in blocks.items():
        prefix = [] if heading == last else ["\n<b>" + escape(" · ".join(heading)) + "</b>"]
        times = ", ".join(clock for _, clock in entries)
        entry = prefix + [f"{title} · {times} · {links}"]
        if len("\n".join(lines + entry).encode("utf-16-le")) > 7900:
            continue
        lines.extend(entry)
        included.extend(key for key, _ in entries)
        last = heading
    if len(included) < len(groups):
        lines.append(f"\n{len(groups)-len(included)} additional shows omitted for space.")
    return "\n".join(lines), included


def observe_batch(db, batch, now, seen, counts):
    """Record every observation, including listings we cannot send this run."""
    source, movie = batch["source"], batch["movie"]
    if source not in {"BookMyShow", "District"}:
        raise ValueError("Unknown provider")
    scope = "BookMyShow/city" if source == "BookMyShow" and batch.get("scope") == "city" else source
    checked = datetime.fromisoformat(batch["checked_at"]) if "checked_at" in batch else now
    previous = db.execute("SELECT checked FROM alert_checks WHERE source=? AND movie=?",
                          (scope, movie)).fetchone()
    if previous and checked.timestamp() < previous[0]:
        return {}
    if not timedelta(minutes=-1) <= now - checked <= timedelta(minutes=30):
        return {}

    # A first scan, a partial read or a long gap cannot date an addition reliably.
    fresh = batch["complete"] and previous and checked.timestamp() - previous[0] <= 45 * 60
    if batch["complete"]:
        db.execute("INSERT OR REPLACE INTO alert_checks VALUES(?,?,?)",
                   (scope, movie, checked.timestamp()))
        if not fresh:
            print(f"Saved current {scope} schedule for {movie} silently.")

    slots = {}
    for row in batch["rows"]:
        check_source(source, row)
        if row["movie"] != movie:
            raise ValueError("Movie mismatch")
        if datetime.fromisoformat(row["at"]) > now:
            slots.setdefault(time_slot(row), {})[identity(row)] = row

    candidates = {}
    for slot, listings in slots.items():
        day = next(iter(listings.values()))["at"][:10]
        # A replacement ID or another provider reporting the same time is not
        # an addition. A second simultaneous performance increases the count.
        growth = len(listings) - counts.get(slot, 0)
        if growth > 0:
            counts[slot] = len(listings)
            db.execute("INSERT OR REPLACE INTO alert_slots VALUES(?,?,?)", (slot, day, len(listings)))
        for key, row in listings.items():
            if key in seen:
                continue
            seen.add(key)
            db.execute("INSERT INTO provider_seen VALUES(?,?)", (key, day))
            if fresh and growth > 0:
                candidates[key] = (row, {source: row["url"]})
                growth -= 1
    return candidates


def deliver_snapshot(db, batches, notify=send, now=None):
    now = now or datetime.now(IST)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS provider_seen (id BLOB PRIMARY KEY, day TEXT) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS alert_slots (id BLOB PRIMARY KEY, day TEXT, peak INTEGER) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS alert_checks (source TEXT, movie TEXT, checked REAL, PRIMARY KEY(source,movie));
        CREATE TABLE IF NOT EXISTS provider_delivery (id INTEGER PRIMARY KEY, sent_at TEXT);
    """)
    with db:
        today = now.date().isoformat()
        db.execute("DELETE FROM provider_seen WHERE day < ?", (today,))
        db.execute("DELETE FROM alert_slots WHERE day < ?", (today,))
        seen = {key for (key,) in db.execute("SELECT id FROM provider_seen")}
        counts = dict(db.execute("SELECT id, peak FROM alert_slots"))
        candidates = {}
        for batch in batches:
            candidates.update(observe_batch(db, batch, now, seen, counts))
        if not candidates:
            return 0
        last = db.execute("SELECT sent_at FROM provider_delivery WHERE id=1").fetchone()
        if last and now - datetime.fromisoformat(last[0]) < timedelta(minutes=30):
            print(f"Cooldown active. Recorded {len(candidates)} additions without queuing them.")
            return 0
        message, keys = render(candidates)
        db.execute("INSERT OR REPLACE INTO provider_delivery VALUES(1,?)", (now.isoformat(),))
    notify(message)
    return len(keys)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--prepare", type=Path, help="Stage one digest until history is saved")
    args = parser.parse_args()
    db = database(Path(os.environ.get("STATE_DIR", "data")) / "watch.sqlite3")
    try:
        if args.prepare:
            args.prepare.unlink(missing_ok=True)
        count = deliver_snapshot(db, json.loads(args.snapshot.read_text()),
                                 args.prepare.write_text if args.prepare else send)
        print(f"Included {count} new shows in this run's digest." if count else "No new show alert.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
