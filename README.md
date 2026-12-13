# Hyderabad movie alerts

The scheduled GitHub Actions workflow reads public booking widgets directly on **cinemas.bookmyshow.com** for new showtimes of **Dune: Part Three** and **Avengers: Doomsday** at **Allu Cinemas, Kokapet** and **Prasads Multiplex, Hyderabad**. It uses public listings. It never opens a cinema homepage, selects seats or checks out.

## Get notifications

1. Enable **Issues** and **Actions** in this repository. Put the workflow on the default branch `main`. The built-in `GITHUB_TOKEN` needs `issues: write`. No personal token, Telegram, paid API, external monitor or database service is needed.
2. On the repository page choose **Watch → Custom → Issues** or **All Activity** before the first scan. Choose your GitHub notification channels in [notification settings](https://github.com/settings/notifications). Issue contents are public in a public repository.
3. To check live coverage, open **Actions → Movie title alerts → Run workflow** on `main`. Leave **Post new shows** unchecked for inspection. Check the run summary for both cinemas. A manual run with posting enabled uses the same delivery history and cooldown as scheduled scans.
4. When a matching future show first appears, GitHub Actions opens **New shows at Allu Cinemas and Prasads**. Subscribe to that issue to follow later comments. You can then stop watching other issues if desired. Keep the issue and its comments intact. Deleting them or editing out their hidden show identifiers can cause repeats.

The first digest includes all matching future showtimes already listed. Later digests group new shows by format and language. A movie at the same cinema, date and time in IST counts separately for each listed format and language combination. Repeated listings with the same labels count once. A listing does not guarantee available seats.

## Screen formats and languages

The tracker reads parenthesized labels and the final language suffix from BookMyShow's movie title. It removes a repeated language tag and keeps the original title in the JSON output. New labels appear in filters automatically. Missing labels appear as “Not listed”. A provider label describes the advertised presentation and does not establish a physical screen number. Changes to a label can make a previously seen show appear new.

On manual runs and test branch pushes, download **Hyderabad-showtimes** from the run's artifacts within two days. Extract the HTML file and open it in a browser to filter by format, language, film, cinema or date. The report shows upcoming listings at the time of the scan. Scheduled scans do not store artifacts.

## Timing and reliability

- GitHub requests scans at minutes 17 and 47 of each hour. A single job uses the standard Linux runner's installed Chrome. Standard hosted runners are free for public repositories. Private repositories have a minutes allowance.
- One scan can post at most one digest. The publisher reads the bot's issue and comment history and waits at least 30 minutes between posts. If a run arrives early, new shows remain eligible on the next scan if they are still listed and in the future. Unchanged scans are silent.
- A failed history read stops delivery. A failed or interrupted post is reconciled against GitHub on the next run. Concurrent scan jobs are serialized. The historical `cinema-date-state` branch is left untouched. Old Telegram deliveries do not count as GitHub notifications.
- GitHub may delay or drop scheduled runs, and can disable schedules after 60 days of inactivity in a public repository. A show that disappears between successful scans can be missed. Check **Actions** for the latest run and enable failed workflow notifications in GitHub if desired.
- A navigation timeout gets one retry. A blocked page, unverifiable date or unreadable booking page is reported as **UNKNOWN**. Verified rows can still be published from a partial scan. If a widget or a date cannot be verified, the job reports a failure even if some listings were found. Sites can change their markup, restrict automated access or show a subset of their inventory.

## Sources and configuration

The scheduled command uses `--bookmyshow-widgets`. It opens the [Allu widget](https://cinemas.bookmyshow.com/iframe?domain=www.allucinemas.com) and [Prasads widget](https://cinemas.bookmyshow.com/iframe?domain=www.prasadz.com) directly on BookMyShow. It selects each venue and checks each enabled current or future date once for all tracked movies. The domain query parameter identifies the published widget. No cinema homepage is needed.

The experimental city index readers for BookMyShow and District returned HTTP 403 from GitHub Actions and are excluded from scheduled scans. District-only inventory is outside the verified coverage. The tracker reads public schedule controls. It does not bypass login, rate limits or challenges. Check each provider's terms before running automated checks.

Edit `config.json` to change titles. An empty `movies` list pauses scans. For the experimental city index readers only, omit the widget flag and optionally supply known direct Hyderabad movie pages. The optional `movie_pages` object maps `BookMyShow` or `District` to a dictionary of exact configured title → public HTTPS movie URL. Use listing links without session or checkout information. Unspecified movies still use discovery.

## Local checks

Use Python 3.12 or newer. With a system Chrome or Chromium, set `CHROMIUM_PATH` to its executable instead of installing a browser.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect --bookmyshow-widgets --report showtimes-snapshot.html
```

The tests use synthetic pages and simulated GitHub writes. The test branch also reads live BookMyShow schedules and simulates delivery against an in-memory issue. Inspection never posts an alert. Only the separate publisher step receives the Actions token.
