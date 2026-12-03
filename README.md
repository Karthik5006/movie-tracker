# Movie Title Alerts

Telegram alerts for **Dune: Part Three (Dune 3)** and **Avengers: Doomsday** at **Allu Cinemas, Kokapet** and **Prasads Multiplex, Hyderabad**.

## What is tracked

The tracker reads every enabled, current or future date published in the booking widgets on the cinemas' official websites. There is no configured date limit and no November/December cutoff. It checks all languages and formats.

Matching ignores case, punctuation, and language/format suffixes. Dune 3 also accepts `Dune: Part Three`, `Dune Part 3` and `Dune Part III`. Avengers: Doomsday accepts the title with or without its colon. Dune Part Two, Avengers Endgame, Secret Wars, and other movies are excluded. All languages and formats of the two requested films are included.

A new matching date/time/title at either cinema sends a Telegram alert with the listing and official cinema link. Matching future shows already listed on the first scan also alert. Each successful alert is remembered, so unchanged shows are not repeatedly sent. Dates containing no matching movie remain silent. A failure after Telegram accepts a message but before history is saved can still cause a repeat.

The earlier Ramayana test is finished. Its stored delivery history is retained, but it is no longer monitored. Telegram commands such as /track are not implemented; edit config.json to change the watchlist.

## Configuration

```json
{
  "movies": ["Dune: Part Three", "Avengers: Doomsday"]
}
```

Use an empty movies list to pause the movie scans. The list supports up to 20 entries. MOVIE_TITLE can override it with one title for a local run.

## GitHub Actions and Telegram

The **Movie title alerts** workflow requests checks every 30 minutes. GitHub may delay or omit scheduled runs; this repository has already experienced multi-hour gaps. The schedule is not a guaranteed 30-minute timer.

Keep TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in this repository's **Settings → Secrets and variables → Actions → Repository secrets**. Missing secrets cause read-only inspection, with no alert history written. For a delivery test, run the separate **Telegram notification test** workflow, or run Movie title alerts manually with its delivery-test option enabled.

Without credentials locally, use `python watch.py inspect` for a read-only live check.

## Coverage and persistence

The browser opens https://www.allucinemas.com/ and https://prasadz.com/, chooses Cinemas, and reads their embedded BookMyShow widgets. It does not use District or the main BookMyShow listing pages. There is no proxy, relay, CAPTCHA solver, seat selection or checkout.

Each cinema/date is read once per scan for all watchlist titles. A bad date read is UNKNOWN and does not erase the previous observations; the other dates and cinema can still produce alerts. A run with at least one complete cinema check finishes with a partial-coverage warning if another cinema fails. If no cinema completes, the run fails. A showtime listing does not confirm seat availability. Future shows only are eligible for notification.

A SQLite database on the separate cinema-date-state branch retains sent events and queued delivery retries. It contains public show listings and monitor state, not Telegram tokens, chat IDs or browser cookies. State restore errors stop the scan rather than reset history. One workflow writer prevents concurrent state changes.

## Email when polling fails or stops

A failed run can trigger GitHub's email notifications: enable Email and Only notify for failed workflows under https://github.com/settings/notifications, and ensure you watch this repository.

A scheduled run that never starts cannot fail a test. Optional independent Healthchecks.io monitoring detects this case:

1. Create a free Hobbyist account at https://healthchecks.io/ using your desired notification email.
2. Create a check with a Simple schedule: **Period 30 minutes**, **Grace Time 30 minutes**, and enable its verified Email integration.
3. Add its UUID-based `https://hc-ping.com/<uuid>` URL as the Actions secret WATCH_HEARTBEAT_URL. Keep the real URL private.
4. Run Movie title alerts and confirm the final step reports an accepted success signal and the external check is Up.

This integration is inactive until the secret and external email check are configured. About 60 minutes without a successful check produces an overdue alert. A completed failed scan sends a failure signal. Success requires at least one complete cinema scan, Telegram settings present, and durable history saved. An empty watchlist is an intentional pause: successful lightweight runs still report success. Pause the external check if you disable the workflow entirely.

The external monitor receives only an empty health signal, not movie listings, tokens or logs. An outage email tells you to investigate and manually run the workflow; it does not restart GitHub. External email monitoring cannot guarantee delivery or repair scheduler delays.

## Validation

Use Python 3.12 or newer:

```sh
python -m unittest discover -s tests -v
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect
```

Tests cover the requested titles and aliases, all published dates, multiple movies, unrelated dates staying silent, new-show alerts, deduplication after narrowing the watchlist, retry after restart, incomplete date reads, state persistence and optional monitoring. Browser fixtures include delayed showtime rendering, a bad date alongside valid dates, controls below the fold, an initially empty movie selector, and paused animation-frame callbacks. The Action runs live Chromium under Xvfb.

