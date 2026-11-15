# Cinema Date Watch

A standalone GitHub Actions project for the booking widgets on the **official Allu Cinemas and Prasads websites**.

## Current test

| Movie | Cinema | Target date (India time) |
| --- | --- | --- |
| Ramayana | Allu Cinemas, Kokapet | Tuesday, 17 November 2026 |
| Ramayana | Prasads Multiplex, Hyderabad | Friday, 20 November 2026 |

The live browser check on 14 November found Allu dates through Monday, 16 November, and Prasads dates through Thursday, 19 November. The two target dates were not offered then. This is a record of that check, not a guarantee of the current schedule.

The project is independent of `showtime-bell`. It does not import that project, use its history, or modify its workflow.

## Enable Telegram alerts

1. In this repository, open **Settings → Secrets and variables → Actions**, and add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Secrets from another repository are not copied automatically. Reuse your existing bot and chat to receive alerts in the same conversation. Keep secret values out of project files and issues.
2. Open **Actions → Cinema date watch → Run workflow**. Enable the optional delivery test if desired. The run summary shows each cinema's published dates and target-date status. The delivery test confirms Telegram only.

A push to `main` starts an initial check. Without Telegram secrets it runs an inspection only. Scheduled checks request a run every 30 minutes.

## Alerts

- When a target date first has a readable schedule, send an alert with matching Ramayana shows. If the date opens without Ramayana, send one date alert saying no matching shows are listed yet, and keep checking.
- Alert for additional matching showtimes added later. All languages and screen formats are included. The title matcher accepts `Ramayana (3D)(Hindi) - Hindi` but does not include a different title such as `Ramayana Returns`.
- A show listed on the first successful scan also triggers an alert. Existing shows are not silently discarded as a baseline for this test.
- Repeated scans do not repeat successful alerts. Failed Telegram deliveries stay queued and retry on a later verified scan. An abrupt crash after Telegram accepts a message but before its state is saved can produce a duplicate.
- A missing target date in a successfully loaded calendar is “not published.” A 403, timeout, broken widget or unrecognized schedule is **UNKNOWN**, never “no shows.” Each cinema is checked independently. After three consecutive incomplete checks of one cinema, send one coverage warning.
- Show listing detection does **not** verify available seats or that checkout will succeed. The widget exposes showtimes without accessible availability labels. Alerts link to the official cinema website so you can choose the date and book there.
- Each cinema stops making requests after its own target date passes in India. Once both dates pass, scheduled runs only check the configuration; disable the workflow if you no longer need it.

## How it checks

The browser opens `https://www.allucinemas.com/` and `https://prasadz.com/`, chooses **Cinemas** in their embedded booking widgets, chooses Hyderabad when requested, and reads the date dropdown and rendered movie/time groups. These official widgets are supplied by BookMyShow, so loading the official site still loads that third-party embed. The project does not visit the main BookMyShow or District listings.

The workflow uses an ordinary Chromium browser. There are no proxy subscriptions, WARP setup, relays, fingerprint changes, CAPTCHA solving, or checkout automation. If the widget blocks GitHub's connection, the run reports UNKNOWN and keeps prior history. Success in the browser used during development does not prove GitHub-runner access.

GitHub Actions requests a check every 30 minutes. GitHub may delay or skip scheduled runs. Public repository schedules can be disabled after 60 days without repository activity. This is not an instant-alert service.

Watch history is a public-listing SQLite database on the new repository's separate `cinema-date-state` branch. It contains no Telegram token, chat ID, browser cookies or other credentials. State API failures stop the scan instead of silently starting a new history. Keep one workflow writer and do not delete the state branch unless you intend to reset deduplication.

Without Telegram secrets the workflow runs a read-only inspection; it does not mark alerts as delivered or create history. A failed site produces a failed scan step and coverage details in the run summary. The other cinema can still be checked and its history saved.

## Change the test

Edit `config.json` on `main`:

```json
{
  "movie": "Ramayana",
  "dates": {
    "allu": "2026-11-17",
    "prasads": "2026-11-20"
  }
}
```

Use an exact movie title; parentheses for language or format are ignored by the matcher. Movie and date changes create independent alert histories. No screen or language filter is applied. For local runs, `MOVIE_TITLE`, `ALLU_DATE`, and `PRASADS_DATE` can override these settings.

## Local validation

```sh
python -m unittest discover -s tests -v
python -m pip install -r requirements.txt
python -m playwright install chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect
```

The first command tests date opening, movie additions, independent target dates, deduplication, restart/retry, expired watches, parser failures, coverage warnings and state persistence. The browser test uses local fixture responses to exercise both layouts and asynchronous show loading. `inspect` is the live, credential-free site-access check.

Use Python 3.12 or newer. On Linux, `python -m playwright install --with-deps chromium` installs browser libraries. The Action runs Chromium under Xvfb; on a local desktop set `BROWSER_HEADLESS=false` to see it. `CHROMIUM_PATH` can point to an existing Chromium installation.

## Email alerts when polling fails or stops

There are two different cases:

- A workflow starts and fails: GitHub can email you. Open https://github.com/settings/notifications, enable Email under System → Actions, and select Only notify for failed workflows. Ensure you are watching this repository.
- GitHub never starts a scheduled workflow: no job exists to fail. Use the optional independent Healthchecks.io monitor below. Another GitHub timer cannot reliably detect a failure of the same scheduler.

### Independent missing-run monitor

1. Create a free Hobbyist account at https://healthchecks.io/ using the email address where you want outage alerts.
2. Create a check named Movie tracker. Choose a Simple schedule: Period **30 minutes**, Grace Time **30 minutes**. Enable and verify its Email integration. This alerts after approximately **60 minutes without a successful completion**, rather than treating a small GitHub delay as an outage.
3. Copy the check's UUID-based ping URL, shaped like `https://hc-ping.com/<uuid>`. Add it as the repository Actions secret `WATCH_HEARTBEAT_URL`. Keep the real URL private; someone who has it can spoof health signals.
4. Run Cinema date watch manually. The last step must report that the independent monitor accepted the success signal, and the check should become Up.

The integration is inactive until you provide the secret and configure email in Healthchecks.io. Creating the code does not create an external account or enable email.

A success signal requires a successful movie scan, Telegram settings present, and saved history. A completed failed run signals failure; a run that never starts, times out before the final step, or fails its prerequisite tests is detected by the external monitor's missing-ping timer. These pings send no movie listings, Telegram token, chat ID, or workflow logs. During normal target-date expiry, successful lightweight workflow runs continue sending a success signal because idle expiry is expected. If you intentionally disable the workflow, pause the Healthchecks.io check too.

To test missing-run detection, temporarily pause the workflow for longer than the Period plus Grace Time, confirm the external email, then re-enable it and run a scan. Do not intentionally stop the movie tracker during a ticket-opening window. An alert tells you to investigate and run the workflow; it does not automatically restart GitHub.

The external monitor is a separate dependency and cannot guarantee email delivery. It improves detection of silent scheduler gaps; it does not make GitHub run checks on time.
