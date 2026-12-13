"""Optional BookMyShow collector for a computer that can open Hyderabad listings.

The collector has no Telegram credentials. GitHub Actions owns deduplication and
delivery, including the first silent city baseline and the shared cooldown.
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
from listings import IST
from watch import config, write_report

ROOT = Path(__file__).resolve().parent
MAX_INPUT = 64000


def pack(rows, checked):
    """Group by movie, date URL and cinema to fit GitHub's dispatch input limit."""
    shows = {}
    for row in rows:
        page = shows.setdefault(row["movie"], {}).setdefault(row["url"], {})
        venue = page.setdefault(row["venue"], [row["cinema"], row["language"], []])
        venue[2].append([row["at"][11:16], row["format"], row["screen"], row["session"]])
    raw = json.dumps([int(checked.timestamp()), shows], separators=(",", ":")).encode()
    return base64.b64encode(zlib.compress(raw, level=9)).decode()


def unpack(payload, movies, now):
    """Accept fresh public schedule data only. Never execute or fetch supplied URLs."""
    decoder = zlib.decompressobj()
    raw = decoder.decompress(base64.b64decode(payload, validate=True), 4_000_000)
    if not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid or oversized BookMyShow snapshot")
    checked, shows = json.loads(raw)
    if not -60 <= now.timestamp() - checked <= 1800:
        raise ValueError("Stale BookMyShow snapshot")
    pages = json.loads((ROOT / "config.json").read_text())["movie_pages"]["BookMyShow"]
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
                for clock, fmt, screen, session in slots:
                    at = datetime.strptime(day + clock, "%Y%m%d%H:%M").replace(tzinfo=IST)
                    if not fmt or not session or not venue:
                        raise ValueError("Unverified screening details")
                    rows.append(dict(movie=movie, venue=venue, cinema=cinema, at=at.isoformat(),
                                     format=fmt, language=language, screen=screen, session=session, url=url))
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
        print(f"::notice::BookMyShow city collector · {batch['movie']} · "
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


def collect(inspect_only):
    from playwright.sync_api import sync_playwright

    pages = json.loads((ROOT / "config.json").read_text())["movie_pages"]["BookMyShow"]
    checked = datetime.now(IST)
    rows = []
    with sync_playwright() as p, p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH")) as browser:
        for movie in config():
            try:
                found, errors = bookmyshow.scan_movie(browser, movie, pages[movie])
                if errors or not found:
                    raise ValueError(errors or "No verified shows")
                print(f"{movie} · {len(found)} shows · {len({r['venue'] for r in found})} cinemas", flush=True)
                rows.extend(found)
            except Exception as exc:
                print(f"{movie} · incomplete · {str(exc).splitlines()[0]}", flush=True)
    if not rows:
        raise RuntimeError("No complete BookMyShow snapshots")
    submit(rows, checked, inspect_only)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", action="store_true", help="Repeat every 30 minutes until stopped")
    parser.add_argument("--inspect-only", action="store_true", help="Upload a report without notifications")
    args = parser.parse_args()
    while True:
        started = time.monotonic()
        try:
            collect(args.inspect_only)
        except Exception as exc:
            if not args.repeat:
                raise
            print(f"City scan failed. Retrying next interval. {exc}", flush=True)
        if not args.repeat:
            return
        time.sleep(max(0, 1800 - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
