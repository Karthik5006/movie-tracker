"""Read the public Hyderabad date tabs and cinema cards on District movie pages."""
import json
import re
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit

from booking import direct_link, STATUSES
from listings import IST, normalized_title, venue_id

TABS = 'a[class*="__cinemaDates"][href*="fromdate="]'
CARDS = 'li[class*="__movieSessions"]'


def valid_page(url):
    parsed = urlsplit(url)
    return bool(parsed.scheme == "https" and parsed.netloc == "www.district.in"
            and re.fullmatch(r"/movies/[a-z0-9-]+-movie-tickets-in-hyderabad-MV[0-9]+", parsed.path))


def public_sessions(state, movie, day, url):
    """Use only the schedule embedded in the public page for this date and format."""
    fmt = parse_qs(urlsplit(url).query)["frmtid"][0].lower()
    content = urlsplit(url).path.rpartition("-MV")[2]
    pages = state["props"]["pageProps"]["data"]["serverState"]["movieSessions"]
    listing = pages.get(fmt + day.isoformat()) or pages[fmt]
    info = listing["meta"]["movie"]
    if (str(info["content_id"]) != content or normalized_title(info["name"]) != normalized_title(movie)
            or listing["searchDate"] not in ("", day.isoformat()) or listing["entityCode"].lower() != fmt):
        raise ValueError("Unexpected District schedule")
    cards = []
    for area in ("nearbyCinemas", "farCinemas"):
        for cinema in listing["pageData"].get(area) or []:
            times = []
            for slot in cinema["sessions"]:
                at = datetime.fromisoformat(slot["showTimeISO"])
                if (at.date() != day or at.utcoffset() != IST.utcoffset(at)
                        or slot["cid"] != cinema["id"] or slot["fid"].lower() != fmt
                        or at.strftime("%I:%M %p") != slot["showTimeText"]):
                    raise ValueError("District session mismatch")
                times.append(dict(clock=slot["showTimeText"], format=slot.get("scrnFmt"),
                                  detail=slot.get("premiumLabel"), language=slot.get("lang"),
                                  screen=slot.get("audi"), **session_details(slot, url, day)))
            if times:
                cards.append(dict(cinema=cinema["cinemaInfo"]["name"], times=times))
    return cards


def booking_link(url, day, session):
    fmt = parse_qs(urlsplit(url).query)["frmtid"][0].lower()
    content = urlsplit(url).path.rpartition("-MV")[2]
    return (f"https://www.district.in/movies/seat-layout/{fmt}?encsessionid={session}"
            f"&fromdate={day}&freeseating=false&fromsessions=true&type=MOVIES&contentid={content}")


def session_details(slot, url, day):
    session = slot["encSessionId"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", session) or slot.get("sType") != 0:
        return {}
    link = booking_link(url, day, session)
    status = (slot.get("seatStatus") or "").upper()
    result = dict(booking_url=link, session=session, disabled=slot.get("disableClick") is True,
                  availability=status if status in STATUSES else None)
    count, total = slot.get("avail"), slot.get("total")
    areas = slot.get("areas")
    if (type(count) is int and type(total) is int and 0 <= count <= total and total > 0 and areas
            and all(type(a.get("sAvail")) is int and type(a.get("sTotal")) is int
                    and 0 <= a["sAvail"] <= a["sTotal"] for a in areas)
            and count == sum(a["sAvail"] for a in areas) and total == sum(a["sTotal"] for a in areas)):
        result.update(available_seats=count, total_seats=total)
    return result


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
            row = dict(movie=movie, venue=venue, cinema=cinema, at=at.isoformat(),
                       format=fmt, language=slot.get("language") or language, url=url)
            for key in ("screen", "session", "booking_url", "availability", "available_seats",
                        "total_seats", "disabled"):
                if key in slot:
                    row[key] = slot[key]
            rows.append(row)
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
    state = json.loads(page.locator("script#__NEXT_DATA__").text_content())
    day = active[0]
    cards = public_sessions(state, movie, day, options[day])
    rows = parse_cards(cards, movie, day, options[day], None)
    # District exposes an anchor for only the first time. Verify the template
    # against that public link before constructing the other session links.
    anchor = page.locator(CARDS).locator('a[href*="/movies/seat-layout/"]').first.get_attribute("href")
    parsed = urlsplit(anchor)
    params = parse_qs(parsed.query)
    if not any(direct_link(r) and urlsplit(r["booking_url"]).path == parsed.path
               and [r.get("session")] == params.get("encsessionid")
               and params.get("contentid") == [urlsplit(url).path.rpartition("-MV")[2]]
               for r in rows):
        raise ValueError("District booking link mismatch")
    return day, options, rows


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
