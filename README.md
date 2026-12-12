# Hyderabad movie alerts

This GitHub Actions workflow checks **BookMyShow** and **District** directly for new showtimes of **Dune: Part Three** and **Avengers: Doomsday** at **Allu Cinemas, Kokapet** and **Prasads Multiplex, Hyderabad**. It uses public listings. It never opens a cinema homepage, selects seats or checks out.

## Get notifications

1. Enable **Issues** and **Actions** in this repository. Put the workflow on the default branch `main`. The built-in `GITHUB_TOKEN` needs `issues: write`. No personal token, Telegram, paid API, external monitor or database service is needed.
2. On the repository page choose **Watch → Custom → Issues** or **All Activity** before the first scan. Choose your GitHub notification channels in [notification settings](https://github.com/settings/notifications). Issue contents are public in a public repository.
3. To check live coverage, open **Actions → Movie title alerts → Run workflow** on `main`. Leave **Post new shows** unchecked for inspection. Check the run summary for both providers. A manual run with posting enabled uses the same delivery history and cooldown as scheduled scans.
4. When a matching future show first appears, GitHub Actions opens **New shows at Allu Cinemas and Prasads**. Subscribe to that issue to follow later comments. You can then stop watching other issues if desired. Keep the issue and its comments intact. Deleting them or editing out their hidden show identifiers can cause repeats.

The first digest includes all matching future showtimes already listed. Later digests include only new combinations of movie, cinema, date and start time in IST. Two platforms, languages or formats reporting the same slot count once. If both platforms list it in that scan, the entry links to both. A listing does not guarantee available seats.

## Timing and reliability

- GitHub requests scans at minutes 17 and 47 of each hour. A single job uses the standard Linux runner's installed Chrome. Standard hosted runners are free for public repositories. Private repositories have a minutes allowance.
- One scan can post at most one digest. The publisher reads the bot's issue and comment history and waits at least 30 minutes between posts. If a run arrives early, new shows remain eligible on the next scan if they are still listed and in the future. Unchanged scans are silent.
- A failed history read stops delivery. A failed or interrupted post is reconciled against GitHub on the next run. Concurrent scan jobs are serialized. The historical `cinema-date-state` branch is left untouched. Old Telegram deliveries do not count as GitHub notifications.
- GitHub may delay or drop scheduled runs, and can disable schedules after 60 days of inactivity in a public repository. A show that disappears between successful scans can be missed. Check **Actions** for the latest run and enable failed workflow notifications in GitHub if desired.
- Timeouts and temporary server errors get one limited navigation retry. A blocked page, unverifiable date or unreadable booking page is reported as **UNKNOWN**. Verified rows can still be published from a partial scan. If neither provider completes, the job fails. A missing link on a city index only means that the title was not found on the cards loaded that run. Sites can change their markup, restrict automated access or show a subset of their inventory.

## Sources and configuration

The tracker looks for matching movie links on [BookMyShow Hyderabad](https://in.bookmyshow.com/explore/movies-hyderabad) and [District Hyderabad](https://www.district.in/movies/hyderabad). It follows the public booking controls and reads identifiable dates and showtimes. It does not bypass login, rate limits or challenges. Check each provider's terms before running automated checks.

Edit `config.json` to change titles. An empty `movies` list pauses scans. You can supply known direct Hyderabad movie pages when a city index omits a title. The optional `movie_pages` object maps `BookMyShow` or `District` to a dictionary of exact configured title → public HTTPS movie URL. Use listing links without session or checkout information. Unspecified movies still use discovery.

## Local checks

Use Python 3.12 or newer. With a system Chrome or Chromium, set `CHROMIUM_PATH` to its executable instead of installing a browser.

```sh
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
RUN_BROWSER_TESTS=true python -m unittest discover -s tests -v
python watch.py inspect
```

The tests use synthetic pages and simulated GitHub writes. Inspection visits the live providers without publishing. Only the separate publisher step receives the Actions token.
