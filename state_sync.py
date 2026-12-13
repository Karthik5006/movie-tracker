"""Keep this project's public watch history in its own branch, never reset on error."""
import argparse
import base64
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BRANCH = "cinema-date-state"
FILE = "watch.sqlite3"


def api(method, path, data=None, missing=False):
    repo = os.environ["GITHUB_REPOSITORY"]
    request = Request(f"https://api.github.com/repos/{repo}/{path}", method=method,
                      headers={"Authorization": "Bearer "+os.environ["GH_TOKEN"],
                               "Accept": "application/vnd.github+json", "Content-Type": "application/json"},
                      data=None if data is None else json.dumps(data).encode())
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404 and missing:
            return None
        raise RuntimeError(f"History {method} failed (HTTP {error.code}); history was not reset") from None
    except (URLError, TimeoutError):
        raise RuntimeError("History connection failed; history was not reset") from None


def check(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("History database is damaged")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"scopes", "seen", "queue", "health"} <= tables:
            raise RuntimeError("History database schema is incomplete")


def restore(directory):
    directory.mkdir(parents=True, exist_ok=True)
    branch = api("GET", f"git/ref/heads/{BRANCH}", missing=True)
    revision = {"sha": None}
    if branch is not None:
        item = api("GET", f"contents/{FILE}?ref={BRANCH}")
        if item.get("encoding") != "base64" or not item.get("content") or not item.get("sha"):
            raise RuntimeError("History response is incomplete")
        target = directory / FILE
        target.write_bytes(base64.b64decode(item["content"]))
        check(target)
        revision["sha"] = item["sha"]
        print("Restored cinema date watch history")
    else:
        if (directory / FILE).exists():
            raise RuntimeError("Remote history missing but a local database exists")
        print("First run: initializing independent watch history")
    (directory / "revision.json").write_text(json.dumps(revision))


def save(directory):
    revision = json.loads((directory / "revision.json").read_text())
    target = directory / FILE
    if not target.exists():
        print("No history created; nothing to save")
        return
    check(target)
    raw = target.read_bytes()
    digest = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
    if digest == revision["sha"]:
        print("No change to delivery history.")
        return
    if api("GET", f"git/ref/heads/{BRANCH}", missing=True) is None:
        if revision["sha"]:
            raise RuntimeError("History branch disappeared; refusing to recreate it")
        api("POST", "git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": os.environ["GITHUB_SHA"]})
    data = {"branch": BRANCH, "message": "Save cinema date watch history [skip ci]",
            "content": base64.b64encode(raw).decode()}
    if revision["sha"]:
        data["sha"] = revision["sha"]
    api("PUT", f"contents/{FILE}", data)
    print("Saved cinema date watch history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["restore", "save"])
    args = parser.parse_args()
    {"restore": restore, "save": save}[args.command](Path(os.environ.get("STATE_DIR", "data")))
