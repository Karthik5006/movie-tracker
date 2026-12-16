"""Optional BookMyShow and District collector for a computer that can open Hyderabad listings.

The collector has no Telegram credentials. GitHub Actions owns deduplication and
delivery, including the first silent city baseline.
"""
import argparse
import base64
import json
import os
import subprocess
import time
import zlib
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import bookmyshow
import district
from booking import STATUSES, direct_link
from listings import IST, screening_key
from seats import check_new
from watch import config, write_report

ROOT = Path(__file__).resolve().parent
MAX_INPUT = 64000


def pack(rows, checked):
    if rows and district.valid_page(rows[0]["url"]):
        data = [{key: value for key, value in r.items() if key != "booking_url"} for r in rows]
        shows = {"District": data}
    else:
        shows = pack_bookmyshow(rows)
    raw = json.dumps([int(checked.timestamp()), shows], separators=(",", ":")).encode()
    return base64.b64encode(zlib.compress(raw, level=9)).decode()


def pack_bookmyshow(rows):
    """Group by movie, date URL and cinema to fit GitHub's dispatch input limit."""
    shows = {}
    for row in rows:
        page = shows.setdefault(row["movie"], {}).setdefault(row["url"], {})
        venue = page.setdefault(row["venue"], [row["cinema"], row["language"], []])
        venue[2].append([row["at"][11:16], row["format"], row["screen"], row["session"],
                         row.get("event"), row.get("availability"), row.get("available_seats")])
    return shows


def unpack_district(data, movies, pages, checked):
    groups = {}
    for row in data:
        movie, url = row["movie"], row["url"]
        origin = urlsplit(url)
        at = datetime.fromisoformat(row["at"])
        day = at.date().isoformat()
        if (movie not in movies or movie not in pages or not district.valid_page(url)
                or origin.path != urlsplit(pages[movie]).path
                or parse_qs(origin.query).get("fromdate") != [day]
                or at.utcoffset() != IST.utcoffset(at) or not row["cinema"] or not row["venue"]):
            raise ValueError("Unverified District screening")
        row["booking_url"] = district.booking_link(url, day, row["session"])
        count, total = row.get("available_seats"), row.get("total_seats")
        if count is not None or total is not None:
            if not (type(count) is int and type(total) is int and 0 <= count <= total <= 10000):
                raise ValueError("Invalid District seat count")
        if not direct_link(row):
            raise ValueError("Invalid District session")
        groups.setdefault(movie, []).append(row)
    if not groups:
        raise ValueError("Empty District schedule")
    return [dict(source="District", movie=movie, rows=rows, checked_at=checked.isoformat(),
                 complete=True, errors=[]) for movie, rows in groups.items()]


def unpack(payload, movies, now):
    """Accept fresh public schedule data only. Never execute or fetch supplied URLs."""
    decoder = zlib.decompressobj()
    raw = decoder.decompress(base64.b64decode(payload, validate=True), 4_000_000)
    if not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid or oversized city snapshot")
    checked, shows = json.loads(raw)
    if not -60 <= now.timestamp() - checked <= 1800:
        raise ValueError("Stale city snapshot")
    pages = json.loads((ROOT / "config.json").read_text())["movie_pages"]
    if set(shows) == {"District"}:
        return unpack_district(shows["District"], movies, pages["District"], datetime.fromtimestamp(checked, IST))
    pages = pages["BookMyShow"]
    batches = []
    for movie, links in shows.items():
        if movie not in movies or movie not in pages:
            raise ValueError("Unexpected movie in BookMyShow snapshot")
        rows = []
        for url, venues in links.items():
            parsed = urlsplit(url)
            if (not bookmyshow.valid_schedule(url) or
                    parsed.path.split("/buytickets/")[0] != urlsplit(pages[movie]).path.rsplit("/", 1)[0]):
                raise ValueError("Unexpected BookMyShow schedule")
            event, day = bookmyshow.SCHEDULE.fullmatch(parsed.path).groups()
            params = parse_qs(parsed.query, strict_parsing=True)
            if (set(params) != {"etCodes", "language", "refEventCode"}
                    or params["refEventCode"] != [event] or params["etCodes"] not in ([event], ["*"])):
                raise ValueError("Invalid schedule parameters")
            for venue, (cinema, language, slots) in venues.items():
                if not cinema or not language or params["language"] != [language.casefold()]:
                    raise ValueError("Missing cinema or language mismatch")
                for clock, fmt, screen, session, *extra in slots:
                    at = datetime.strptime(day + clock, "%Y%m%d%H:%M").replace(tzinfo=IST)
                    if not fmt or not session or not venue:
                        raise ValueError("Unverified screening details")
                    rows.append(dict(movie=movie, venue=venue, cinema=cinema, at=at.isoformat(),
                                     format=fmt, language=language, screen=screen, session=session, url=url))
                    if extra:
                        code, status, count = extra
                        if status is not None and status not in STATUSES:
                            raise ValueError("Unexpected availability")
                        if count is not None:
                            if type(count) is not int or not 0 <= count <= 10000:
                                raise ValueError("Unexpected seat count")
                            rows[-1]["available_seats"] = count
                        if code:
                            rows[-1].update(event=code, availability=status)
                            if not direct_link(rows[-1]):
                                raise ValueError("Invalid BookMyShow session")
        if not rows:
            raise ValueError("Empty city schedule")
        batches.append(dict(source="BookMyShow", scope="city", movie=movie, rows=rows,
                            checked_at=datetime.fromtimestamp(checked, IST).isoformat(),
                            complete=True, errors=[]))
    if not batches:
        raise ValueError("No verified BookMyShow movie")
    return batches


def receive():
    """Run on GitHub with no Telegram secrets in this step."""
    now = datetime.now(IST)
    batches = unpack(os.environ["CITY_SNAPSHOT"], config(), now)
    temp = Path(os.environ["RUNNER_TEMP"])
    (temp / "providers.json").write_text(json.dumps(batches))
    rows = [row for batch in batches for row in batch["rows"]]
    write_report(temp / "Hyderabad-showtimes.html", rows, now)
    for batch in batches:
        venues = {r["venue"] for r in batch["rows"]}
        print(f"::notice::{batch['source']} city collector · {batch['movie']} · "
              f"{len(batch['rows'])} listings at {len(venues)} cinemas")


def submit(rows, checked, inspect_only):
    payload = pack(rows, checked)
    if len(payload) > MAX_INPUT:
        # Never split a single movie's silent first snapshot across dispatches.
        movies = {r["movie"] for r in rows}
        if len(movies) < 2:
            raise ValueError("This movie exceeds the GitHub input limit")
        for movie in sorted(movies):
            submit([row for row in rows if row["movie"] == movie], checked, inspect_only)
        return
    unpack(payload, config(), datetime.now(IST))
    subprocess.run(["gh", "workflow", "run", "date-watch.yml", "--ref", "main", "--json"],
                   cwd=ROOT, check=True, timeout=60, text=True,
                   input=json.dumps(dict(city_snapshot=payload, inspect_only=str(inspect_only).lower())))


def collect(inspect_only, previous):
    from playwright.sync_api import sync_playwright

    pages = json.loads((ROOT / "config.json").read_text())["movie_pages"]
    with sync_playwright() as p, p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH")) as browser:
        for source, reader in (("BookMyShow", bookmyshow), ("District", district)):
            checked = datetime.now(IST)
            rows, updates = [], {}
            for movie in config():
                try:
                    found, errors = reader.scan_movie(browser, movie, pages[source][movie])
                    if errors or not found:
                        raise ValueError(errors or "No verified shows")
                    print(f"{source} · {movie} · {len(found)} shows · "
                          f"{len({r['venue'] for r in found})} cinemas", flush=True)
                    rows.extend(found)
                    updates[source, movie] = {screening_key(r) for r in found}
                except Exception as exc:
                    print(f"{source} · {movie} · incomplete · {str(exc).splitlines()[0]}", flush=True)
            if not rows:
                continue
            if source == "BookMyShow":
                # No historical seat-map crawl on startup. Actions independently
                # checks additions against persisted history before delivery.
                additions = [r for r in rows if (source, r["movie"]) in previous
                             and screening_key(r) not in previous[source, r["movie"]]
                             and datetime.fromisoformat(r["at"]) > checked]
                check_new(browser, additions)
            submit(rows, checked, inspect_only)
            previous.update(updates)
    if not previous:
        raise RuntimeError("No complete city snapshots")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", action="store_true", help="Repeat every five minutes until stopped")
    parser.add_argument("--inspect-only", action="store_true", help="Upload a report without notifications")
    args = parser.parse_args()
    previous = {}
    while True:
        started = time.monotonic()
        try:
            collect(args.inspect_only, previous)
        except Exception as exc:
            if not args.repeat:
                raise
            print(f"City scan failed. Retrying next interval. {exc}", flush=True)
        if not args.repeat:
            return
        time.sleep(max(0, 300 - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
