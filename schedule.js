// Playwright polls this function while the public booking page renders.
// Read visible labels rather than provider-specific generated CSS class names.
mode => {
    const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
    const label = el => el.innerText.trim().replace(/\s+/g, ' ');
    const nodes = [...document.querySelectorAll('a,button,li,span,div,time,[role=tab]')]
        .filter(el => el.textContent.length < 150 && visible(el));
    const clock = /\b\d{1,2}:[0-5]\d\s*[ap]m\b/i;
    const day = /^(?:(?:today|tomorrow|mon|tue|wed|thu|fri|sat|sun)\w*[, ]+)?\d{1,2}(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*(?:,? 20\d\d)?$|^(today|tomorrow|20\d\d-?\d\d-?\d\d)$/i;
    const encoded = /\b20\d\d-?\d\d-?\d\d\b/;
    const dates = [];
    const seen = new Set();
    for (const el of nodes) {
        const anchor = el.closest('a[href]');
        const href = anchor?.href || '';
        const value = [el.dataset.date, el.dataset.dateCode, el.getAttribute('aria-label'), label(el)]
            .find(value => value && day.test(value));
        if (!value) continue;
        const control = el.closest('button,a,[role=tab],[data-date],[data-date-code]') || el;
        if (control.matches('[disabled],[aria-disabled=true]')) continue;
        const id = encodeURIComponent(value);
        if (seen.has(control)) continue;
        seen.add(control);
        control.dataset.trackerDate = id;
        const selected = !!control.closest('[aria-selected=true],[aria-pressed=true],[aria-current=date],[aria-current=true],.active,.selected,[data-state=active]') ||
            !!(href.match(encoded) && href.match(encoded)[0] === location.href.match(encoded)?.[0]);
        dates.push({id, value, href, selected});
    }
    if (mode === 'entry') {
        if (dates.length && nodes.some(el => clock.test(label(el)))) return 'schedule';
        const book = nodes.find(el => /^(book tickets?|book now)$/i.test(label(el)));
        if (book) {
            (book.closest('a,button') || book).dataset.trackerBook = '1';
            return 'book';
        }
        if (nodes.some(el => /^(notify me|bookings? (?:not open|opening soon)|coming soon)$/i.test(label(el))))
            return 'upcoming';
        return dates.length ? 'schedule' : false;
    }
    if (mode === 'dates') return dates.length ? dates : false;

    const times = nodes.filter(el => clock.test(label(el)) &&
        ![...el.children].some(child => clock.test(child.textContent)));
    if (mode === 'beforeSwitch') {
        window.__previousSlots = dates.some(tab => tab.selected)
            ? times.map(el => ({el, text: label(el)})) : [];
        return true;
    }
    // Require confirmation of the selected date before associating times with it.
    const urlDate = location.href.match(encoded)?.[0].replaceAll('-', '');
    if (urlDate ? urlDate !== mode.iso.replaceAll('-', '') :
        !dates.some(tab => tab.selected && tab.value === mode.value)) return false;
    if (document.querySelector('[aria-busy=true]')) return false;
    const previous = window.__previousSlots;
    if (previous?.length && previous.length === times.length &&
        previous.every(({el, text}, i) => el === times[i] && label(el) === text)) return false;
    const names = [...document.querySelectorAll(
        'a[href*="/cinemas/"],a[href*="/cinema/"],a[href*="-cinema-"],[data-venue],h2,h3,h4,[class*="venue-name" i],[class*="cinema-name" i]'
    )].filter(el => visible(el) && label(el) && !clock.test(label(el)));
    // Some layouts render the cinema name as plain text inside a card.
    for (const el of nodes) {
        if (/^(allu cinemas?\b|prasad['’]?s?\b)/i.test(label(el)) && !clock.test(label(el)) &&
            !names.some(n => n.contains(el) || el.contains(n))) names.push(el);
    }
    const groups = [];
    for (const name of names) {
        let card = name.parentElement;
        while (card && card !== document.body) {
            if (names.some(other => card.contains(other) && !other.contains(name) && !name.contains(other))) break;
            const slots = times.filter(el => card.contains(el));
            if (slots.length) {
                groups.push({name: label(name), times: slots.map(label)});
                break;
            }
            card = card.parentElement;
        }
    }
    if (!groups.length) return false;
    // A date click can precede replacement of the previous day's DOM.
    const signature = JSON.stringify([mode.iso, groups]);
    if (window.__trackerSnapshot?.signature !== signature)
        window.__trackerSnapshot = {signature, since: performance.now()};
    return performance.now() - window.__trackerSnapshot.since >= 500 ? groups : false;
}
