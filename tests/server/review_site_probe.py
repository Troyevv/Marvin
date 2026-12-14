"""Check the documented owner/signature origins in Chromium without contacting either host.

Run with a local Chromium and Python Playwright. Only the two HTML responses are
fixtures. Chromium computes the site relationship and applies its cookie policy.
"""

import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def main():
    docs = Path(__file__).resolve().parents[2] / "docs/integration/Marvin-Server"
    shell = (docs / "Linux-shell.md").read_text(encoding="utf-8")
    config, = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", shell, re.S)
               if '"owner"' in block]
    owner, sign = config["owner"], config["origin"]
    assert owner.startswith("https://") and sign.startswith("https://")
    assert urlsplit(owner).hostname != urlsplit(sign).hostname
    assert owner in (docs / "P2-home.md").read_text(encoding="utf-8")
    assert f'"review_origin":"{sign}"' in shell
    result = []

    def fixture(route):
        path = route.request.url
        if path == owner + "/":
            route.fulfill(content_type="text/html", body=f'<a href="{sign}/">Review</a>',
                          headers={"Set-Cookie": "__Host-test=yes; Path=/; Secure; HttpOnly; SameSite=Lax"})
        elif path == sign + "/":
            route.fulfill(content_type="text/html",
                          body=f'<form method="post" action="{owner}/decision"><button>Return</button></form>')
        elif path == owner + "/decision":
            headers = route.request.all_headers()
            result.append((route.request.method, headers.get("origin"),
                           headers.get("cookie") == "__Host-test=yes"))
            route.fulfill(content_type="text/html", body="Done")
        else:
            route.abort()

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=shutil.which("chromium") or shutil.which("google-chrome"))
        page = browser.new_page(service_workers="block")
        page.route("**/*", fixture)
        page.goto(owner + "/")
        page.get_by_text("Review").click()
        page.get_by_text("Return").click()
        page.get_by_text("Done").wait_for()
        browser.close()
    assert result == [("POST", sign, True)], result
    print("Different HTTPS origins, same-site POST, owner cookie present")


if __name__ == "__main__":
    main()
