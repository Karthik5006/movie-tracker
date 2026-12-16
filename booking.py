"""Only link a specific performance on the provider that published it."""
import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from widget import IST, SITES

STATUSES = ("AVAILABLE", "FILLING FAST", "ALMOST FULL", "SOLD OUT")


def availability(slot):
    """Summarize the published price classes without inferring seat counts."""
    cta = slot.get("customGestureCTA") or {}
    sheet = (cta.get("additionalData") or {}).get("bottomSheetData") or {}
    classes = [(item.get("variableData") or {}) for item in sheet.get("widgets") or []]
    statuses = [item.get("seatAvalibility") for item in classes
                if "seatType" in item or "seatAvalibility" in item]
    if not statuses or any(s not in STATUSES for s in statuses):
        return None
    return min(statuses, key=STATUSES.index)


def direct_link(row):
    origin = urlsplit(row["url"])
    if origin.netloc == "www.district.in":
        link = row.get("booking_url") or ""
        parsed = urlsplit(link)
        params = parse_qs(parsed.query, keep_blank_values=True)
        movie = origin.path.rpartition("-MV")[2]
        if (parsed.scheme == "https" and parsed.netloc == "www.district.in"
                and re.fullmatch(r"/movies/seat-layout/[a-zA-Z0-9_-]+", parsed.path)
                and not parsed.fragment and movie.isdigit() and params.get("contentid") == [movie]
                and params.get("type") == ["MOVIES"] and len(params.get("encsessionid", [])) == 1
                and re.fullmatch(r"[a-zA-Z0-9_-]+", params["encsessionid"][0])
                and params.get("fromdate", [row["at"][:10]]) == [row["at"][:10]]
                and set(params) <= {"fromdate", "encsessionid", "freeseating", "fromsessions", "type", "contentid"}):
            return link
        return None
    if origin.netloc not in {"cinemas.bookmyshow.com", "in.bookmyshow.com"}:
        return None
    event, session = row.get("event") or "", str(row.get("session") or "")
    venue = row["venue"]
    code = SITES[venue]["venue"] if venue in SITES else venue.removeprefix("bms/")
    if not (re.fullmatch(r"ET[0-9]+", event) and re.fullmatch(r"[A-Z0-9]+", code)
            and re.fullmatch(r"[0-9]+", session)):
        return None
    day = datetime.fromisoformat(row["at"]).astimezone(IST).strftime("%Y%m%d")
    return f"https://in.bookmyshow.com/movies/hyd/seat-layout/{event}/{code}/{session}/{day}"


def seat_label(row):
    if row.get("available_seats") is not None:
        count = row["available_seats"]
        if row.get("total_seats"):
            return f"{count} of {row['total_seats']} seats available"
        return f"{count} available seat{'s' if count != 1 else ''} shown"
    status = row.get("availability")
    if status in STATUSES:
        return status.capitalize() + (" in at least one class" if status == "AVAILABLE" else "")
    return "Seats unverified"
