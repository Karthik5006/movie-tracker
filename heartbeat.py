"""Optional independent monitoring. Never print the secret ping URL."""
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


class MonitorError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def result(status, active, ready, scan, saved):
    if status != "success":
        return "fail"
    if active == "false":
        return "success"  # Target dates have expired normally; the workflow is alive.
    if active == "true" and ready == "true" and scan == "success" and saved == "success":
        return "success"
    return "fail"


def endpoint(secret, outcome):
    parsed = urlsplit(secret.strip())
    try:
        valid = (parsed.scheme == "https" and parsed.netloc == "hc-ping.com"
                 and not parsed.query and not parsed.fragment)
        check = parsed.path.strip("/")
        valid = valid and str(UUID(check)) == check.lower()
    except ValueError:
        valid = False
    if not valid or outcome not in {"success", "fail"}:
        raise MonitorError("Use the UUID-based https://hc-ping.com/ ping URL in WATCH_HEARTBEAT_URL")
    return "https://hc-ping.com/"+check+("/fail" if outcome == "fail" else "")


def ping(secret, outcome, opener=None):
    request = Request(endpoint(secret, outcome), data=b"", method="POST")
    opener = opener or build_opener(NoRedirect()).open
    try:
        with opener(request, timeout=10) as response:
            if response.status != 200 or response.read(20).strip() != b"OK":
                raise MonitorError("Monitor did not acknowledge the heartbeat")
    except HTTPError as error:
        raise MonitorError(f"Monitor returned HTTP {error.code}") from None
    except (URLError, TimeoutError, OSError):
        raise MonitorError("Monitor connection failed; heartbeat was not confirmed") from None


def main():
    secret = os.environ.get("WATCH_HEARTBEAT_URL", "").strip()
    if not secret:
        print("Independent outage email is not configured: add WATCH_HEARTBEAT_URL to Actions secrets.")
        return 0
    outcome = result(*(os.environ.get(name, "") for name in (
        "WATCH_JOB_STATUS", "WATCH_ACTIVE", "WATCH_READY", "WATCH_SCAN", "WATCH_SAVED")))
    ping(secret, outcome)
    print(f"Independent monitor accepted the {outcome} signal.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (MonitorError, ValueError):
        print("::error::Heartbeat could not be confirmed. Check WATCH_HEARTBEAT_URL and monitor connectivity.")
        sys.exit(1)
