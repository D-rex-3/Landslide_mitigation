"""Run once: log in to LaRiMiT in the window that opens, then press Enter here."""
from playwright.sync_api import sync_playwright
from fields import LARIMIT_URL
from larimit_filler import AUTH_FILE

with sync_playwright() as p:
    b = p.chromium.launch(headless=False)
    ctx = b.new_context()
    page = ctx.new_page()
    page.goto(LARIMIT_URL)
    input("Log in in the browser, then press Enter here... ")
    ctx.storage_state(path=str(AUTH_FILE))
    b.close()
print("Saved", AUTH_FILE)