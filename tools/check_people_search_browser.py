"""Run the People Search browser flow on an isolated mock CRM.

Requires Playwright for Python and Chromium. Run from the repository root with
python tools/check_people_search_browser.py.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[1]


def verify(page, base):
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/#leads")
    expect(page.locator("#people-controls details")).to_have_count(18)
    page.locator("#people-controls summary").first.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_label("Include job titles")).to_be_visible()
    page.get_by_label("Include job titles").fill("Marketing Director")
    page.get_by_label("Included titles match").select_option("EXACT")
    expect(page.locator("#people-result-status")).to_have_text("50 results")
    expect(page.locator("#people-result-rows tr")).to_have_count(50)
    page.reload()
    expect(page.locator("#people-result-status")).to_have_text("50 results")
    page.locator("#people-controls summary").first.click()
    expect(page.get_by_label("Include job titles")).to_have_value("Marketing Director")
    expect(page.get_by_label("Included titles match")).to_have_value("EXACT")
    page.get_by_role("checkbox", name="Select visible profiles").check()
    expect(page.locator("#people-result-count")).to_have_text("50 selected")
    page.get_by_role("button", name="Clear selection").click()
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_label("Search name").fill("Marketing fixtures")
    page.get_by_role("button", name="Save search").click()
    page.get_by_role("button", name="Back to search").click()
    page.get_by_role("button", name="Dental practice owners in Dallas").click()
    expect(page.locator("#people-result-status")).to_have_text("50 results")
    expect(page.get_by_text("Practice Owner", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Load", exact=True).click()
    page.get_by_role("button", name="Marketing fixtures", exact=True).click()
    expect(page.get_by_text("Marketing Director", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Add to lists", exact=True).click()
    expect(page.locator("#people-convert-estimate")).to_contain_text("50 credits for 25 profiles")
    page.get_by_text("Customize import", exact=True).click()
    page.locator("#people-convert-dialog").get_by_label("Name", exact=True).fill("People Finder fixtures")
    page.get_by_role("button", name="Email provider order").click()
    page.get_by_role("button", name="Down Primary directory").click()
    page.get_by_role("button", name="Save order").click()
    page.get_by_role("button", name="Start import").click()
    expect(page.locator("#people-jobs")).to_contain_text("profiles saved", timeout=12_000)
    page.locator("#people-jobs").get_by_role("link", name="View customer lists").click()
    expect(page.get_by_role("cell", name="People Finder fixtures")).to_be_visible()
    page.get_by_role("button", name="Enrich a list").click()
    page.locator("#people-enrich-list").select_option(label="People Finder fixtures")
    page.locator("#people-enrich-kind").select_option("technologies")
    page.get_by_role("button", name="Run enrichment").click()
    expect(page.locator("#people-enrich-status")).to_have_text("10 rows updated · 5 demo credits used")
    expect(page.locator("#people-enrich-history")).to_contain_text("Technologies")
    page.locator("#people-enrich-close").click()
    page.get_by_role("button", name="People Search settings").click()
    expect(page.locator("#people-metrics")).to_contain_text("Email hit rate")
    page.locator("#people-privacy-close").click()
    page.goto(base + "/#leads")
    page.get_by_role("link", name="Businesses", exact=True).click()
    expect(page.get_by_role("button", name="Find businesses")).to_be_visible()
    page.go_back()
    expect(page.get_by_role("heading", name="Build your next prospect list")).to_be_visible()
    page.set_viewport_size({"width": 320, "height": 820})
    page.get_by_role("button", name="Search people").click()
    expect(page.locator("#people-result-status")).to_have_text("250 results")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), "Mobile page overflowed"
    page.get_by_role("button", name="Add to lists", exact=True).click()
    expect(page.locator("#people-convert-dialog")).to_be_visible()
    assert page.locator("#people-convert-dialog").bounding_box()["width"] <= 320
    assert not errors, errors


def main():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as work, open(Path(work) / "server.log", "w+") as log:
        env = {**os.environ, "APP_MODE": "demo", "APP_DB": str(Path(work) / "demo.sqlite3"),
               "APP_PORT": str(port), "APP_HOST": "127.0.0.1", "PUBLIC_URL": base,
               "LEADFINDER_PROVIDER": "mock"}
        server = subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env, stdout=log, stderr=log)
        try:
            for _ in range(60):
                try:
                    with urlopen(base + "/health", timeout=.5) as response:
                        assert response.status == 200
                    break
                except URLError:
                    if server.poll() is not None:
                        raise RuntimeError("Demo server stopped")
                    time.sleep(.1)
            else:
                raise RuntimeError("Demo server did not start")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
                verify(browser.new_page(viewport={"width": 1280, "height": 880}), base)
                browser.close()
            print("People Search browser flow passed at desktop and mobile widths.")
        except Exception:
            log.seek(0)
            print(log.read(), file=sys.stderr)
            raise
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
