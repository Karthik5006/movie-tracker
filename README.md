# Hyderabad movie alerts

Telegram alerts come from two public listing providers.

- **BookMyShow** uses the Hyderabad movie pages for [Dune](https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET00491771) and [Avengers](https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706). The reader selects all offered formats for each language and reads the cinema cards embedded in each published date page, including those outside the visible part of the list. Each show carries its advertised format, language, cinema and any screen details. For a newly detected show, the tracker can also read the public accessibility seat grid. It never selects a seat or checks out.
- **District** provides Hyderabad cinema cards on the [Dune](https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV207332) and [Avengers](https://www.district.in/movies/avengers-doomsday-movie-tickets-in-hyderabad-MV176735) movie pages. The tracker follows the published date links for the page's selected language and format.

### Which cinemas are covered?

Check the annotations in **Actions → Movie title alerts**. A successful run can have partial coverage. On 13 December 2026, the development computer could read the citywide BookMyShow listings. The [GitHub-hosted runner](https://github.com/Karthik5006/movie-tracker/actions/runs/49060911580) received HTTP 403 from the city pages on both providers.

Scheduled runs and manual or external triggers with a blank `city_snapshot` read only the Allu and Prasads widgets on `cinemas.bookmyshow.com`. They skip city pages and seat maps. These widgets still provide direct BookMyShow booking links, but alerts show **Seats unverified**. A failed widget check cannot trigger an alert. A nonempty `city_snapshot` uses only the supplied city schedule and shares the same history and Telegram delivery steps.

### Manual citywide checks

Citywide checks run on demand. The hosted schedule never starts the collector. Run one of these commands from the checkout on a computer that can access both providers, with Python and Playwright installed and the GitHub CLI signed in with workflow access.

```sh
# Request read-only reports for the available city schedules
python city_watch.py --inspect-only

# Send one citywide scan to the regular new-show alert workflow
python city_watch.py
```

Both commands exit after one sweep. Keep the computer online until the uploads finish. For read-only results, open each collector run in Actions and download its **Hyderabad-showtimes** artifact. A city alert check after a gap of more than 45 minutes establishes a silent baseline. Run a second alert check within 45 minutes to detect additions. A read-only report leaves alert history unchanged.

The collector submits completed movie schedules to the same Actions workflow as compressed public listings. Only use a trusted computer with a trusted checkout. Treat workflow inputs as public. Telegram credentials and delivery history stay on GitHub. Snapshots expire after 30 minutes. A movie that exceeds the dispatch size limit or fails to load is reported by the collector.

## Alerts and history

GitHub requests widget checks every 15 minutes at minutes 7, 22, 37 and 52. GitHub may delay or omit runs. External triggers keep their own timing. Runs on the default branch serialize updates to the existing SQLite database in the `cinema-date-state` branch.

- Alerts cover additions detected in the current scan. Each movie has a separate starting schedule for the BookMyShow city pages, the BookMyShow widgets and District. The first complete check after upgrading or after a gap longer than 45 minutes records a fresh schedule silently. Partial reads cannot trigger a notification.
- Each future listing is remembered as soon as it is observed. The tracker compares the number of simultaneous performances for a movie, cinema and start time with the highest number already seen. A replacement ID, a label change, a show returning or seats reopening cannot by itself increase that count. A genuinely additional screening at an existing time can qualify. Cinema names are normalized across providers, but different spellings can still be treated as separate venues.
- Each scan with new additions can send a Telegram digest immediately. It groups times by format, language, movie, cinema, advertised screen and date. The workflow saves history before sending. Shows omitted for space or affected by failed Telegram delivery are never queued for a later alert. This favors avoiding old alerts over guaranteed delivery.
- The providers do not confirm when a show was first published. Alerts indicate when the tracker first observed the addition. A listing does not guarantee seats are available. Changes to seat availability alone never trigger alerts.
- The workflow uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from Actions secrets. The optional `WATCH_HEARTBEAT_URL` monitors workflow health. No GitHub issue or cinema-site notification is sent.

## Direct links and seats

Every linked time opens that performance’s BookMyShow or District seat layout. Widget URLs stay internal. A time without a verified session link cannot trigger a Telegram alert. District may require sign-in. A provider can change availability or expire a link after the check.

- BookMyShow checks up to four new sessions per scan with a 20-second budget. It counts seats explicitly marked Available across all rows in the accessibility view. Some fully booked rows and sections are absent, so there is no reliable occupancy percentage. If a complete count is unavailable, the message shows the best published price-class status or “Seats unverified”. Single sweeps use published class labels. Detailed seat-grid checks require consecutive scans in the same collector process. No repeating collector is scheduled.
- District supplies a count and capacity on its movie page. Both must agree with the sums across price categories. The collector reads the selected District schedule and its published dates. It does not enumerate every District filter combination.
- Confirmed sold-out, disabled or zero-availability screenings enter history silently. An unknown seat status can still appear in a new-show alert. No check reserves tickets. A count can change before Telegram delivers the message.

## Configuration and inspection

Edit `config.json` to change movies. Each title needs the provider’s public Hyderabad movie page under `movie_pages.BookMyShow` and `movie_pages.District`. An empty watchlist pauses the tracker.

For a read-only run select **Run workflow** on `main` and enable **Inspect without changing history or sending Telegram alerts**. Download **Hyderabad-showtimes** from that run's artifacts within two days. Open the HTML file to filter by format, screen details, language, source, title, venue or date. Regular scheduled runs store no report artifact.

## Local checks

Use Python 3.12 or newer. Set `CHROMIUM_PATH` if Chrome or Chromium is installed locally. Otherwise install Chromium with Playwright.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect --bookmyshow-widgets --snapshot /tmp/providers.json --report /tmp/Hyderabad-showtimes.html
```

Local inspection has no notification side effects. Omit `--bookmyshow-widgets` locally to try both city providers. The test branch checks the two live widgets on GitHub and replays listings into an in-memory database with a simulated Telegram sender. The browser step receives no Telegram credentials.
