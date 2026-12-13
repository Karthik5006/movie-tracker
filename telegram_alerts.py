"""One Telegram digest of newly listed shows from verified providers."""
import hashlib
import json
import os
import re
import sys
from html import escape
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bookmyshow import valid_schedule
from district import valid_page
from listings import CINEMAS, IST, format_order, label_key, portal_for, screening_key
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


def link_widget_history(db, key, row, seen):
    """Match the two overlapping venues across BMS feeds without guessing formats.

    Widgets omit session IDs and sometimes shorten a format. Match each already
    seen performance once by time and language, keeping simultaneous shows distinct.
    """
    if row["venue"] not in SITES or portal_for(row["url"]) != "BookMyShow":
        return seen
    city = int(bool(row.get("session")))
    slot = json.dumps((row["movie"], row["venue"], row["at"], label_key(row.get("language"))))
    if not seen:
        counts = dict(db.execute("SELECT city, COUNT(*) FROM bms_overlap WHERE slot=? GROUP BY city",
                                 (slot,)))
        if counts.get(city, 0) >= counts.get(1-city, 0):
            return False
        db.execute("INSERT OR IGNORE INTO provider_seen VALUES(?,?)", (key, row["at"][:10]))
    db.execute("INSERT OR IGNORE INTO bms_overlap VALUES(?,?,?)", (key, slot, city))
    return True


def render(groups):
    """Fit whole listings in a single message. Leave the rest eligible next run."""
    lines = ["🎬 New Hyderabad shows · IST"]
    included = []
    last = None
    for key, (row, sources) in sorted(groups.items(), key=lambda pair: format_order(pair[1][0])):
        heading = (row.get("format") or "Format unlisted", row.get("language") or "Language unlisted")
        at = datetime.fromisoformat(row["at"]).astimezone(IST)
        cinema = CINEMAS.get(row["venue"]) or row["cinema"]
        entry = []
        if heading != last:
            entry.append("\n<b>" + escape(" · ".join(heading)) + "</b>")
        links = " · ".join(f'<a href="{escape(url)}">{source}</a>' for source, url in sorted(sources.items()))
        screen = row.get("screen")
        detail = f" · {escape(screen)}" if screen and screen.casefold() != heading[0].casefold() else ""
        entry.append(f"{escape(row['movie'])} · {escape(cinema)}{detail}\n{at:%d %b, %I:%M %p} · {links}")
        if len("\n".join(lines + entry).encode("utf-16-le")) > 7900:
            break
        lines.extend(entry)
        included.append(key)
        last = heading
    if not included:
        raise ValueError("No listing fits in a Telegram message")
    if len(included) < len(groups):
        lines.append(f"\n{len(groups)-len(included)} more listings to recheck next scan.")
    return "\n".join(lines), included


def deliver_snapshot(db, batches, notify=send, now=None):
    simulated_time = now
    now = now or datetime.now(IST)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS provider_seen (id BLOB PRIMARY KEY, day TEXT) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS provider_baseline (source TEXT, movie TEXT, PRIMARY KEY(source,movie));
        CREATE TABLE IF NOT EXISTS bms_overlap (id BLOB PRIMARY KEY, slot TEXT, city INTEGER) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS provider_delivery (id INTEGER PRIMARY KEY, sent_at TEXT);
    """)
    candidates = {}
    with db:
        db.execute("DELETE FROM provider_seen WHERE day < ?", (now.date().isoformat(),))
        db.execute("DELETE FROM bms_overlap WHERE id NOT IN (SELECT id FROM provider_seen)")
        seen = {key for (key,) in db.execute("SELECT id FROM provider_seen")}
        for batch in batches:
            source, movie = batch["source"], batch["movie"]
            if source not in {"BookMyShow", "District"}:
                raise ValueError("Unknown provider")
            # Existing widget history covers two cinemas only. Baseline the expanded
            # schedule separately so the first city scan never announces old shows.
            scope = "BookMyShow/city" if source == "BookMyShow" and batch.get("scope") == "city" else source
            initialized = db.execute("SELECT 1 FROM provider_baseline WHERE source=? AND movie=?",
                                     (scope, movie)).fetchone()
            if not initialized and not batch["complete"]:
                continue
            for row in batch["rows"]:
                check_source(source, row)
                if row["movie"] != movie:
                    raise ValueError("Movie mismatch")
                at = datetime.fromisoformat(row["at"]).astimezone(IST)
                if at <= now:
                    continue
                key = identity(row)
                if not initialized:
                    db.execute("INSERT OR IGNORE INTO provider_seen VALUES(?,?)", (key, at.date().isoformat()))
                    seen.add(key)
                if key in seen:
                    link_widget_history(db, key, row, seen=True)
                else:
                    _, providers = candidates.setdefault(key, (row, {}))
                    providers[source] = row["url"]
            if not initialized:
                db.execute("INSERT INTO provider_baseline VALUES(?,?)", (scope, movie))
                print(f"Saved first complete {scope} schedule for {movie} without sending old shows.")
        for key, (row, _) in list(candidates.items()):
            if key in seen or link_widget_history(db, key, row, seen=False):
                del candidates[key]
    if not candidates:
        return 0
    last = db.execute("SELECT sent_at FROM provider_delivery WHERE id=1").fetchone()
    if last and now - datetime.fromisoformat(last[0]) < timedelta(minutes=30):
        print("Telegram cooldown active. Recheck pending listings next scan.")
        return 0
    message, keys = render(candidates)
    notify(message)
    sent_at = simulated_time or datetime.now(IST)
    with db:
        db.executemany("INSERT INTO provider_seen VALUES(?,?)",
                       [(key, candidates[key][0]["at"][:10]) for key in keys])
        for key in keys:
            link_widget_history(db, key, candidates[key][0], seen=True)
        db.execute("INSERT OR REPLACE INTO provider_delivery VALUES(1,?)", (sent_at.isoformat(),))
    return len(keys)


if __name__ == "__main__":
    if not all(os.environ.get(name, "").strip() for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")):
        sys.exit("Missing Telegram configuration. Delivery skipped.")
    db = database(Path(os.environ.get("STATE_DIR", "data")) / "watch.sqlite3")
    try:
        count = deliver_snapshot(db, json.loads(Path(sys.argv[1]).read_text()))
        print(f"Telegram accepted one alert for {count} new shows." if count else "No Telegram alert sent.")
    finally:
        db.close()
