"""Read public BookMyShow booking widgets, directly or in an embedded frame."""
import re
import json
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
TITLE_ALIASES = {
    "dune part three": {"dune part three", "dune three", "dune 3", "dune part 3", "dune iii", "dune part iii"},
    "avengers doomsday": {"avengers doomsday"},
}
SITES = {
    "allu": {"name": "Allu Cinemas, Kokapet", "url": "https://www.allucinemas.com/",
             "domain": "www.allucinemas.com", "venue": "ALUC"},
    "prasads": {"name": "Prasads Multiplex, Hyderabad", "url": "https://prasadz.com/",
                "domain": "www.prasadz.com", "venue": "PRHN", "ignore_https_errors": True},
}
GROUPS = 'div[class*="__ShowTimeList-"]'
EXTRACT = """els => els.map(el => ({
    title: el.querySelector('[class*="__VenueTitle-"]')?.textContent?.trim(),
    times: [...el.querySelectorAll('div[class*="__Pills-"]')]
      .map(p => p.textContent.trim())
}))"""


# The public time buttons use window.open instead of anchors. Read the target
# synchronously without opening popups or making requests to the booking page.
TARGETS = """(els, titles) => {
    const open = window.open;
    let href;
    try {
        window.open = url => { href = url; return null; };
        return els.map(el => {
            const title = el.querySelector('[class*="__VenueTitle-"]')?.textContent.trim();
            if (!titles.includes(title)) return [];
            return [...el.querySelectorAll('div[class*="__Pills-"]')].map(button => {
                href = null;
                button.click();
                return href;
            });
        });
    } finally { window.open = open; }
}"""


def add_targets(locator, groups, movie_specs, site, day):
    titles = [g["title"] for g in groups if g["title"] and any(
        matching_title(g["title"], movie, family) for movie, family in movie_specs)]
    targets = locator.evaluate_all(TARGETS, titles)
    for group, links in zip(groups, targets, strict=True):
        if group["title"] not in titles:
            continue
        if len(links) != len(group["times"]):
            raise ValueError("Widget showtimes changed during inspection")
        group["targets"] = []
        for link in links:
            match = re.fullmatch(r"https://in[.]bookmyshow[.]com/movies/(?:hyd|hyderabad)?/"
                                 r"seat-layout/(ET[0-9]+)/([A-Z0-9]+)/([0-9]+)/([0-9]{8})", (link or "").partition("?")[0])
            if not match or match[2] != site["venue"] or match[4] != day.strftime("%Y%m%d"):
                raise ValueError("Unverified BookMyShow booking target")
            group["targets"].append(dict(event=match[1], session=match[3]))


def normalized_title(title):
    return " ".join(re.findall(r"\w+", title.casefold()))


def listing_details(title):
    """Read the widget's Title (format)(optional repeated language) - language."""
    text = " ".join(title.split())
    # The final suffix is outside parentheses. Internal hyphens belong to the format.
    suffix = re.search(r"\s+[-–—]\s+([^()]+)$", text)
    language = suffix[1].strip() if suffix else None
    prefix = text[:suffix.start()] if suffix else text
    tags = re.findall(r"\(([^()]*)\)", prefix)
    formats = [tag.strip() for tag in tags if tag.strip() and
               (not language or tag.strip().casefold() != language.casefold())]
    return {"format": " · ".join(formats) or None, "language": language}


def matching_title(title, movie, family=False):
    # DNK matches DNK - Telugu / DNK (2D) - Telugu, but not DNK 2 or another title.
    name = re.split(r"\s+[-–—]\s+|\(", title, maxsplit=1)[0].strip()
    requested = normalized_title(movie)
    for aliases in TITLE_ALIASES.values():
        if requested in aliases:
            return normalized_title(name) in aliases
    if family:
        return bool(re.match(r"^"+re.escape(movie.strip())+r"(?:\s|:|$)", name, re.I))
    return name.casefold() == movie.strip().casefold()


def parse_groups(groups, movie, target, family=False):
    rows = []
    if not groups:
        raise ValueError("Schedule did not contain recognizable movie groups")
    for group in groups:
        title, times = group.get("title"), group.get("times")
        if not title or not isinstance(times, list) or not times:
            raise ValueError("Incomplete movie group; schedule remains unverified")
        for index, clock in enumerate(times):
            try:
                stamp = datetime.strptime(target.isoformat()+" "+clock, "%Y-%m-%d %I:%M %p")
            except (ValueError, TypeError):
                raise ValueError("Unrecognized showtime; schedule remains unverified") from None
            if matching_title(title, movie, family=family):
                details = group["targets"][index] if "targets" in group else {}
                rows.append({"title": title, "at": stamp.replace(tzinfo=IST).isoformat(), **details})
    return sorted({(r["title"], r["at"], r.get("session")): r for r in rows}.values(), key=lambda r: r["at"])


def widget_url(site):
    return "https://cinemas.bookmyshow.com/iframe?domain=" + site["domain"]


def _scan_catalog(browser, site, movie_specs, target=None, today=None, standalone=False):
    """No direct booking pages, seat layouts, login, checkout or alternate feeds."""
    url = widget_url(site) if standalone else site["url"]
    context = browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata",
                                  ignore_https_errors=not standalone and site.get("ignore_https_errors", False))
    if standalone:
        # Keep top-level navigation on the public widget. No cinema homepages.
        def route_widget(route):
            request = route.request
            host = urlsplit(request.url).hostname or ""
            if any(host.removeprefix("www.") == s["domain"].removeprefix("www.") for s in SITES.values()):
                return route.abort()
            if request.is_navigation_request() and request.url != url:
                return route.abort()
            return route.continue_()
        context.route("**/*", route_widget)
    page = context.new_page()
    page.set_default_timeout(20000)
    widget_status = []
    script_errors = []
    context.on('weberror', lambda error: script_errors.append(str(error)[:300]) if len(script_errors) < 6 else None)
    context.on("response", lambda response: widget_status.append(response.status)
            if response.url.startswith("https://cinemas.bookmyshow.com/iframe?") else None)
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        # The iframe locator below waits for the booking widget independently.
        # Other page assets need not finish loading before that wait begins.
        try:
            response = page.goto(url, wait_until="commit", timeout=45000)
        except PlaywrightTimeoutError:
            print(f"{site['name']}: opening the official site timed out; retrying once", flush=True)
            page.close()
            page = context.new_page()
            page.set_default_timeout(20000)
            response = page.goto(url, wait_until="commit", timeout=45000)
        if response is None or response.status >= 400:
            raise RuntimeError(f"Official website unavailable (HTTP {response.status if response else 'unknown'})")
        if urlsplit(page.url).hostname != urlsplit(url).hostname:
            raise ValueError("Official website redirected to a different host")
        frame_element = None
        if standalone:
            src = page.url
            frame = page.main_frame
        else:
            frame_element = page.locator('iframe[src*="cinemas.bookmyshow.com/iframe"]')
            frame_element.wait_for(state="attached")
            if frame_element.count() != 1:
                raise ValueError("Expected one official booking widget")
            src = frame_element.get_attribute("src").strip()
            frame = frame_element.element_handle().content_frame()
        parsed = urlsplit(src)
        if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "cinemas.bookmyshow.com", "/iframe") or parse_qs(parsed.query).get("domain") != [site["domain"]]:
            raise ValueError("Booking widget identity changed")
        if frame is None:
            raise RuntimeError("Booking widget did not load")
        radios = frame.locator('input[name="flow-type"]')
        stage = 'opening cinema controls'
        try:
            # The widget can start below the fold. RAF-based polling may stop
            # in an offscreen iframe, even though its DOM has already loaded.
            # Cinema mode does not depend on the Movies dropdown being populated.
            if frame_element is not None:
                frame_element.scroll_into_view_if_needed()
            label = frame.get_by_text("Cinemas", exact=True)
            try:
                label.click(timeout=6000)
                frame.locator('select[name="cinemas"]').wait_for(state="attached", timeout=4000)
            except Exception:
                # A small radio may be covered by its label or a sticky header.
                # Keyboard activation avoids that pointer hit-test dependency.
                stage = 'keyboard cinema selection'
                if radios.nth(1).is_visible():
                    radios.nth(1).press("Space", timeout=6000)
                else:
                    label.click(timeout=6000)
                frame.locator('select[name="cinemas"]').wait_for(state="attached")
        except Exception as error:
            original = f"{type(error).__name__}: {' '.join(str(error).split())[:1600]}"
            try:
                radio_state = radios.evaluate_all("els=>els.map(e=>({checked:e.checked,html:e.outerHTML,visible:!!(e.offsetWidth||e.offsetHeight)}))")
            except Exception:
                radio_state = []
            try:
                detail = " ".join(frame.locator("body").inner_text(timeout=3000).split())[:350]
            except Exception:
                detail = "Widget body could not be read"
            raise RuntimeError(f"Widget controls unavailable at {stage}; {original}; HTTP {widget_status}; radios={json.dumps(radio_state)}; script_errors={json.dumps(script_errors)}; {detail}") from None
        # Prasads asks for a location; Allu already has a single location.
        location = frame.locator('select[name="location"]')
        if location.count():
            frame.wait_for_selector('select[name="location"] option[value="HYD"]', state="attached")
            location.select_option("HYD")
        cinema = frame.locator('select[name="cinemas"]')
        frame.wait_for_selector(f'select[name="cinemas"] option[value="{site["venue"]}"]', state="attached")
        cinema.select_option(site["venue"])
        frame.wait_for_function("""() => {
            const s=document.querySelector('select[name="date"]');
            return s && [...s.options].some(o=>/^\\d{8}$/.test(o.value))
                && ![...s.options].some(o=>o.textContent.includes('Loading'));
        }""", polling=200)
        options = frame.locator('select[name="date"] option').evaluate_all(
            "els=>els.filter(o=>/^\\d{8}$/.test(o.value)).map(o=>({value:o.value, disabled:o.disabled}))")
        published = {datetime.strptime(o["value"], "%Y%m%d").date(): o for o in options}
        if not published:
            raise ValueError("Date calendar could not be verified")
        today = today or datetime.now(IST).date()
        desired = [target] if target else sorted(day for day, option in published.items()
                                                if day >= today and not option["disabled"])
        days, errors = {}, {}
        for day in desired:
            option = published.get(day)
            if option is None or option["disabled"]:
                days[day] = {movie: {"listed": False, "rows": []} for movie, _ in movie_specs}
                continue
            try:
                frame.locator('select[name="date"]').select_option(option["value"])
                frame.wait_for_selector(GROUPS, state="visible")
                timed_out = False
                try:
                    frame.wait_for_function("""() => {
                        const groups = [...document.querySelectorAll('div[class*="__ShowTimeList-"]')];
                        return groups.length > 0 && groups.every(el =>
                            el.querySelector('[class*="__VenueTitle-"]')?.textContent?.trim()
                            && el.querySelectorAll('div[class*="__Pills-"]').length > 0
                            && [...el.querySelectorAll('div[class*="__Pills-"]')]
                                .every(p => p.textContent.trim()));
                    }""", polling=200)
                except PlaywrightTimeoutError:
                    timed_out = True
                if frame.locator('select[name="date"]').input_value() != day.strftime("%Y%m%d"):
                    raise ValueError("Widget changed the selected date")
                raw_groups = frame.locator(GROUPS).evaluate_all(EXTRACT)
                if standalone:
                    add_targets(frame.locator(GROUPS), raw_groups, movie_specs, site, day)
                groups = raw_groups
                all_unrelated_finished = False
                if timed_out:
                    # A named, unrelated film can remain on today's page after
                    # its last showtime disappears. Keep all watched groups and
                    # unidentified groups subject to full validation.
                    incomplete = [g for g in groups if not g["title"] or not all(g["times"]) or not g["times"]]
                    print(f"{site['name']} · {day}: incomplete listings "
                          f"{[(g['title'], len(g['times'])) for g in incomplete]}", flush=True)
                    groups = [g for g in groups if g["times"] or not g["title"] or any(
                        matching_title(g["title"], movie, family) for movie, family in movie_specs)]
                    all_unrelated_finished = bool(raw_groups) and not groups and day == today
                if all_unrelated_finished:
                    days[day] = {movie: {"listed": True, "rows": []} for movie, _ in movie_specs}
                else:
                    days[day] = {movie: {"listed": True, "rows": parse_groups(groups, movie, day, family=family)}
                                 for movie, family in movie_specs}
            except Exception as error:
                errors[day] = f"{type(error).__name__}: {str(error).splitlines()[0]}"
        return {"days": days, "errors": errors, "dates": sorted(d.isoformat() for d in published)}
    finally:
        context.close()


def scan_site(browser, site, movie, target):
    """Compatibility helper for an exact title and one date."""
    result = _scan_catalog(browser, site, [(movie, False)], target=target)
    if target in result["errors"]:
        raise ValueError(result["errors"][target])
    return dict(result["days"][target][movie], dates=result["dates"])


def scan_watchlist(browser, site, movies, today=None):
    """Visit each currently published date once and match all requested titles."""
    return _scan_catalog(browser, site, [(movie, True) for movie in movies], today=today)


def scan_direct_widgets(browser, movies, today=None):
    """Produce publisher-compatible rows from the BookMyShow-hosted schedule."""
    rows, errors = [], []
    for venue, site in SITES.items():
        try:
            catalog = _scan_catalog(browser, site, [(movie, False) for movie in movies],
                                    today=today, standalone=True)
        except Exception as exc:
            errors.append(f"{venue} {type(exc).__name__} {str(exc).splitlines()[0][:200]}")
            continue
        if not catalog["days"] and not catalog["errors"]:
            errors.append(f"{venue} has no verifiable enabled dates")
        errors.extend(f"{venue} {day} {error}" for day, error in catalog["errors"].items())
        for day, observations in catalog["days"].items():
            for movie, result in observations.items():
                for row in result["rows"]:
                    rows.append({**row, "venue": venue, "movie": movie, "url": widget_url(site),
                                 **listing_details(row["title"])})
    return rows, errors
