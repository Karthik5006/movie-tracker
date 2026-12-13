# Hyderabad movie alerts

Telegram alerts come from two public listing providers.

- **BookMyShow** uses the Hyderabad movie pages for [Dune](https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET00491771) and [Avengers](https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706). The reader selects all offered formats for each language and reads the cinema cards embedded in each published date page, including those outside the visible part of the list. Each show carries its advertised format, language, cinema and any screen details. The tracker never opens a seat map or checkout.
- **District** provides Hyderabad cinema cards on the [Dune](https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV207332) and [Avengers](https://www.district.in/movies/avengers-doomsday-movie-tickets-in-hyderabad-MV176735) movie pages. The tracker follows the published date links for the page's selected language and format.

### Which cinemas are covered?

Check the annotations in **Actions → Movie title alerts**. A successful run can have partial coverage. On 13 December 2026, the development computer could read the citywide BookMyShow listings. The [GitHub-hosted runner](https://github.com/Karthik5006/movie-tracker/actions/runs/49060911580) received HTTP 403 from the city pages on both providers.

When BookMyShow city results are incomplete, the hosted job also checks the Allu and Prasads widgets served directly by `cinemas.bookmyshow.com`. Each widget identifies its venue through a domain parameter. No cinema website is opened. An **UNKNOWN** result means the corresponding schedule could not be verified.

### Citywide BookMyShow checks on a second computer

If GitHub cannot read the city listings, the free collector can run on a computer that can open them. The computer needs Python and Playwright as described below, the GitHub CLI signed in with workflow access, and this repository checked out with its GitHub remote. The computer must stay awake and connected. Closing the process or suspending a cloud workspace interrupts city checks. GitHub-hosted checks continue independently.

```sh
python city_watch.py --inspect-only
python city_watch.py --repeat
```

The first command requests a read-only Actions report. The second scans every 30 minutes until stopped with Ctrl+C. Omit `--repeat` for one scan. The collector submits completed movie schedules to the same Actions workflow as compressed public listings. Only use a trusted computer with a trusted checkout. Treat workflow inputs as public. Telegram credentials and delivery history stay on GitHub. Snapshots expire after 30 minutes. A movie that exceeds the dispatch size limit or fails to load is reported by the collector.

## Alerts and history

GitHub requests a scan at minutes 17 and 47 of each hour. It may delay or omit runs. Runs on the default branch serialize updates to the existing SQLite database in the `cinema-date-state` branch.

- The first complete snapshot of each movie and provider creates a silent baseline. The BookMyShow city snapshot starts separately from the older two-cinema history. The old delivery queue stays intact and is never replayed.
- New future listings are grouped by format and language in a single Telegram message with provider links. BookMyShow session IDs distinguish simultaneous screens at the same cinema. Changes to a label alone do not trigger a new session alert. The two widgets lack session IDs, so the tracker matches overlapping shows by movie, cinema, time and language. Providers using different IDs or labels may report the same show separately. Unknown labels remain unclassified. A format describes the advertised presentation and does not establish a physical screen number.
- At most one digest is sent per 30 minutes. Shows that exceed the message limit, arrive during the cooldown or fail delivery are eligible again if still listed on a later scan. A failure after Telegram accepts a message but before the history is saved can cause repeats.
- The workflow uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from Actions secrets. The optional `WATCH_HEARTBEAT_URL` monitors workflow health. No GitHub issue or cinema-site notification is sent.

## Configuration and inspection

Edit `config.json` to change movies. Each title needs the provider’s public Hyderabad movie page under `movie_pages.BookMyShow` and `movie_pages.District`. An empty watchlist pauses the tracker.

For a read-only run select **Run workflow** on `main` and enable **Read the providers without changing history or sending Telegram alerts**. Download **Hyderabad-showtimes** from that run's artifacts within two days. Open the HTML file to filter by format, screen details, language, source, title, venue or date. Regular scheduled runs store no report artifact.

## Local checks

Use Python 3.12 or newer. Set `CHROMIUM_PATH` if Chrome or Chromium is installed locally. Otherwise install Chromium with Playwright.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect --report /tmp/Hyderabad-showtimes.html
```

Local inspection has no notification side effects. The test branch also checks live providers on GitHub and replays listings into an in-memory database with a simulated Telegram sender. The browser step receives no Telegram credentials.
