"""Count explicitly available seats on BookMyShow's public accessibility grid."""
import re
import time
from datetime import datetime
from urllib.parse import urlsplit

from booking import direct_link
from listings import IST, aliases, normalized_title


def options(select):
    values = select.evaluate("el => [...el.options].map(o => o.value).filter(Boolean)")
    if not values or len(values) != len(set(values)):
        raise ValueError("Unverified seat options")
    return values


def read_grid(page, deadline):
    # Changing these filters displays tables. Never press a seat's Select button.
    page.get_by_label("Select number of tickets, required").select_option("1")
    category = page.get_by_label("Select seat category", exact=True)
    row = page.get_by_label("Select row", exact=True)
    available = 0
    visited = set()
    for price_class in options(category):
        category.select_option(price_class)
        for name in options(row):
            if time.monotonic() >= deadline or name in visited:
                raise ValueError("Incomplete seat grid")
            visited.add(name)
            row.select_option(name)
            table = page.get_by_role("grid", name="Seats for Row " + name, exact=True)
            seats = table.evaluate("""el => [...el.querySelectorAll('tbody tr')].map(tr =>
                [...tr.cells].slice(0,2).map(cell => cell.innerText.trim()))""")
            if not seats or len({s[0] for s in seats}) != len(seats):
                raise ValueError("Incomplete seat row")
            for number, status in seats:
                if not number or status not in {"Available", "Booked"}:
                    raise ValueError("Unknown seat status")
                available += status == "Available"
    return available


def read_layout(page, row, deadline):
    link = direct_link(row)
    if not link or urlsplit(link).netloc != "in.bookmyshow.com":
        raise ValueError("Missing BookMyShow session")
    response = page.goto(link, wait_until="domcontentloaded")
    if not response or not response.ok or page.url != link:
        raise ValueError(f"Seat layout unavailable (HTTP {response.status if response else 'unknown'})")
    heading = page.locator("h1")
    title = heading.inner_text().split(" (")[0].split(" - ")[0]
    at = datetime.fromisoformat(row["at"]).astimezone(IST)
    detail = heading.locator("..").locator("span").first.inner_text()
    cinema, date, clock = [s.strip() for s in detail.split("|")]
    if (normalized_title(title) not in aliases(row["movie"]) or
            date != at.strftime("%a, %d %B, %Y") or clock != at.strftime("%I:%M %p") or
            (row.get("cinema") and normalized_title(cinema) != normalized_title(row["cinema"]))):
        raise ValueError("Unexpected seat layout")
    show_map = page.get_by_text("Select Seats", exact=True).first
    show_map.wait_for()
    dialog = page.locator("body").inner_text().partition("How many seats?")[2].partition("Select Seats")[0]
    prices = re.findall(r"₹[ ]*[0-9,.]+\s+([^\n]+)", dialog)
    if prices and len(prices) == dialog.count("₹") and all(s.strip() == "SOLD OUT" for s in prices):
        return 0
    show_map.click()
    page.get_by_label("Open accessibility seat selection").click()
    count = read_grid(page, deadline)
    if page.url != link:
        raise ValueError("Seat layout changed")
    return count


def check_new(browser, rows, budget=20):
    """Bound latency and traffic on bulk releases. Keep listing labels on failure."""
    deadline = time.monotonic() + budget
    checked = 0
    for row in rows:
        if checked >= 4 or time.monotonic() >= deadline:
            break
        if row.get("availability") == "SOLD OUT" or not direct_link(row):
            continue
        checked += 1
        with browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata") as context:
            context.set_default_timeout(4500)
            page = context.new_page()
            try:
                row["available_seats"] = read_layout(page, row, deadline)
            except Exception as exc:
                reason = str(exc).splitlines()[0][:110]
                print(f"Seat count unverified · {reason}", flush=True)
                if "HTTP 403" in reason or "HTTP 429" in reason:
                    break
