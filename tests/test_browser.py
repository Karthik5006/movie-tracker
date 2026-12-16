"""Exercise the entire widget reader against local responses, including async loading."""
import os
import json
import unittest
from datetime import date
from urllib.parse import urlsplit

from widget import SITES, scan_site, scan_watchlist


@unittest.skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "true", "Set RUN_BROWSER_TESTS=true after installing Chromium")
class BrowserTests(unittest.TestCase):
    def test_below_fold_widget_without_initial_options_and_paused_animation_frames(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            with p.chromium.launch(**options) as browser:
                for site in SITES.values():
                    class FixtureBrowser:
                        def new_context(inner, **kwargs):
                            context = browser.new_context(**kwargs)
                            def route(request):
                                if urlsplit(request.request.url).hostname != "cinemas.bookmyshow.com":
                                    html = f'<div style="height:1800px">Cinema homepage</div><iframe style="width:900px;height:700px" src="https://cinemas.bookmyshow.com/iframe?domain={site["domain"]}"></iframe>'
                                else:
                                    # Initially no useful options: Movies must not be a
                                    # prerequisite for switching to Cinemas. The label
                                    # owns the click; the small readonly input is covered.
                                    html = '''<input name="flow-type" readonly type="radio" checked>
                                    <span onclick="chooseCinema()"><input name="flow-type" readonly type="radio" style="pointer-events:none"><label>Cinemas</label></span>
                                    <div id="controls"><select name="movies"><option disabled value="disabled">Select Movies</option></select></div>
                                    <div id="groups"></div><script>
                                    function chooseCinema(){
                                      document.querySelectorAll('input[name="flow-type"]')[1].checked=true;
                                      document.querySelector('#controls').innerHTML=`'''
                                    if site["venue"] == "PRHN":
                                        html += '<select name="location"><option value="HYD">Hyderabad</option></select>'
                                    html += f'<select name="cinemas" onchange="loadDates()"><option disabled selected value="disabled">Select Cinemas</option><option value="{site["venue"]}">Cinema</option></select>'
                                    html += '''<select name="date" onchange="loadShows()"><option disabled value="disabled">Select Show Date</option></select>`;
                                    }
                                    function loadDates(){
                                      // Chromium can pause RAF in an offscreen iframe.
                                      // Timer polling must still see asynchronous DOM updates.
                                      window.requestAnimationFrame=()=>0;
                                      setTimeout(()=>{document.querySelector('select[name=date]').innerHTML=
                                      '<option disabled selected value="disabled">Select Show Date</option><option value="20261217">17 Dec</option><option value="20261218">18 Dec</option>';},150);
                                    }
                                    function loadShows(){
                                      const day=document.querySelector('select[name=date]').value;
                                      document.querySelector('#groups').innerHTML='';
                                      setTimeout(()=>{document.querySelector('#groups').innerHTML=`<div class="styles__ShowTimeList-sc-test">
                                      <div class="styles__VenueTitle-sc-test">${day==='20261217'?'Dune 3':'Avengers: Doomsday'} (3D) - English</div>
                                      <div class="styles__Pills-sc-test">08:00 PM</div></div>`;},150);
                                    }</script>'''
                                request.fulfill(status=200, content_type="text/html", body=html)
                            context.route("**/*", route)
                            return context
                    result = scan_watchlist(FixtureBrowser(), site, ["Dune: Part Three", "Avengers: Doomsday"], today=date(2026, 11, 18))
                    self.assertEqual(result["errors"], {})
                    self.assertEqual(len(result["days"][date(2026, 12, 17)]["Dune: Part Three"]["rows"]), 1)
                    self.assertEqual(result["days"][date(2026, 12, 17)]["Avengers: Doomsday"]["rows"], [])
                    self.assertEqual(len(result["days"][date(2026, 12, 18)]["Avengers: Doomsday"]["rows"]), 1)

    def test_both_official_site_layouts_and_new_date(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            browser = p.chromium.launch(**options)
            for venue, site in SITES.items():
                for published in (False, True):
                    with self.subTest(venue=venue, published=published):
                        class FixtureBrowser:
                            def new_context(inner, **kwargs):
                                context = browser.new_context(**kwargs)
                                def route(request):
                                    host = urlsplit(request.request.url).hostname
                                    if host != "cinemas.bookmyshow.com":
                                        html = f'<iframe src="https://cinemas.bookmyshow.com/iframe?domain={site["domain"]}"></iframe>'
                                    else:
                                        location = '<select name="location"><option value="HYD">Hyderabad</option></select>' if venue == "prasads" else ''
                                        html = '''<input name="flow-type" type="radio" style="display:none"><input name="flow-type" type="radio" style="display:none">
                                        <label onclick="window.clicks=(window.clicks||0)+1;if(window.clicks>1)document.querySelectorAll('input[name=flow-type]')[1].checked=true">Cinemas</label>'''+location+f'''
                                        <select name="cinemas"><option value="{site['venue']}">Cinema</option></select>
                                        <select name="date" onchange="loadShows()"><option value="20261116">Monday</option>'''+('<option value="20261117">Tuesday</option>' if published else '')+'''</select>
                                        <div id="groups"></div>
                                        <script>function loadShows(){document.querySelector('#groups').innerHTML='';setTimeout(()=>{
                                        document.querySelector('#groups').innerHTML=`<div class="styles__ShowTimeList-sc-123">
                                        <div class="styles__VenueTitle-sc-123">Ramayana (3D)(Hindi) - Hindi</div>
                                        <div id="pills" class="styles__ShowTimePills-sc-123"></div>
                                        </div>`;
                                        setTimeout(()=>{
                                        document.querySelector('#pills').innerHTML='<div class="styles__Pills-sc-123">12:25 PM</div><div class="styles__Pills-sc-123">07:25 PM</div>';
                                        },250);
                                        },100);}</script>'''
                                    request.fulfill(status=200, content_type="text/html", body=html)
                                context.route("**/*", route)
                                return context
                        result = scan_site(FixtureBrowser(), site, "Ramayana", date(2026, 11, 17))
                        self.assertEqual(result["listed"], published)
                        self.assertEqual(len(result["rows"]), 2 if published else 0)
                        if published:
                            self.assertTrue(result["rows"][0]["at"].endswith("+05:30"))
            # Close while Playwright's event loop is still running.
            browser.close()

    def test_all_published_dates_both_titles_and_partial_failure(self):
        from playwright.sync_api import sync_playwright
        schedule = {
            "20261116": ["Dune - English", "08:00 PM"],
            "20261117": ["Ramayana - Telugu", "11:00 PM"],
            "20261217": ["Dune: Part Three (IMAX 2D) - English", "07:00 PM"],
            "20261218": ["Avengers: Doomsday (3D) - English", "08:00 PM"],
            "20261219": ["Incomplete listing - English", "TBA"],
        }
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            with p.chromium.launch(**options) as browser:
                for site in SITES.values():
                    class FixtureBrowser:
                        def new_context(inner, **kwargs):
                            context = browser.new_context(**kwargs)
                            def route(request):
                                if urlsplit(request.request.url).hostname != "cinemas.bookmyshow.com":
                                    html = f'<iframe src="https://cinemas.bookmyshow.com/iframe?domain={site["domain"]}"></iframe>'
                                else:
                                    options_html = ''.join(f'<option value="{day}">{day}</option>' for day in schedule)
                                    html = '''<input name="flow-type" type="radio"><input name="flow-type" type="radio">
                                    <label onclick="document.querySelectorAll('input[name=flow-type]')[1].checked=true">Cinemas</label>'''
                                    if site["venue"] == "PRHN":
                                        html += '<select name="location"><option value="HYD">Hyderabad</option></select>'
                                    html += f'<select name="cinemas"><option value="{site["venue"]}">Cinema</option></select>'
                                    html += '<select name="date" onchange="loadShows()">'+options_html+'</select><div id="groups"></div>'
                                    html += '<script>const schedule='+json.dumps(schedule)+''';function loadShows(){
                                    const day=document.querySelector('select[name=date]').value;
                                    document.querySelector('#groups').innerHTML='';
                                    setTimeout(()=>{const [title,clock]=schedule[day];
                                    document.querySelector('#groups').innerHTML=`<div class="styles__ShowTimeList-sc-test">
                                    <div class="styles__VenueTitle-sc-test">${title}</div>
                                    <div class="styles__Pills-sc-test">${clock}</div></div>`;},100);}</script>'''
                                request.fulfill(status=200, content_type="text/html", body=html)
                            context.route("**/*", route)
                            return context
                    result = scan_watchlist(FixtureBrowser(), site, ["Dune", "Avengers"], today=date(2026, 11, 17))
                    self.assertNotIn(date(2026, 11, 16), result["days"])
                    self.assertEqual(result["days"][date(2026, 11, 17)]["Dune"]["rows"], [])
                    self.assertEqual(len(result["days"][date(2026, 12, 17)]["Dune"]["rows"]), 1)
                    self.assertEqual(len(result["days"][date(2026, 12, 18)]["Avengers"]["rows"]), 1)
                    self.assertIn(date(2026, 12, 19), result["errors"])


    def test_standalone_widgets_only_visit_bookmyshow(self):
        from playwright.sync_api import sync_playwright
        from widget import scan_direct_widgets, widget_url
        from github_alerts import group_shows
        from datetime import datetime
        from widget import IST
        urls = {widget_url(site): site["venue"] for site in SITES.values()}
        visited = []

        def respond(route):
            url = route.request.url
            visited.append(url)
            if url not in urls:
                return route.abort()
            route.fulfill(content_type="text/html", body=f"""
              <label>Cinemas</label>
              <select name="cinemas"><option value="{urls[url]}">Cinema</option></select>
              <select name="date"><option value="20261217">17 Dec</option></select>
              <div class="styles__ShowTimeList-test">
                <div class="styles__VenueTitle-test">Avengers: Doomsday - English</div>
                <div class="styles__Pills-test" onclick="window.open('https://in.bookmyshow.com/movies//seat-layout/ET789/{urls[url]}/348/20261217?utm_source=CINEMA')">08:00 PM</div>
              </div>""")

        with sync_playwright() as p, p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH")) as browser:
            class FixtureBrowser:
                def new_context(inner, **kwargs):
                    self.assertFalse(kwargs['ignore_https_errors'])
                    context = browser.new_context(**kwargs)
                    context.on("page", lambda page: page.route("**/*", respond))
                    return context

            rows, errors = scan_direct_widgets(FixtureBrowser(), ["Avengers: Doomsday"], date(2026, 12, 16))
        self.assertEqual(errors, [])
        self.assertEqual(visited, list(urls))
        self.assertEqual({(r["event"], r["session"]) for r in rows}, {("ET789", "348")})
        self.assertEqual({row["venue"] for row in rows}, {"allu", "prasads"})
        self.assertEqual(len(group_shows(rows, datetime(2026, 12, 16, tzinfo=IST))), 2)
