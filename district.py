"""Read the public Hyderabad date tabs and cinema cards on District movie pages."""
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from listings import IST, normalized_title, venue_id

TABS = 'a[class*="__cinemaDates"][href*="fromdate="]'
CARDS = 'li[class*="__movieSessions"]'
READ = """els => els.filter(el=>el.getClientRects().length).map(el=>({
    cinema: el.querySelector('[class*="__titleFlex"] a')?.innerText.trim(),
    times: [...el.querySelectorAll('li[class*="__timeblock"]')].map(t=>({
        clock: t.innerText.trim().split('\\n')[0],
        format: t.querySelector('[class*="__premiumLabel"]')?.innerText.trim(),
        detail: t.querySelector('[class*="__sessionInfo"]')?.innerText.trim()
    }))
}))"""


def valid_page(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc == "www.district.in"
            and re.fullmatch(r"/movies/[a-z0-9-]+-movie-tickets-in-hyderabad-MV[0-9]+", parsed.path))


def parse_cards(cards, movie, day, url, language):
    if not cards:
        raise ValueError("No identifiable cinema cards")
    rows = []
    for card in cards:
        cinema = " ".join((card.get("cinema") or "").split())
        if not cinema or not card["times"]:
            raise ValueError("Missing cinema name or showtimes")
        venue = venue_id(cinema) or "district/" + normalized_title(cinema)
        for slot in card["times"]:
            clock = datetime.strptime(slot["clock"], "%I:%M %p").time()
            at = datetime.combine(day, clock, tzinfo=IST)
            parts = [slot.get("format"), slot.get("detail")]
            fmt = " · ".join(dict.fromkeys(part for part in parts if part)) or None
            rows.append(dict(movie=movie, venue=venue, cinema=cinema, at=at.isoformat(),
                             format=fmt, language=language, url=url))
    return rows


def read_date(page, url, movie, expected=None):
    if not valid_page(url):
        raise ValueError("Expected a public District Hyderabad movie page")
    response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
    if not response or not response.ok:
        raise RuntimeError(f"HTTP {response.status if response else 'unknown'}")
    if (urlsplit(page.url).path != urlsplit(url).path or not valid_page(page.url)
            or normalized_title(movie) not in normalized_title(page.title())):
        raise ValueError("District movie identity changed")
    page.locator(CARDS).first.wait_for(state="visible", timeout=15000)
    # Give any client-side updates time to replace the initially rendered cards.
    page.wait_for_timeout(1000)
    tabs = page.locator(TABS).evaluate_all("""els=>els.map(el=>({
        active: el.className.includes('__cinemaDatesActive'), href:el.href
    }))""")
    options = {}
    active = []
    for tab in tabs:
        href = tab["href"]
        if not valid_page(href) or urlsplit(href).path != urlsplit(url).path:
            raise ValueError("Unexpected District date link")
        day = date.fromisoformat(parse_qs(urlsplit(href).query)["fromdate"][0])
        options[day] = href
        if tab["active"]:
            active.append(day)
    if len(active) != 1 or (expected and active[0] != expected):
        raise ValueError("District selected date was not verified")
    # Only attribute a language to a session when the language selector is active.
    selected = page.locator('li[class*="__filterPill"][class*="__active"]').filter(
        has=page.locator('[class*="__shevronDown"]'))
    language = selected.first.inner_text().strip() if selected.count() == 1 else None
    cards = page.locator(CARDS).evaluate_all(READ)
    return active[0], options, parse_cards(cards, movie, active[0], options[active[0]], language)


def scan_movie(browser, movie, url, today=None):
    today = today or datetime.now(IST).date()
    with browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata") as context:
        def public_pages(route):
            req = route.request
            if req.resource_type in {"image", "media", "font"}:
                return route.abort()
            if req.is_navigation_request() and not valid_page(req.url):
                return route.abort()
            return route.continue_()

        context.route("**/*", public_pages)
        page = context.new_page()
        first, tabs, listings = read_date(page, url, movie)
        rows, errors = (listings if first >= today else []), []
        for day, link in sorted(tabs.items()):
            if day < today or day == first:
                continue
            try:
                _, _, found = read_date(page, link, movie, day)
                rows.extend(found)
            except Exception as exc:
                errors.append(f"{day} {str(exc).splitlines()[0]}")
                if "HTTP 403" in str(exc) or "HTTP 429" in str(exc):
                    break
        return rows, errors
