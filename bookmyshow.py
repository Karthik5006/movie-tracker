"""Hyderabad schedules from public BookMyShow movie pages, across cinemas."""
import json
import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from booking import availability
from listings import IST, aliases, normalized_title, portal_for
from widget import SITES

MOVIE = re.compile(r"/movies/hyderabad/[a-z0-9-]+/ET\d+")
SCHEDULE = re.compile(r"/movies/hyderabad/[a-z0-9-]+/buytickets/(ET\d+)/(20\d{6})")
LANGUAGES = 'ul > li:has(> section [role="button"][aria-label])'


def valid_schedule(url):
    parsed = urlsplit(url)
    return (portal_for(url) == "BookMyShow" and parsed.netloc == "in.bookmyshow.com"
            and bool(SCHEDULE.fullmatch(parsed.path)))


def venue_id(code):
    # Keep the venue IDs used in the existing history when a widget also covers it.
    return next((key for key, site in SITES.items() if site["venue"] == code), "bms/" + code)


def parse_schedule(html, url, movie, language):
    """The visible list is virtualized. Read all cards embedded in the page HTML."""
    if not valid_schedule(url):
        raise ValueError("Expected a Hyderabad BookMyShow schedule")
    parsed = urlsplit(url)
    event, day = SCHEDULE.fullmatch(parsed.path).groups()
    marker = "window.__INITIAL_STATE__ = "
    if marker not in html:
        raise ValueError("No embedded BookMyShow schedule")
    state, _ = json.JSONDecoder().raw_decode(html.split(marker, 1)[1].lstrip())
    queries = state["showtimesFunctionalApi"]["queries"].values()
    result, = [q for q in queries if "showtimeWidgets" in q.get("data", {}).get("data", {})]
    data = result["data"]["data"]
    info = data["additionalData"]
    if (not result["isSuccess"] or result["originalArgs"]["regionCode"] != "HYD"
            or normalized_title(data["header"]["title"]["text"]) not in aliases(movie)
            or info["dateCode"] != day or info["refEventCode"] != event
            or info["language"].casefold() != language.casefold()
            or parse_qs(parsed.query).get("language") != [language.casefold()]):
        raise ValueError("Unverified movie, city, language or date on BookMyShow")
    days = {item["id"] for widget in data["topStickyWidgets"] for item in widget["data"]
            if item.get("cta", {}).get("type") == "dateSelector"}
    if day not in days or not all(re.fullmatch(r"20\d{6}", d) for d in days):
        raise ValueError("Unverified BookMyShow date tabs")
    # When only one format is selected the venue card omits the section heading.
    selected = None
    if info["eventCode"] != "*":
        label, = [item["leftText"]["data"][0]["components"][0]["text"]
                  for widget in data["topStickyWidgets"] for item in widget["data"]
                  if item.get("styleId") == "format-style"]
        name, _, selected = (part.strip() for part in label.partition("•"))
        if name.casefold() != language.casefold() or not selected:
            raise ValueError("Unverified single-format schedule")
    rows = []
    for widget in data["showtimeWidgets"]:
        if widget["type"] != "groupList":
            continue
        for group in widget["data"]:
            if group["type"] != "venueGroup":
                continue
            for card in group["data"]:
                rows.extend(parse_card(card, url, movie, language, day, selected, info["eventCode"]))
    if not rows:
        raise ValueError("No verified BookMyShow cinema cards")
    return rows, days


def parse_card(card, url, movie, language, day, selected, selected_event):
    data = card["additionalData"]
    code, cinema = data["venueCode"], data["venueName"].strip()
    if (card["type"] != "venue-card" or not cinema or not re.fullmatch("[A-Z0-9]+", code)
            or not card["showtimesSections"]):
        raise ValueError("Incomplete BookMyShow cinema")
    for section in card["showtimesSections"]:
        title = (section["text"][0]["components"][0]["text"].strip() if section.get("text")
                 else f"{language} {selected}" if selected else "")
        if not title.casefold().startswith(language.casefold() + " ") or not section["showtimes"]:
            raise ValueError(f"Unverified format at {cinema}")
        fmt = title[len(language):].strip()
        event = (section.get("additionalData") or {}).get("eventCode") or selected_event
        for slot in section["showtimes"]:
            show = slot["additionalData"]
            at = datetime.strptime(show["showDateTime"], "%Y%m%d%H%M").replace(tzinfo=IST)
            if (show["showDateCode"] != day or at.strftime("%Y%m%d") != day
                    or at.strftime("%I:%M %p") != slot["title"] or not show["sessionId"]):
                raise ValueError(f"Inconsistent showtime at {cinema}")
            screen = " ".join((slot.get("screenAttr") or "").split())
            yield dict(movie=movie, venue=venue_id(code), cinema=cinema, at=at.isoformat(),
                       format=fmt, screen=screen or None, language=language, url=url,
                       session=show["sessionId"], event=event, availability=availability(slot))


def open_movie(page, url, movie):
    if portal_for(url) != "BookMyShow" or not MOVIE.fullmatch(urlsplit(url).path):
        raise ValueError("Expected a BookMyShow Hyderabad movie page")
    response = page.goto(url, wait_until="domcontentloaded")
    if not response or not response.ok:
        raise RuntimeError(f"HTTP {response.status if response else 'unknown'}")
    if page.url != url or normalized_title(movie) not in normalized_title(page.title()):
        raise ValueError("Unexpected BookMyShow movie page")
    page.get_by_role("button", name="Book tickets", exact=True).first.click()
    page.get_by_text("Select language and format", exact=True).wait_for()
    choices = page.locator(LANGUAGES)
    choices.first.wait_for()
    return choices


def read_language(page, choices, index):
    group = choices.nth(index)
    language = group.locator("section").first.text_content().strip()
    formats = group.get_by_role("button")
    select = formats if formats.count() == 1 else group.get_by_role("button", name="Select all", exact=True)
    select.click()
    page.wait_for_url(re.compile(r"/buytickets/ET\d+/20\d{6}"))
    # BookMyShow initially opens today's date, then selects the first published day.
    page.locator('a[href*="/cinemas/hyderabad/"][href*="/buytickets/"]').first.wait_for(state="attached")
    if not language or not valid_schedule(page.url):
        raise ValueError("Expected a BookMyShow language schedule")
    return language, page.url


def read_day(page, url, movie, language):
    if not valid_schedule(url):
        raise ValueError("Unexpected BookMyShow listing URL")
    response = page.goto(url, wait_until="domcontentloaded")
    if not response or not response.ok:
        raise RuntimeError(f"HTTP {response.status if response else 'unknown'}")
    if page.url != url:
        raise ValueError("Schedule redirected away from requested date")
    return parse_schedule(response.text(), url, movie, language)


def scan_movie(browser, movie, url, today=None):
    today = (today or datetime.now(IST).date()).strftime("%Y%m%d")
    rows, errors = [], []
    with browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata") as context:
        def public_pages(route):
            req = route.request
            if req.is_navigation_request() and (req.url != url and not valid_schedule(req.url)):
                return route.abort()
            if req.resource_type in {"image", "media", "font"}:
                return route.abort()
            return route.continue_()

        context.route("**/*", public_pages)
        page, dates = context.new_page(), context.new_page()
        context.set_default_timeout(20000)
        # Date pages already contain all listings. Only download the HTML.
        dates.route("**/*", lambda r: r.fallback() if r.request.is_navigation_request() else r.abort())
        choices = open_movie(page, url, movie)
        languages = choices.locator("section:first-child").all_text_contents()
        if not languages or len(set(languages)) != choices.count():
            raise ValueError("Cannot identify all BookMyShow languages")
        for index, expected in enumerate(languages):
            try:
                if index:
                    choices = open_movie(page, url, movie)
                language, first = read_language(page, choices, index)
                if language != expected.strip():
                    raise ValueError("Language choices changed during scan")
                initial, days = read_day(dates, first, movie, language)
                base = urlsplit(first)
                start = base.path[-8:]
                if start >= today:
                    rows.extend(initial)
                for day in sorted(days - {start}):
                    if day < today:
                        continue
                    # Substitute only dates offered in this language's calendar.
                    link = base._replace(path=base.path[:-8] + day).geturl()
                    try:
                        found, _ = read_day(dates, link, movie, language)
                        rows.extend(found)
                    except Exception as error:
                        if str(error) in {"HTTP 403", "HTTP 429"}:
                            raise
                        errors.append(f"{language} {day} {str(error).splitlines()[0][:120]}")
            except Exception as error:
                errors.append(str(error).splitlines()[0][:180])
                if errors[-1] in {"HTTP 403", "HTTP 429"}:
                    break
    return rows, errors
