"""Check public movie listings. Only the separate publisher can post an alert."""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from booking import direct_link, seat_label
from bookmyshow import scan_movie as scan_city
from district import scan_movie
from listings import CINEMAS, INDEXES, format_order, portal_for, scan_source, screening_key
from widget import IST, SITES, TITLE_ALIASES, normalized_title, scan_direct_widgets


def config():
    value = json.loads(Path(__file__).with_name("config.json").read_text())
    override = os.environ.get("MOVIE_TITLE", "").strip()
    movies = [override] if override else value.get("movies")
    if not isinstance(movies, list) or len(movies) > 20 or any(
            not isinstance(movie, str) or not movie.strip() or len(movie) > 120 for movie in movies):
        raise ValueError("movies must be a list of up to 20 nonempty titles, each at most 120 characters")
    return list({movie.strip().casefold(): movie.strip() for movie in movies}.values())


# Compatibility helpers for reading and testing the previous SQLite watch history.
# New Telegram alerts have separate tables. Never replay the legacy queue.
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
    # Keep the original watch IDs when narrowing a franchise watch. The complete
    # listing title is also part of each event key, so sent shows stay deduplicated.
    key = movie.casefold()
    for canonical, aliases in TITLE_ALIASES.items():
        if normalized_title(movie) in aliases:
            key = canonical.split()[0]
            break
    return f"{venue}|{key}|{day.isoformat()}"


def enqueue(db, scope, day, key, message):
    db.execute("INSERT OR IGNORE INTO queue(key,scope,day,message) VALUES(?,?,?,?)",
               (key, scope, day.isoformat(), message))


def observe(db, venue, movie, day, observation, now=None, notify_date=True):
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
        if not new and not notify_date:
            return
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


def deliver(db, scopes, notify, today=None, active_keys=None):
    today = today or datetime.now(IST).date()
    delivered = 0
    for key, scope, day, message in db.execute("SELECT key,scope,day,message FROM queue WHERE sent=0 ORDER BY rowid").fetchall():
        if scope not in scopes or day < today.isoformat():
            continue
        if active_keys is not None and not key.endswith("|date") and "|health|" not in key and key not in active_keys:
            continue
        notify(message)
        with db:
            db.execute("UPDATE queue SET sent=1 WHERE key=?", (key,))
        delivered += 1
    return delivered


def health(db, venue, movie, day, failed):
    scope = scope_key(venue, movie, day)
    old = db.execute("SELECT failures FROM health WHERE scope=?", (scope,)).fetchone()
    count = (old[0] if old else 0)+1 if failed else 0
    with db:
        db.execute("INSERT OR REPLACE INTO health VALUES(?,?)", (scope, count))
        if count == 3:
            enqueue(db, scope, day, scope+"|health|"+datetime.now(IST).isoformat(),
                    f"{movie} watch · {SITES[venue]['name']}\nThree checks could not read the official booking widget. Coverage is unknown; previous history is retained.")


def coverage_result(complete, incomplete):
    if not incomplete:
        return 0
    if not complete:
        print("::error::No provider completed a listing check.", flush=True)
        return 1
    print(f"::warning::Partial coverage. Verified: {', '.join(complete)}. "
          f"Incomplete: {', '.join(incomplete)}. Retrying next scan.", flush=True)
    return 0


def scan(browser, movies, pages, require_matches=False, widgets_only=False):
    shows, complete, incomplete = [], [], []
    for source in (["BookMyShow widgets"] if widgets_only else INDEXES):
        found = []
        try:
            if widgets_only:
                found, errors = scan_direct_widgets(browser, movies)
            else:
                found, errors = scan_source(browser, source, movies, pages.get(source, {}))
            shows.extend(found)
        except Exception as exc:
            errors = [f"{type(exc).__name__} {str(exc).splitlines()[0]}"]
        if require_matches:
            counts = {movie: len({screening_key(r) for r in found if r["movie"] == movie})
                      for movie in movies}
            if not errors and not all(counts.values()):
                errors.append("Live test could not confirm both movies at the target cinemas")
            if widgets_only:
                for venue in SITES:
                    slots = {(r["movie"], screening_key(r)) for r in found if r["venue"] == venue}
                    summary = ", ".join(f"{movie} {sum(m == movie for m, _ in slots)}" for movie in movies)
                    print(f"::notice::{source} · {venue} · {summary}", flush=True)
            level = "error" if errors else "notice"
            summary = ", ".join(f"{movie} {count}" for movie, count in counts.items())
            detail = f" · {errors[0]}" if errors else ""
            print(f"::{level}::{source} · unique slots · {summary}{detail}", flush=True)
        for error in errors:
            print(f"{source} · UNKNOWN · {error}", flush=True)
        (incomplete if errors else complete).append(source)
    status = coverage_result(complete, incomplete)
    return shows, 1 if require_matches and incomplete else status


def provider_batches(browser, movies, pages):
    """Watch the city first. Retain the two BMS widgets if a movie cannot be read."""
    batches, fallback = [], []
    for movie in movies:
        if "BookMyShow" in pages:
            try:
                rows, errors = scan_city(browser, movie, pages["BookMyShow"][movie])
            except Exception as error:
                rows, errors = [], [f"{type(error).__name__} {str(error).splitlines()[0][:180]}"]
            if errors:
                # Avoid duplicate listings from two feeds in the same partial scan.
                rows = [row for row in rows if row["venue"] not in SITES]
            batches.append(dict(source="BookMyShow", scope="city", movie=movie,
                                complete=not errors, errors=errors, rows=rows))
            if not errors:
                continue
        fallback.append(movie)
    if fallback:
        try:
            rows, errors = scan_direct_widgets(browser, fallback)
        except Exception as error:
            rows, errors = [], [str(error)]
        for movie in fallback:
            batches.append(dict(source="BookMyShow", scope="widgets", movie=movie, complete=not errors,
                                errors=errors, rows=[r for r in rows if r["movie"] == movie]))
    for movie in movies:
        try:
            url = pages["District"][movie]
            rows, errors = scan_movie(browser, movie, url)
        except Exception as error:
            rows, errors = [], [f"{type(error).__name__} {str(error).splitlines()[0][:180]}"]
        batches.append(dict(source="District", movie=movie, complete=not errors,
                            errors=errors, rows=rows))
    return batches


def write_report(path, shows, checked, partial=False):
    unique = {}
    for row in shows:
        at = datetime.fromisoformat(row["at"]).astimezone(IST)
        if at > checked and portal_for(row["url"]):
            unique.setdefault(screening_key(row), {
                **row, "url": direct_link(row), "seats": seat_label(row), "cinema": CINEMAS.get(row["venue"]) or row["cinema"],
                "source": portal_for(row["url"]), "day": at.date().isoformat(),
                "time": at.strftime("%I:%M %p").lstrip("0"), "at": at.isoformat(),
            })
    data = {"checked": checked.astimezone(IST).strftime("%d %b %Y · %I:%M %p IST"),
            "partial": partial, "shows": list(unique.values())}
    template = Path(__file__).with_name("showtimes.html").read_text()
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    path.write_text(template.replace("/*SHOWS*/", payload), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["inspect", "active"])
    parser.add_argument("--output", type=Path, help="Write listing JSON for the GitHub publisher")
    parser.add_argument("--snapshot", type=Path, help="Save verified provider batches for Telegram")
    parser.add_argument("--report", type=Path, help="Write a filterable HTML schedule snapshot")
    parser.add_argument("--require-matches", action="store_true",
                        help="Live test only. Require verified slots for each movie on each provider")
    parser.add_argument("--bookmyshow-widgets", action="store_true",
                        help="Only read public booking widgets hosted by BookMyShow")
    args = parser.parse_args()
    movies = config()
    if args.command == "active":
        print("true" if movies else "false")
        return 0
    if not movies:
        print("Movie watchlist paused.")
        return 0
    pages = json.loads(Path(__file__).with_name("config.json").read_text()).get("movie_pages", {})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        with p.chromium.launch(headless=True, executable_path=os.environ.get("CHROMIUM_PATH")) as browser:
            if args.bookmyshow_widgets:
                shows, status = scan(browser, movies, pages, args.require_matches, True)
                partial = bool(status)
            else:
                checked_at = datetime.now(IST).isoformat()
                batches = provider_batches(browser, movies, pages)
                for batch in batches:
                    batch["checked_at"] = checked_at
                if args.snapshot:
                    args.snapshot.write_text(json.dumps(batches))
                shows = [r for batch in batches for r in batch["rows"]]
                for batch in batches:
                    scope = " " + batch["scope"] if "scope" in batch else ""
                    venues = len({r["venue"] for r in batch["rows"]})
                    label = f"{batch['source']}{scope} · {batch['movie']}"
                    level = "notice" if batch["complete"] else "warning"
                    reason = "" if batch["complete"] else " · UNKNOWN · " + batch["errors"][0]
                    print(f"::{level}::{label} · {len(batch['rows'])} listings at {venues} cinemas{reason}", flush=True)
                partial = not all(batch["complete"] for batch in batches)
                status = int(not any(batch["complete"] for batch in batches))
                if args.require_matches and any(not b["rows"] or not b["complete"] for b in batches):
                    status = 1
    for row in sorted(shows, key=format_order):
        print(f"{row.get('format') or 'Format not listed'} · {row.get('language') or 'Language not listed'}"
              f" · {row['movie']} · {row['venue']} · {row['at']} · {portal_for(row['url'])}")
    if args.report:
        write_report(args.report, shows, datetime.now(IST), partial=partial)
    if args.output:
        args.output.write_text(json.dumps(shows))
    return status


if __name__ == "__main__":
    sys.exit(main())
