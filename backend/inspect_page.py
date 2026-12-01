from playwright.sync_api import sync_playwright

URL = "https://www.larimit.com/assessment/"

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    page = b.new_page()
    page.goto(URL)
    page.wait_for_load_state("networkidle")

    html = page.evaluate("""() => {
        const els = [...document.querySelectorAll('*')]
            .filter(e => e.children.length === 0 && e.textContent.trim() === 'Runout');
        return els.map(e => e.parentElement.parentElement.outerHTML).join('\\n-----\\n');
    }""")
    print("=== AROUND 'Runout' ===")
    print(html[:3000] if html else "nothing found")

    radios = page.evaluate("""() => [...document.querySelectorAll('input')]
        .slice(0, 6).map(e => e.outerHTML)""")
    print("\\n=== FIRST INPUTS ===")
    print("\\n".join(radios) if radios else "no inputs found")
    b.close()