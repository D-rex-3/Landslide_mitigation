from pathlib import Path
import os
import re
import time

from playwright.sync_api import sync_playwright

from fields import LARIMIT_URL, AI_FIELDS, RAIN_FIELDS, FIXED_FIELDS

DEBUG_FILE = Path(__file__).resolve().parent.parent / "debug_page.html"

# Headings of the four priority sliders on LaRiMiT, keyed by the names the web page sends.
PRIORITY_HEADINGS = {
    "effectivity": "Importance of mitigation effectivity",
    "environment": "Importance of environmental considerations",
    "time": "Importance of construction time",
    "cost": "Importance of cost",
}

# JavaScript: find the first form control that comes AFTER the heading text in page order.
# Works even when the real <select> is hidden behind a styled dropdown (e.g. bootstrap-select),
# because it uses document order instead of on-screen visibility or position.
FIND_CONTROL_JS = """
(heading) => {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => ['SCRIPT', 'STYLE', 'NOSCRIPT', 'OPTION'].includes(n.parentElement?.tagName)
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT
  });
  let head = null, n;
  while ((n = walker.nextNode())) {
    if (n.textContent.includes(heading)) { head = n; break; }
  }
  if (!head) return null;

  const controls = [...document.querySelectorAll(
    'select, input:not([type=hidden]):not([type=submit]), textarea'
  )];
  const ctrl = controls.find(c => head.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING);
  if (!ctrl) return null;

  // Tag the control so Python can grab it with a simple selector.
  document.querySelectorAll('[data-larimit-target]').forEach(e => e.removeAttribute('data-larimit-target'));
  ctrl.setAttribute('data-larimit-target', '1');
  return {
    tag: ctrl.tagName.toLowerCase(),
    type: (ctrl.getAttribute('type') || '').toLowerCase(),
    options: ctrl.tagName === 'SELECT' ? [...ctrl.options].map(o => o.textContent.trim()) : []
  };
}
"""

# Refresh styled dropdown widgets after the hidden <select> changes (harmless if none exist).
REFRESH_JS = """
(el) => {
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  if (window.jQuery && window.jQuery.fn.selectpicker) { window.jQuery(el).selectpicker('refresh'); }
}
"""

# True once a table with a "Measure" column has at least one data row.
RESULTS_READY_JS = """
() => [...document.querySelectorAll('table')].some(
  t => /measure/i.test(t.textContent) && [...t.querySelectorAll('tbody tr')].some(tr => tr.querySelectorAll('td').length >= 3)
)
"""

# Read the rows of the results table (ID, Measure, Score).
READ_TABLE_JS = """
() => {
  const t = [...document.querySelectorAll('table')].find(t => /measure/i.test(t.textContent));
  if (!t) return [];
  return [...t.querySelectorAll('tbody tr')]
    .map(tr => [...tr.querySelectorAll('td')].map(td => td.textContent.trim()))
    .filter(cells => cells.length >= 3);
}
"""


def match_label(value: str, labels: list[str]) -> str | None:
    """Map a short answer ('Shallow', 'Not sure', 'Slow') to the exact option text on the page."""
    v = value.strip().lower()
    clean = [(lab, lab.strip().lower()) for lab in labels]
    for lab, low in clean:                      # 1. exact: "Slide" == "Slide"
        if low == v:
            return lab
    for lab, low in clean:                      # 2. prefix: "Shallow" -> "Shallow (0.5 to 3 m)"
        if low.startswith(v):
            return lab
    for lab, low in clean:                      # 3. suffix: "Not sure" -> "Not relevant/Not sure"
        if low.endswith(v):
            return lab
    return None


def set_field(page, heading: str, value) -> None:
    info = page.evaluate(FIND_CONTROL_JS, heading)
    if info is None:
        # No form control after the heading: fall back to clicking a visible button/label.
        click_option(page, heading, str(value))
        return

    ctrl = page.locator("[data-larimit-target='1']")

    if info["tag"] == "select":
        label = match_label(str(value), info["options"])
        if label is None:
            raise RuntimeError(
                f"'{value}' is not an option under '{heading}'. Options on the page: {info['options']}"
            )
        ctrl.select_option(label=label, force=True)
        ctrl.evaluate(REFRESH_JS)
        return

    if info["type"] in ("range", "number", "text", ""):
        # Priority fields (1-10): set the value directly and fire change events.
        ctrl.evaluate(
            "(el, v) => { el.value = v; }", str(value)
        )
        ctrl.evaluate(REFRESH_JS)
        return

    if info["type"] in ("radio", "checkbox"):
        click_option(page, heading, str(value))
        return

    raise RuntimeError(f"Unsupported control <{info['tag']} type='{info['type']}'> under '{heading}'")


def click_option(page, heading: str, option: str) -> None:
    """Fallback for button/radio-style options: click the visible text closest below the heading."""
    heads = [h for h in page.get_by_text(re.compile(re.escape(heading))).all() if h.is_visible()]
    if not heads:
        raise RuntimeError(f"Heading '{heading}' not found on the page")
    hy = heads[0].bounding_box()["y"]

    def nearest(candidates):
        best = None
        for c in candidates:
            if not c.is_visible():
                continue
            box = c.bounding_box()
            if box and box["y"] >= hy - 2:
                d = box["y"] - hy
                if best is None or d < best[0]:
                    best = (d, c)
        return best

    best = nearest(page.get_by_text(option, exact=True).all())
    if best is None:
        best = nearest(page.get_by_text(re.compile("^" + re.escape(option), re.I)).all())
    if best is None:
        raise RuntimeError(f"Could not find '{option}' under '{heading}'")
    best[1].scroll_into_view_if_needed()
    best[1].click(force=True)


def read_results(page) -> list[dict]:
    """Read the ranked table (all pages) and return [{'id', 'measure', 'score'}, ...]."""
    page.wait_for_function(RESULTS_READY_JS, timeout=60000)
    seen, rows = set(), []
    for _ in range(20):  # safety limit on the number of table pages
        for cells in page.evaluate(READ_TABLE_JS):
            key = (cells[0], cells[1])
            if key in seen:
                continue
            seen.add(key)
            try:
                score = float(cells[2])
            except ValueError:
                score = None
            rows.append({"id": cells[0], "measure": cells[1], "score": score})
        nxt = page.locator(".pagination li.page-next:not(.disabled) a, .pagination li.next:not(.disabled) a")
        if nxt.count() == 0 or not nxt.first.is_visible():
            break
        nxt.first.click()
        page.wait_for_timeout(400)
    return rows


def fill_larimit(values: dict, submit: bool = True, priorities: dict | None = None,
                 headless: bool | None = None) -> list[dict]:
    """Fill LaRiMiT, press Submit and return the ranked measures.

    Runs without a visible browser window unless the environment variable LARIMIT_HEADLESS=0.
    """
    if headless is None:
        headless = os.getenv("LARIMIT_HEADLESS", "1") != "0"
    all_fields = {**FIXED_FIELDS, **AI_FIELDS, **RAIN_FIELDS}
    # The whole run must finish within this time (seconds), so a slow or changed LaRiMiT page cannot hang a request forever.
    deadline = time.monotonic() + float(os.getenv("LARIMIT_TOTAL_TIMEOUT_S", "150"))

    def check_time():
        if time.monotonic() > deadline:
            raise TimeoutError("LaRiMiT did not finish in time")

    page = None
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, timeout=30000)
        page = browser.new_page()
        page.set_default_timeout(30000)               # each click / wait gives up after 30 s (Playwright's default, made explicit)
        page.set_default_navigation_timeout(45000)
        try:
            page.goto(LARIMIT_URL)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)   # "quiet network" never happens on pages that poll: carry on
            except Exception:
                pass
            page.wait_for_selector("select", state="attached", timeout=15000)

            for key, spec in all_fields.items():
                value = values.get(key)
                if value is None:
                    value = spec.get("value")
                if value is None or value == "":
                    continue
                check_time()
                set_field(page, spec["heading"], value)

            for key, heading in PRIORITY_HEADINGS.items():
                if priorities and priorities.get(key) is not None:
                    check_time()
                    set_field(page, heading, priorities[key])
            check_time()

            if not submit:
                if not headless:
                    page.pause()  # browser stays open so you can check before submitting
                return []

            page.locator("button:has-text('Submit'), input[type=submit]").first.click()
            page.wait_for_timeout(1000)
            # The results may open in the same tab or in a new one: use the newest tab.
            page = page.context.pages[-1]
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            return read_results(page)
        except Exception:
            try:
                DEBUG_FILE.write_text(page.content(), encoding="utf-8")
            except Exception:
                pass
            raise
        finally:
            browser.close()