"""Render the immutable HTML in a fresh browser profile and export its displayed data."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ROUTES = {
    "system": [
        "cpu gpu ram temperature workstation health",
        "disk0 disk1 storage files",
        "processes",
        "startup",
        "services scheduled",
        "applications",
        "adapter speed latency network",
        "events",
    ],
    "edgpt": [
        "location ship credits fuel missionsCount lastSession condition commander",
        "loadout modules fleet cargo",
        "materials",
        "missions",
        "playtime balance visited sessions",
        "sources journal",
        "note0 note1",
    ],
}
FRAME = """
.desktop-canvas{padding:0!important}
.app-window{max-width:none!important;width:100%;height:100vh;display:flex;flex-direction:column}
.window-titlebar,.app-toolbar,.statusbar{flex-shrink:0}
.app-content{flex:1;min-height:0;overflow:auto;scrollbar-width:none}
"""
PROFILE = {
    "permissions": dict.fromkeys(
        [
            "systemRead",
            "systemWrite",
            "edRead",
            "edWrite",
            "screen",
            "files",
            "clipboard",
        ],
        False,
    ),
    "history": [],
    "jobs": [],
    "operations": [],
    "settings": {"startMinimized": False, "animations": False},
}


def main(dest, chrome=None):
    html = (ROOT / "docs/design/r1.4/Marvin_Control_Center.html").read_bytes()
    adapter = Path(__file__).with_name("observations.js").read_text(encoding="utf8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome)
        for width, height in [(1272, 890), (768, 650)]:
            size = f"{width}x{height}"
            out = dest / size / "html"
            out.mkdir(parents=True, exist_ok=True)
            context = browser.new_context(
                viewport=dict(width=width, height=height),
                device_scale_factor=1,
                locale="ru-RU",
            )
            context.add_init_script(
                "localStorage.setItem('marvin-prototype-v1', "
                + json.dumps(json.dumps(PROFILE))
                + ")"
            )
            page = context.new_page()
            page.route(
                "http://marvin.test/**",
                lambda r: r.fulfill(body=html, content_type="text/html"),
            )
            page.goto("http://marvin.test/")
            page.add_style_tag(content=FRAME)
            nav = page.locator(".main-nav button")
            data, measurements = {}, {}

            def save(route, anchor=None):
                page.locator("main").evaluate("el=>el.scrollTop=0")
                if anchor:
                    page.locator(anchor).first.evaluate(
                        "e=>{const main=e.closest('main');main.scrollTop=e.getBoundingClientRect().top-main.getBoundingClientRect().top-10}"
                    )
                page.wait_for_timeout(150)
                page.locator(".app-window").screenshot(path=str(out / (route + ".png")))
                measurements[route] = page.locator("main .card,main h1").evaluate_all(
                    "items=>items.filter(e=>!e.parentElement.closest('.card')).map(e=>({text:e.innerText.split('\\n')[0],rect:e.getBoundingClientRect().toJSON()}))"
                )

            for i, route in enumerate(["overview", "catalog", "tasks", "history"]):
                nav.nth(i).click()
                save(route)
                if route == "overview":
                    save("overview-disks", ".disk-panel")
            for i, route in enumerate(["system", "edgpt", "desktop"]):
                nav.nth(1).click()
                page.get_by_role("button", name="Открыть", exact=False).filter(
                    visible=True
                ).nth(i).click()
                if route == "desktop":
                    save(route)
                    data["desktop"] = {
                        "targets": page.locator(".module-window").evaluate_all(
                            "els=>els.map(el=>{const detail=el.querySelector('.module-window-details span').innerText;return {title:el.querySelector('strong').innerText,detail,application:detail.split(' · ')[0]}})"
                        )
                    }
                    fields = page.locator(".module-desktop-grid dd").all_text_contents()
                    if fields:
                        data["desktop"]["targets"][0].update(
                            pid=fields[1], sensitivity=fields[2]
                        )
                    continue
                sections = {}
                for idx, mapping in enumerate(ROUTES[route]):
                    page.locator("main .module-tabs").first.locator("button").nth(
                        idx
                    ).click()
                    name = f"{route}-{idx}"
                    save(name)
                    cards = page.locator("main .module-content .card").evaluate_all(
                        adapter
                    )
                    ids = mapping.split()
                    assert len(cards) == len(ids), (name, len(cards), ids)
                    sections.update(zip(ids, cards, strict=True))
                    if name == "system-1":
                        save("system-1-drives", ".module-disk")
                        save("system-1-storage", "section:has(> .module-storage-list)")
                        sections["analyses"] = {"C:": sections["storage"]}
                        page.locator(".module-disk").nth(1).click()
                        save("system-1-d")
                        save(
                            "system-1-d-storage", "section:has(> .module-storage-list)"
                        )
                        alternate = page.locator(
                            "main .module-content .card"
                        ).evaluate_all(adapter)
                        sections["analyses"]["D:"] = alternate[2]
                        page.locator(".module-disk").first.click()
                if route == "system":
                    sections["disks"] = {
                        "cards": [sections.pop(k)["drive"] for k in ("disk0", "disk1")]
                    }
                else:
                    sections["notebook"] = {
                        "cards": [sections.pop(k)["note"] for k in ("note0", "note1")]
                    }
                data[route] = sections
            nav.nth(4).click()
            for idx in range(5):
                page.locator(".settings-subnav button").nth(idx).click()
                save(f"settings-{idx}")
                if idx == 3:
                    data["storage"] = page.locator(".storage-line").evaluate_all(
                        "els=>els.map(e=>({label:e.firstElementChild.innerText,bytes:parseInt(e.lastElementChild.innerText,10)*1048576}))"
                    )
            nav.nth(0).click()
            scenarios = json.loads(
                Path(__file__).with_name("scenarios.json").read_text(encoding="utf8")
            )
            drive_surface = (
                Path(__file__).with_name("surfaces.js").read_text(encoding="utf8")
            )
            surfaces = {}
            for kind, selector in [
                ("answer", ".marvin-overlay"),
                ("plan", "[role=dialog]"),
                ("capture", "[role=dialog]"),
            ]:
                page.evaluate(
                    drive_surface,
                    dict(kind=kind, data=scenarios, width=490 if width > 1000 else 360),
                )
                box = page.locator(selector)
                box.wait_for()
                page.wait_for_timeout(200)
                box.screenshot(path=str(out / (kind + ".png")))
                surfaces[kind] = box.bounding_box()
            (out.parent / "surfaces.json").write_text(
                json.dumps(surfaces), encoding="utf8"
            )
            for filename, obj in [
                ("observations", data),
                ("html-geometry", measurements),
            ]:
                (out.parent / (filename + ".json")).write_text(
                    json.dumps(obj, ensure_ascii=False), encoding="utf8"
                )
            context.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    main(args.directory, args.chromium)
