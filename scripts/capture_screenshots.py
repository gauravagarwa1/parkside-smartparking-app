from pathlib import Path
from playwright.sync_api import sync_playwright

OUTPUT = Path("docs/screenshots")
OUTPUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
    page.goto("http://127.0.0.1:5000/", wait_until="networkidle", timeout=120000)
    page.wait_for_timeout(1200)
    page.screenshot(path=str(OUTPUT / "01-driver-parking-view.png"), full_page=True)

    page.get_by_role("button", name="Admin").click()
    page.wait_for_timeout(400)
    page.screenshot(path=str(OUTPUT / "02-admin-sign-in.png"), full_page=True)
    browser.close()

print("Captured the actual driver view and administrator sign-in panel.")
