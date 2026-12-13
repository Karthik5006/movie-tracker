# Hyderabad movie alerts

Telegram alerts come from two public listing providers.

- **BookMyShow** serves the Allu Cinemas and Prasads schedules at `cinemas.bookmyshow.com`. Each widget identifies its venue through a domain parameter. The tracker opens the widget directly without opening either cinema website.
- **District** provides Hyderabad cinema cards on the [Dune](https://www.district.in/movies/dune-part-three-movie-tickets-in-hyderabad-MV207332) and [Avengers](https://www.district.in/movies/avengers-doomsday-movie-tickets-in-hyderabad-MV176735) movie pages. The tracker follows the published date links for the page's selected language and format. It reads each listed cinema and does not open seat maps or checkout.

The results cover the schedules visible to the runner. On 13 December 2026, District returned live shows in the development environment and HTTP 403 on a GitHub-hosted runner. Check the provider annotations in **Actions → Movie title alerts**. A provider marked **UNKNOWN** has incomplete coverage. Verified listings from the other provider remain eligible for alerts. No cinema homepage serves as a fallback.

## Alerts and history

GitHub requests a scan at minutes 17 and 47 of each hour. It may delay or omit runs. Runs on the default branch serialize updates to the existing SQLite database in the `cinema-date-state` branch.

- The first complete snapshot of each movie and provider creates a silent baseline. The old delivery queue stays intact and is never replayed.
- New future listings are grouped by format and language in a single Telegram message with provider links. Time, movie, venue, format and language distinguish listings. Exact matches across providers count once. Unknown labels remain unclassified. A format describes the advertised presentation and does not establish a physical screen number.
- At most one digest is sent per 30 minutes. Shows that exceed the message limit, arrive during the cooldown or fail delivery are eligible again if still listed on a later scan. A failure after Telegram accepts a message but before the history is saved can cause repeats.
- The workflow uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from Actions secrets. The optional `WATCH_HEARTBEAT_URL` monitors workflow health. No GitHub issue or cinema-site notification is sent.

## Configuration and inspection

Edit `config.json` to change movies. Each District title needs its public Hyderabad movie URL in `movie_pages.District`. An empty watchlist pauses the tracker.

For a read-only run select **Run workflow** on `main` and enable **Read the providers without changing history or sending Telegram alerts**. Download **Hyderabad-showtimes** from that run's artifacts within two days. Open the HTML file to filter by format, language, source, title, venue or date. Regular scheduled runs store no report artifact.

## Local checks

Use Python 3.12 or newer. Set `CHROMIUM_PATH` if Chrome or Chromium is installed locally. Otherwise install Chromium with Playwright.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect --report /tmp/Hyderabad-showtimes.html
```

Local inspection has no notification side effects. The test branch also checks live providers on GitHub and replays listings into an in-memory database with a simulated Telegram sender. The browser step receives no Telegram credentials.
