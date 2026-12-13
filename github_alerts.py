"""Use one GitHub issue as both the notification thread and the delivery log."""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from listings import CINEMAS, IST, format_order, portal_for, screening_key

THREAD = "<!-- movie-tracker:hyderabad:v1 -->"
TITLE = "New shows at Allu Cinemas and Prasads"
BOT = "github-actions[bot]"
COOLDOWN = timedelta(minutes=30)


def api(path, body=None):
    base = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/"
    headers = {"Accept": "application/vnd.github+json", "Content-Type": "application/json"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    elif body is not None:
        raise RuntimeError("Publishing requires the Actions token")
    payload = json.dumps(body).encode() if body is not None else None
    items = []
    page = 1
    while True:
        suffix = "" if page == 1 else f"&page={page}"
        req = Request(base + path + suffix, headers=headers, data=payload)
        with urlopen(req, timeout=20) as response:
            data = json.load(response)
            if body is not None:
                return data
            items.extend(data)
            if 'rel="next"' not in response.headers.get("Link", ""):
                return items
        page += 1


def is_digest(item):
    return (item.get("user") or {}).get("login") == BOT and (item["body"] or "").startswith(THREAD)


def group_shows(shows, now):
    groups = {}
    for row in shows:
        at = datetime.fromisoformat(row["at"]).astimezone(IST)
        if at <= now:
            continue
        venue, url = row["venue"], row["url"]
        portal = portal_for(url)
        if not portal or venue not in CINEMAS:
            raise ValueError("Unexpected listing source or cinema")
        key = json.dumps(screening_key(row))
        digest = hashlib.sha256(key.encode()).hexdigest()[:32]
        _, links = groups.setdefault(digest, (row, {}))
        links[portal] = url
    return groups


def display_label(value):
    # Provider text cannot supply Markdown links, mentions or delivery markers.
    text = " ".join((value or "Not listed").split()).replace("`", "ʼ")
    return f"`{text}`"


def publish(shows, request=api, now=None):
    now = now or datetime.now(timezone.utc)
    groups = group_shows(shows, now)
    if not groups:
        return "No future matches. No GitHub alert needed."
    issues = request("issues?state=all&creator=github-actions%5Bbot%5D&per_page=100")
    thread = next((item for item in issues if "pull_request" not in item and is_digest(item)), None)
    if thread:
        path = f"issues/{thread['number']}/comments"
        history = [thread] + [c for c in request(path + "?per_page=100") if is_digest(c)]
        for item in history:
            for key in re.findall(r"<!-- show:([0-9a-f]{32}) -->", item["body"]):
                groups.pop(key, None)
        if not groups:
            return "All matching shows were already announced."
        latest = max(datetime.fromisoformat(item["created_at"]) for item in history)
        if now - latest < COOLDOWN:
            return "Last alert was less than 30 minutes ago. Recheck new listings next scan."
    else:
        path = "issues"

    lines = [THREAD, "### New showtimes · Hyderabad (IST)", "",
             "Listings can change. Check the booking page for seat availability.", ""]
    count = 0
    size = sum(map(len, lines)) + len(lines)
    previous = None
    for key, (row, links) in sorted(groups.items(), key=lambda pair: format_order(pair[1][0])):
        at = datetime.fromisoformat(row["at"]).astimezone(IST)
        movie, venue = row["movie"], row["venue"]
        labels = (row.get("format"), row.get("language"))
        heading = ""
        if labels != previous:
            heading = f"\n#### Format {display_label(labels[0])} · Language {display_label(labels[1])}\n\n"
            previous = labels
        sources = " · ".join(f"[{portal}](<{url}>)" for portal, url in sorted(links.items()))
        line = (heading + f"- **{movie}** · {CINEMAS[venue]} · {at:%a %d %b %Y, %I:%M %p} · "
                f"{sources} <!-- show:{key} -->")
        if size + len(line) > 60000:
            break  # Any remaining live listings will be eligible next scan.
        lines.append(line)
        size += len(line) + 1
        count += 1
    if not count:
        raise ValueError("Listing exceeds GitHub issue size")
    payload = {"body": "\n".join(lines)}
    if not thread:
        payload["title"] = TITLE
    # Do not retry an ambiguous POST. The next scan reads the server's history first.
    result = request(path, payload)
    return f"Posted one GitHub alert for {count} new show(s). {result['html_url']}"


if __name__ == "__main__":
    print(publish(json.loads(Path(sys.argv[1]).read_text())))
