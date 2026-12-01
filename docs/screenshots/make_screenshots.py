"""Regenerate the README screenshots with demo data.

Sets up a throwaway pretix instance (SQLite, debug mode) in a temporary
directory, creates demo data, places an order through the REST API (so the
plugin records the initial details) and changes it through pretix' real
"Change details" page in a browser. Then it takes the screenshots.

Usage (from the repository root, after ``uv sync --group test``)::

    uv run --with playwright python docs/screenshots/make_screenshots.py

Needs a Chromium for Playwright (``uv run --with playwright playwright install
chromium``) or the path to one in ``CHROMIUM_EXECUTABLE``. All names and
addresses are made up.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("DEMO_PORT", "8765"))
BASE = f"http://localhost:{PORT}"
ORGANIZER, EVENT = "demo", "camp26"
EMAIL, PASSWORD = "admin@example.org", "demo-password-123"


def write_config(root: Path) -> Path:
    (root / "data").mkdir()
    cfg = root / "pretix.cfg"
    cfg.write_text(
        f"""[pretix]
instance_name=pretix demo
url={BASE}
datadir={root / "data"}
currency=EUR

[django]
debug=on

[locale]
default=en
timezone=Europe/Berlin
"""
    )
    return cfg


def seed() -> str:
    """Create organizer, event, questions, team and user; return an API token."""
    import django

    django.setup()
    from django.utils.timezone import now
    from django_scopes import scopes_disabled
    from pretix.base.models import Event, Item, Organizer, Question, Quota, User

    with scopes_disabled():
        User.objects.create_user(EMAIL, PASSWORD, fullname="Alex Admin")
        organizer = Organizer.objects.create(
            name="Demo Club", slug=ORGANIZER, plugins="pretix_orderchangelog"
        )
        event = Event.objects.create(
            organizer=organizer,
            name="Summer Camp 2026",
            slug=EVENT,
            currency="EUR",
            date_from=now().replace(month=7, day=20, hour=10, minute=0),
            plugins="pretix.plugins.banktransfer",
        )
        settings = event.settings
        settings.name_scheme = "given_family"
        settings.attendee_names_asked = True
        settings.attendee_company_asked = True
        settings.invoice_address_asked = True
        settings.timezone = "Europe/Berlin"
        ticket = Item.objects.create(
            event=event,
            name="Camp ticket",
            default_price=Decimal("249.00"),
            admission=True,
            personalized=True,
        )
        Quota.objects.create(event=event, name="Camp", size=100).items.add(ticket)
        questions = {
            "member": Question.objects.create(
                event=event,
                question="Membership number",
                type=Question.TYPE_NUMBER,
                position=0,
            ),
            "diet": Question.objects.create(
                event=event,
                question="Dietary requirements",
                type=Question.TYPE_STRING,
                position=1,
            ),
            "shirt": Question.objects.create(
                event=event,
                question="T-shirt size",
                type=Question.TYPE_CHOICE,
                position=2,
            ),
        }
        for size in ("S", "M", "L"):
            questions["shirt"].options.create(answer=size)
        for q in questions.values():
            q.items.add(ticket)

        user = User.objects.get(email=EMAIL)
        team = organizer.teams.create(
            name="Admins",
            all_events=True,
            all_event_permissions=True,
            all_organizer_permissions=True,
        )
        team.members.add(user)
        token = team.tokens.create(name="Demo import").token
        ids = {k: q.pk for k, q in questions.items()}
        ids["M"] = questions["shirt"].options.get(answer="M").pk
        ids["L"] = questions["shirt"].options.get(answer="L").pk
        ids["item"] = ticket.pk
    return token, ids


def api(path, token, payload):
    request = urllib.request.Request(
        f"{BASE}/api/v1/organizers/{ORGANIZER}/events/{EVENT}/{path}",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def place_order(token, ids):
    def name(given, family):
        return {"_scheme": "given_family", "given_name": given, "family_name": family}

    def position(n, given, family, member, diet, shirt):
        return {
            "positionid": n,
            "item": ids["item"],
            "price": "249.00",
            "attendee_name_parts": name(given, family),
            "answers": [
                {"question": ids["member"], "answer": member, "options": []},
                {"question": ids["diet"], "answer": diet, "options": []},
                {"question": ids["shirt"], "answer": shirt, "options": [ids[shirt]]},
            ],
        }

    order = api(
        "orders/",
        token,
        {
            "email": "family.mustermann@example.org",
            "locale": "en",
            "sales_channel": "web",
            "force": True,
            "positions": [
                position(1, "Max", "Mustermann", "100234", "vegetarian", "M"),
                position(2, "Erika", "Musterfrau", "100235", "none", "M"),
            ],
            "invoice_address": {
                "is_business": False,
                "name_parts": name("Maria", "Mustermann"),
                "street": "Musterweg 1",
                "zipcode": "12345",
                "city": "Musterstadt",
                "country": "DE",
            },
        },
    )
    return order["code"], [p["id"] for p in order["positions"]]


def wait_for_server(process):
    for _ in range(120):
        if process.poll() is not None:
            sys.exit("pretix server stopped unexpectedly")
        try:
            urllib.request.urlopen(f"{BASE}/control/login", timeout=2)
            return
        except OSError:
            time.sleep(1)
    sys.exit("pretix server did not start")


def browse(code, positions):
    from playwright.sync_api import sync_playwright

    order_url = f"{BASE}/control/event/{ORGANIZER}/{EVENT}/orders/{code}/"
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None
        )
        page = browser.new_page(
            viewport={"width": 1400, "height": 1000}, device_scale_factor=2
        )
        page.goto(f"{BASE}/control/login")
        page.fill("input[name=email]", EMAIL)
        page.fill("input[name=password]", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")

        def change_details(values):
            page.goto(order_url + "info")
            for field, value in values.items():
                selector = f"[name='{field}']"
                if page.locator(selector).evaluate("e => e.tagName") == "SELECT":
                    page.select_option(selector, label=value)
                else:
                    page.fill(selector, value)
            page.click("button.btn-save")
            page.wait_for_load_state("networkidle")

        def add_note(text, refers_to_index=None):
            page.goto(order_url)
            page.locator("summary:has-text('Detail changes')").click()
            page.fill("textarea[name=note]", text)
            if refers_to_index is not None:
                page.select_option("select[name=refers_to]", index=refers_to_index)
            page.click("button:has-text('Add note to order history')")
            page.wait_for_load_state("networkidle")

        first, second = positions
        change_details(
            {
                f"{second}-attendee_name_parts_1": "Mustermann",
                f"{second}-question_{IDS['shirt']}": "L",
            }
        )
        add_note("Name changed after marriage, confirmed by phone.", refers_to_index=1)
        change_details(
            {
                f"{first}-question_{IDS['diet']}": "vegan",
                "city": "Neustadt",
                "street": "Beispielallee 7",
            }
        )
        add_note("Parents asked for a single room, forwarded to the camp team.")

        # 1) Panel expanded
        page.goto(order_url)
        page.locator("summary:has-text('Detail changes')").click()
        panel = page.locator("details.panel:has(summary:has-text('Detail changes'))")
        panel.screenshot(path=str(HERE / "panel.png"))

        # 2) Panel collapsed, in the context of the order page
        page.goto(order_url)
        panel = page.locator("details.panel:has(summary:has-text('Detail changes'))")
        panel.scroll_into_view_if_needed()
        box = page.evaluate(
            """() => {
                const r = [...document.querySelectorAll('details.panel')]
                    .find(d => d.textContent.includes('Detail changes'))
                    .getBoundingClientRect();
                return {x: r.x + window.scrollX, y: r.y + window.scrollY,
                        width: r.width, height: r.height};
            }"""
        )
        page.screenshot(
            path=str(HERE / "order-page.png"),
            full_page=True,
            clip={
                "x": max(box["x"] - 30, 0),
                "y": max(box["y"] - 120, 0),
                "width": box["width"] + 60,
                "height": box["height"] + 250,
            },
        )

        # 3) pretix' own order history with the notes
        history = page.locator(".panel:has(h3:has-text('Order history'))")
        history.screenshot(path=str(HERE / "order-history.png"))
        browser.close()


def shrink(paths):
    """Quantize to 256 colors to keep the PNGs small."""
    from PIL import Image

    for path in paths:
        image = Image.open(path).convert("RGB")
        image.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
            path, optimize=True
        )


IDS = {}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = write_config(Path(tmp))
        env = {
            **os.environ,
            "PRETIX_CONFIG_FILE": str(cfg),
            "DJANGO_SETTINGS_MODULE": "pretix.settings",
        }
        os.environ.update(env)
        subprocess.run(
            [sys.executable, "-m", "pretix", "migrate", "-v0"], check=True, env=env
        )
        token, ids = seed()
        IDS.update(ids)
        server = subprocess.Popen(
            [sys.executable, "-m", "pretix", "runserver", "--noreload", str(PORT)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for_server(server)
            code, positions = place_order(token, ids)
            browse(code, positions)
        finally:
            server.terminate()
            server.wait()
    shrink([HERE / "panel.png", HERE / "order-page.png", HERE / "order-history.png"])
    print("Screenshots written to", HERE)


if __name__ == "__main__":
    main()
