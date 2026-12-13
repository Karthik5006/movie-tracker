"""Read public Hyderabad movie listings directly on the two ticketing sites."""
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit
from unicodedata import normalize

from widget import IST, SITES, TITLE_ALIASES, normalized_title, widget_url

CINEMAS = {"allu": "Allu Cinemas, Kokapet", "prasads": "Prasads Multiplex, Hyderabad"}
INDEXES = {
    "BookMyShow": "https://in.bookmyshow.com/explore/movies-hyderabad",
    "District": "https://www.district.in/movies/hyderabad",
}
HOSTS = {"in.bookmyshow.com": "BookMyShow", "district.in": "District",
         "www.district.in": "District"}
READ_PAGE = Path(__file__).with_name("schedule.js").read_text()
CLOCK = re.compile(r"\b(\d{1,2}):([0-5]\d)\s*([AP]M)\b", re.I)


def label_key(label):
    """Compare provider spelling without inventing equivalences or language names."""
    text = " ".join(normalize("NFC", label or "").casefold().split())
    return re.sub(r"\s*[-–—]\s*", "-", text)


def screening_key(row):
    at = datetime.fromisoformat(row["at"]).astimezone(IST)
    base = (row["movie"].casefold(), row["venue"], at.isoformat())
    if row.get("session"):
        # Two screens can start the same movie in the same minute. BookMyShow
        # identifies them by venue and session, independently of display labels.
        return base + ("session", str(row["session"]))
    labels = (label_key(row.get("format")), label_key(row.get("language")))
    return base + labels if any(labels) else base


def format_order(row):
    fmt, lang = label_key(row.get("format")), label_key(row.get("language"))
    return (not fmt, fmt, not lang, lang, row["at"], row["movie"], row["venue"])


def portal_for(url):
    if len(url) > 2048 or re.search(r'[\s<>\\\x00-\x1f]', url):
        return None
    if url in {widget_url(site) for site in SITES.values()}:
        return "BookMyShow"
    parsed = urlsplit(url)
    if parsed.scheme == "https":
        return HOSTS.get(parsed.netloc.lower())


def aliases(movie):
    name = normalized_title(movie)
    return next((names for names in TITLE_ALIASES.values() if name in names), {name})


def movie_link(links, source, movie):
    for url, label in links:
        if portal_for(url) != source:
            continue
        path = unquote(urlsplit(url).path).lower()
        if not path.startswith("/movies/") or "hyderabad" not in path:
            continue
        slug = re.sub(r"/et\d+/?$", "", path).rstrip("/").split("/")[-1]
        slug = re.sub(r"-movie-tickets-in-hyderabad.*$", "", slug)
        if normalized_title(label) in aliases(movie) or normalized_title(slug) in aliases(movie):
            return url


def calendar_day(value, today):
    """Read a date only when the page identifies it. Handle December rollovers."""
    value = " ".join(value.lower().replace(",", " ").split())
    if value in ("today", "tomorrow"):
        return today + timedelta(days=value == "tomorrow")
    encoded = re.search(r"(?<!\d)(20\d{2})-?(\d{2})-?(\d{2})(?!\d)", value)
    if encoded:
        return date(*map(int, encoded.groups()))
    value = re.sub(r"^(?:today|tomorrow|mon|tue|wed|thu|fri|sat|sun)\w*\s+", "", value)
    match = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})(?: (20\d\d))?", value)
    if not match:
        return None
    day, month, year = match.groups()
    try:
        month = datetime.strptime(month[:3], "%b").month
    except ValueError:
        return None
    year = int(year) if year else today.year + int(month < today.month - 6)
    return date(year, month, int(day))


def venue_id(label):
    text = normalized_title(label)
    if re.match(r"^allu cinemas?\b", text) and ("kokapet" in text or text in ("allu cinemas", "allu cinema", "allu cinemas hyderabad")):
        return "allu"
    if re.match(r"^prasad(?:s| s)?\b", text) and re.search(r"\b(multiplex|pcx|hyderabad|imax)\b", text):
        return "prasads"


def rows_for(groups, movie, day, url):
    rows = []
    if not groups:
        raise ValueError("No recognizable cinema/showtime groups")
    for group in groups:
        venue = venue_id(group["name"])
        if not venue:
            continue
        if not group["times"]:
            raise ValueError(f"Unreadable times at {venue}")
        for value in group["times"]:
            clock = CLOCK.search(value)
            if not clock:
                raise ValueError("Unreadable showtime")
            hour, minute, period = clock.groups()
            at = datetime.strptime(f"{day} {hour}:{minute} {period}", "%Y-%m-%d %I:%M %p")
            rows.append(dict(movie=movie, venue=venue, at=at.replace(tzinfo=IST).isoformat(), url=url))
    return rows


def open_page(page, url, source):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    if portal_for(url) != source:
        raise ValueError("Expected a direct ticketing site URL")
    for attempt in range(2):
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
        except BrowserTimeout:
            if attempt:
                raise
            continue
        if portal_for(page.url) != source or response is None:
            raise ValueError("Listing redirected away from the expected provider")
        if response.status < 400:
            return
        if response.status not in (502, 503, 504) or attempt:
            raise RuntimeError(f"HTTP {response.status}")
        page.wait_for_timeout(1000)


def discover(page, source, movies):
    open_page(page, INDEXES[source], source)
    page.locator('a[href*="/movies/"]').first.wait_for(state="attached")
    # Lazy-loaded cards may appear below the first screen.
    links = []
    for _ in range(4):
        links.extend(page.locator('a[href*="/movies/"]').evaluate_all("""links => links.map(a =>
            [a.href, a.querySelector('img')?.alt || a.innerText.split('\\n')[0]])"""))
        found = {m: movie_link(links, source, m) for m in movies}
        if all(found.values()):
            break
        page.evaluate("window.scrollTo(0,document.body.scrollHeight)")
        page.wait_for_timeout(500)
    if not any(portal_for(url) == source and 'hyderabad' in urlsplit(url).path.lower()
               and re.search(r"(?:/ET\d+|-MV\w+|-movie-tickets-in-)", url, re.I) for url, _ in links):
        raise ValueError("Could not verify Hyderabad movie index")
    return found


def read_movie(page, source, movie, url, today):
    if "hyderabad" not in urlsplit(url).path.lower():
        raise ValueError("Expected a Hyderabad movie link")
    open_page(page, url, source)
    # Refuse redirects to the city homepage, another movie or an access prompt.
    page.wait_for_function("""names => {
        const title = [document.title, ...[...document.querySelectorAll('h1,h2')].map(e=>e.innerText)];
        return title.some(t => names.some(n => (' '+t.toLowerCase().replace(/[^a-z0-9]+/g,' ')+' ').includes(' '+n+' ')));
    }""", arg=list(aliases(movie)))
    view = page.wait_for_function(READ_PAGE, arg="entry", polling=250).json_value()
    if view == "upcoming":
        return [], []
    if view == "book":
        page.locator('[data-tracker-book]').click()
    dates = page.wait_for_function(READ_PAGE, arg="dates", polling=250).json_value()
    targets = {}
    for tab in dates:
        day = calendar_day(tab["value"], today)
        if day and day >= today:
            targets.setdefault(day, tab)
    if not targets:
        raise ValueError("No verified current or future dates")
    shows, errors = [], []
    for day, tab in sorted(targets.items(), key=lambda item: not item[1]["selected"]):
        try:
            if not tab["selected"]:
                if portal_for(tab["href"]) == source:
                    open_page(page, tab["href"], source)
                else:
                    page.evaluate(READ_PAGE, "beforeSwitch")
                    page.locator(f'[data-tracker-date="{tab["id"]}"]').first.click()
            data = page.wait_for_function(READ_PAGE, arg={"value": tab["value"], "iso": day.isoformat()},
                                          polling=250).json_value()
            if portal_for(page.url) != source or "hyderabad" not in page.url.lower():
                raise ValueError("Unexpected booking page")
            shows.extend(rows_for(data, movie, day, url))
        except Exception as exc:
            errors.append(f"{day} {str(exc).splitlines()[0]}")
    return shows, errors


def scan_source(browser, source, movies, overrides):
    def route_request(route):
        request = route.request
        if request.resource_type in {"image", "media", "font"}:
            return route.abort()
        if request.is_navigation_request() and portal_for(request.url) != source:
            return route.abort()
        return route.continue_()

    context = browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata")
    try:
        context.route("**/*", route_request)
        page = context.new_page()
        page.set_default_timeout(10000)
        pages = {m: overrides.get(m) for m in movies}
        missing = [m for m in movies if not pages[m]]
        shows, errors = [], []
        if missing:
            try:
                pages.update(discover(page, source, missing))
            except Exception as exc:
                errors.append(f"Index unavailable. {str(exc).splitlines()[0]}")
        for movie, url in pages.items():
            if not url:
                if not errors:
                    print(f"{source} · {movie} · no matching link on the city index")
                continue
            try:
                found, failures = read_movie(page, source, movie, url, datetime.now(IST).date())
                shows.extend(found)
                errors.extend(f"{movie} {message}" for message in failures)
                print(f"{source} · {movie} · {len(found)} matching listings")
            except Exception as exc:
                errors.append(f"{movie} {str(exc).splitlines()[0]}")
        return shows, errors
    finally:
        context.close()
