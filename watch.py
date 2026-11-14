"""Independent single-movie watch with durable alert queue."""
import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from widget import IST, SITES, scan_site


def config():
    value = json.loads(Path(__file__).with_name("config.json").read_text())
    movie = os.environ.get("MOVIE_TITLE", "").strip() or value["movie"]
    dates = {venue: date.fromisoformat(os.environ.get(venue.upper()+"_DATE", "").strip() or value["dates"][venue]) for venue in SITES}
    if not movie.strip() or len(movie) > 120:
        raise ValueError("Movie title must contain 1–120 characters")
    return movie.strip(), dates


def database(path):
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS scopes (scope TEXT PRIMARY KEY, listed INTEGER);
    CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS queue (key TEXT PRIMARY KEY, scope TEXT, day TEXT, message TEXT, sent INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS health (scope TEXT PRIMARY KEY, failures INTEGER);
    """)
    return db


def scope_key(venue, movie, day):
    return f"{venue}|{movie.casefold()}|{day.isoformat()}"


def enqueue(db, scope, day, key, message):
    db.execute("INSERT OR IGNORE INTO queue(key,scope,day,message) VALUES(?,?,?,?)",
               (key, scope, day.isoformat(), message))


def observe(db, venue, movie, day, observation, now=None):
    now = now or datetime.now(IST)
    scope = scope_key(venue, movie, day)
    site = SITES[venue]
    existing = db.execute("SELECT listed FROM scopes WHERE scope=?", (scope,)).fetchone()
    first_listing = observation["listed"] and not (existing and existing[0])
    rows = [r for r in observation["rows"] if datetime.fromisoformat(r["at"]) > now]
    new = []
    with db:
        for row in rows:
            key = scope+"|"+row["title"]+"|"+row["at"]
            if not db.execute("SELECT 1 FROM seen WHERE key=?", (key,)).fetchone():
                new.append(row)
                db.execute("INSERT INTO seen VALUES(?)", (key,))
        # Remember that a date was listed even if it later vanishes temporarily.
        db.execute("INSERT INTO scopes VALUES(?,?) ON CONFLICT(scope) DO UPDATE SET listed=MAX(listed,excluded.listed)",
                   (scope, int(observation["listed"])))
        head = f"{movie} watch · {site['name']}\n{day.strftime('%A, %d %B %Y')} · IST"
        if first_listing:
            body = "Date listings are available.\n"
            body += f"{movie} shows listed:" if new else f"No {movie} shows listed yet. I will keep checking."
        elif new:
            body = f"New {movie} shows listed:"
        else:
            return
        lines = [datetime.fromisoformat(r["at"]).strftime("%I:%M %p")+" · "+r["title"] for r in new]
        # One queue item per show keeps even unusually large schedules below Telegram limits.
        if first_listing and not lines:
            enqueue(db, scope, day, scope+"|date", head+"\n"+body+"\n"+site["url"])
        for index, (row, line) in enumerate(zip(new, lines)):
            key = scope+"|"+row["title"]+"|"+row["at"]
            text = head+"\n"+(body if index == 0 else f"{movie} show listed:")+"\n"+line
            text += "\nListing detected; seat availability is not checked.\n"+site["url"]
            enqueue(db, scope, day, key, text)


def send(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not re.fullmatch(r"\d+:[\w-]+", token) or not chat:
        raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in Actions secrets")
    request = Request("https://api.telegram.org/bot"+token+"/sendMessage",
                      data=json.dumps({"chat_id": chat, "text": message,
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


def deliver(db, scopes, notify=send, today=None, active_keys=None):
    today = today or datetime.now(IST).date()
    for key, scope, day, message in db.execute("SELECT key,scope,day,message FROM queue WHERE sent=0 ORDER BY rowid").fetchall():
        if scope not in scopes or day < today.isoformat():
            continue
        if active_keys is not None and not key.endswith("|date") and "|health|" not in key and key not in active_keys:
            continue
        notify(message)
        with db:
            db.execute("UPDATE queue SET sent=1 WHERE key=?", (key,))


def health(db, venue, movie, day, failed):
    scope = scope_key(venue, movie, day)
    old = db.execute("SELECT failures FROM health WHERE scope=?", (scope,)).fetchone()
    count = (old[0] if old else 0)+1 if failed else 0
    with db:
        db.execute("INSERT OR REPLACE INTO health VALUES(?,?)", (scope, count))
        if count == 3:
            enqueue(db, scope, day, scope+"|health|"+datetime.now(IST).isoformat(),
                    f"{movie} watch · {SITES[venue]['name']}\nThree checks could not read the official booking widget. Coverage is unknown; previous history is retained.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["once", "inspect", "active", "test-alert"])
    args = parser.parse_args()
    movie, dates = config()
    today = datetime.now(IST).date()
    if args.command == "active":
        print("true" if any(today <= day for day in dates.values()) else "false")
        return 0
    if args.command == "test-alert":
        send(f"Cinema date watch · delivery test\nWatching {movie}: Allu {dates['allu']}, Prasads {dates['prasads']}. This confirms Telegram delivery only.")
        return 0
    if all(today > day for day in dates.values()):
        print("All target dates have passed; no site requests or alerts sent.")
        return 0
    inspect = args.command == "inspect"
    directory = Path(os.environ.get("STATE_DIR", "data"))
    directory.mkdir(parents=True, exist_ok=True)
    db = database(":memory:" if inspect else directory / "watch.sqlite3")
    failures = 0
    verified = set()
    active_keys = set()
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            options = {"headless": os.environ.get("BROWSER_HEADLESS", "true").lower() != "false"}
            if os.environ.get("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            browser = p.chromium.launch(**options)
            try:
                for venue, site in SITES.items():
                    day = dates[venue]
                    if today > day:
                        print(f"{site['name']}: target {day} has passed; skipping.", flush=True)
                        continue
                    try:
                        observation = scan_site(browser, site, movie, day)
                        print(f"{site['name']} · {day}: "+("date listed" if observation["listed"] else "date not published")+
                              f"; {len(observation['rows'])} {movie} shows; calendar: {', '.join(observation['dates'])}", flush=True)
                        for row in observation["rows"]:
                            print("  "+row["at"]+" · "+row["title"], flush=True)
                        verified.add(scope_key(venue, movie, day))
                        active_keys.update(scope_key(venue, movie, day)+"|"+r["title"]+"|"+r["at"] for r in observation["rows"] if datetime.fromisoformat(r["at"]) > datetime.now(IST))
                        if not inspect:
                            observe(db, venue, movie, day, observation)
                            health(db, venue, movie, day, False)
                    except Exception as error:
                        failures += 1
                        print(f"{site['name']}: UNKNOWN · {type(error).__name__}: {str(error).splitlines()[0]}", flush=True)
                        if not inspect:
                            health(db, venue, movie, day, True)
                if not inspect:
                    # Do not send stale movie events from a currently failed site.
                    # Coverage warnings may still be delivered for those failed scopes.
                    all_scopes = {scope_key(v, movie, d) for v, d in dates.items() if today <= d}
                    for key, scope, message in db.execute("SELECT key,scope,message FROM queue WHERE sent=0").fetchall():
                        if "|health|" in key and scope in all_scopes:
                            send(message)
                            with db:
                                db.execute("UPDATE queue SET sent=1 WHERE key=?", (key,))
                    deliver(db, verified, active_keys=active_keys)
            finally:
                browser.close()
    finally:
        db.close()
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"Stopped: {type(error).__name__}: {str(error).splitlines()[0]}", file=sys.stderr)
        sys.exit(1)
