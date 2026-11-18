"""Read the booking widgets embedded on the two official cinema websites."""
import re
import json
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SITES = {
    "allu": {"name": "Allu Cinemas, Kokapet", "url": "https://www.allucinemas.com/",
             "domain": "www.allucinemas.com", "venue": "ALUC"},
    "prasads": {"name": "Prasads Multiplex, Hyderabad", "url": "https://prasadz.com/",
                "domain": "www.prasadz.com", "venue": "PRHN"},
}
GROUPS = 'div[class*="__ShowTimeList-"]'
EXTRACT = """els => els.map(el => ({
    title: el.querySelector('[class*="__VenueTitle-"]')?.textContent?.trim(),
    times: [...el.querySelectorAll('div[class*="__Pills-"]')]
      .map(p => p.textContent.trim())
}))"""


def matching_title(title, movie, family=False):
    # DNK matches DNK - Telugu / DNK (2D) - Telugu, but not DNK 2 or another title.
    name = re.split(r"\s+-\s+|\(", title, maxsplit=1)[0].strip()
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
        for clock in times:
            try:
                stamp = datetime.strptime(target.isoformat()+" "+clock, "%Y-%m-%d %I:%M %p")
            except (ValueError, TypeError):
                raise ValueError("Unrecognized showtime; schedule remains unverified") from None
            if matching_title(title, movie, family=family):
                rows.append({"title": title, "at": stamp.replace(tzinfo=IST).isoformat()})
    return sorted({(r["title"], r["at"]): r for r in rows}.values(), key=lambda r: r["at"])


def _scan_catalog(browser, site, movie_specs, target=None, today=None):
    """No direct booking pages, seat layouts, login, checkout or alternate feeds."""
    context = browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata")
    page = context.new_page()
    page.set_default_timeout(20000)
    widget_status = []
    script_errors = []
    page.on('pageerror', lambda error: script_errors.append(str(error)[:300]) if len(script_errors) < 6 else None)
    page.on("response", lambda response: widget_status.append(response.status)
            if response.url.startswith("https://cinemas.bookmyshow.com/iframe?") else None)
    try:
        response = page.goto(site["url"], wait_until="domcontentloaded", timeout=45000)
        if response is None or response.status >= 400:
            raise RuntimeError(f"Official website unavailable (HTTP {response.status if response else 'unknown'})")
        if urlsplit(page.url).hostname != urlsplit(site["url"]).hostname:
            raise ValueError("Official website redirected to a different host")
        frame_element = page.locator('iframe[src*="cinemas.bookmyshow.com/iframe"]')
        frame_element.wait_for(state="attached")
        if frame_element.count() != 1:
            raise ValueError("Expected one official booking widget")
        src = frame_element.get_attribute("src").strip()
        parsed = urlsplit(src)
        if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "cinemas.bookmyshow.com", "/iframe") or parse_qs(parsed.query).get("domain") != [site["domain"]]:
            raise ValueError("Booking widget identity changed")
        frame = frame_element.element_handle().content_frame()
        if frame is None:
            raise RuntimeError("Booking widget did not load")
        radios = frame.locator('input[name="flow-type"]')
        stage = 'waiting for populated options'
        try:
            # Wait for a real option loaded by the widget before clicking its flow switch.
            # Clicking server-rendered labels before hydration can otherwise be ignored.
            frame.wait_for_function("""() => [...document.querySelectorAll('select option')]
                .some(o => !o.disabled && o.value && o.value !== 'disabled')""")
            # Prefer the actual radio when visible. Some themes do not associate
            # their text label with the input, while others visually hide the radio.
            def choose_cinemas():
                control = radios.nth(1)
                if control.is_visible():
                    control.click()
                else:
                    frame.get_by_text("Cinemas", exact=True).click()
            stage = 'clicking cinema radio'
            choose_cinemas()
            stage = 'verifying cinema radio'
            checked = "() => document.querySelectorAll('input[name=\"flow-type\"]')[1]?.checked"
            try:
                frame.wait_for_function(checked, timeout=1500)
            except Exception:
                # The widget can visually hide its real radio without associating
                # the label. Activate that input's ordinary DOM click handler.
                stage = 'activating cinema radio handler'
                radios.nth(1).evaluate("element => element.click()")
                frame.wait_for_function(checked, timeout=10000)
        except Exception as error:
            original = f"{type(error).__name__}: {str(error).splitlines()[0]}"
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
        }""")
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
                frame.wait_for_function("""() => {
                    const groups = [...document.querySelectorAll('div[class*="__ShowTimeList-"]')];
                    return groups.length > 0 && groups.every(el =>
                        el.querySelector('[class*="__VenueTitle-"]')?.textContent?.trim()
                        && el.querySelectorAll('div[class*="__Pills-"]').length > 0
                        && [...el.querySelectorAll('div[class*="__Pills-"]')]
                            .every(p => p.textContent.trim()));
                }""")
                if frame.locator('select[name="date"]').input_value() != day.strftime("%Y%m%d"):
                    raise ValueError("Widget changed the selected date")
                groups = frame.locator(GROUPS).evaluate_all(EXTRACT)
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

