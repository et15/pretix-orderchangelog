"""Tests for the initial-details snapshot, old values and the data shredder."""

import json

import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Order, Question
from pretix.base.signals import register_data_shredders

from pretix_orderchangelog.actions import NOTE_ACTION, SNAPSHOT_ACTION
from pretix_orderchangelog.formatting import (
    MODIFIED_ACTION,
    build_changelog,
    format_modified_entries,
)
from pretix_orderchangelog.shredder import OrderChangelogShredder

API_URL = "/api/v1/organizers/dummy/events/dummy/orders/"


@pytest.fixture
def api(env):
    """API token plus a text and a choice question for the ticket."""
    with scopes_disabled():
        team = env["organizer"].teams.create(name="api", all_event_permissions=True)
        team.limit_events.add(env["event"])
        token = team.tokens.create(name="test")
        diet = Question.objects.create(
            event=env["event"], question="Diet", type=Question.TYPE_STRING
        )
        size = Question.objects.create(
            event=env["event"], question="Size", type=Question.TYPE_CHOICE
        )
        xl = size.options.create(answer="XL")
        for q in (diet, size):
            q.items.add(env["ticket"])
    return {"token": token.token, "diet": diet, "size": size, "xl": xl}


def _place_order(client, env, api):
    payload = {
        "email": "new@example.org",
        "locale": "en",
        "sales_channel": "web",
        "force": True,
        "positions": [
            {
                "positionid": 1,
                "item": env["ticket"].pk,
                "price": "14.00",
                "attendee_name_parts": {"_scheme": "full", "full_name": "Max"},
                "answers": [
                    {"question": api["diet"].pk, "answer": "vegan", "options": []},
                    {
                        "question": api["size"].pk,
                        "answer": "XL",
                        "options": [api["xl"].pk],
                    },
                ],
            }
        ],
        "invoice_address": {
            "is_business": False,
            "name_parts": {"_scheme": "full", "full_name": "Max"},
            "city": "Kassel",
            "country": "DE",
        },
    }
    response = client.post(
        API_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Token {api['token']}",
    )
    assert response.status_code == 201, response.content
    with scopes_disabled():
        return Order.objects.get(code=response.json()["code"])


def _snapshots(order):
    with scopes_disabled():
        return list(order.all_logentries().filter(action_type=SNAPSHOT_ACTION))


@pytest.mark.django_db
def test_snapshot_recorded_on_order_creation(client, env, api):
    order = _place_order(client, env, api)
    (snapshot,) = _snapshots(order)
    data = snapshot.parsed_data
    with scopes_disabled():
        pos = order.positions.get()
    assert data["data"] == [
        {
            "position": pos.pk,
            "attendee_name_parts": {"_scheme": "full", "full_name": "Max"},
            f"question_{api['diet'].pk}": "vegan",
            f"question_{api['size'].pk}": {
                "type": "QuestionOption",
                "id": api["xl"].pk,
            },
        }
    ]
    assert data["invoice_data"]["city"] == "Kassel"
    assert data["invoice_data"]["country"] == "DE"
    assert snapshot.display() == "The initial order details have been recorded."


@pytest.mark.django_db
def test_no_snapshot_when_plugin_inactive(client, env, api):
    env["organizer"].plugins = ""
    env["organizer"].save()
    order = _place_order(client, env, api)
    assert _snapshots(order) == []


@pytest.mark.django_db
def test_failing_snapshot_does_not_break_order_creation(client, env, api, monkeypatch):
    def boom(order):
        raise RuntimeError("boom")

    monkeypatch.setattr("pretix_orderchangelog.snapshot.build_snapshot", boom)
    order = _place_order(client, env, api)
    assert _snapshots(order) == []


@pytest.mark.django_db
def test_initial_details_and_old_values_on_order_page(client, env, api):
    order = _place_order(client, env, api)
    with scopes_disabled():
        pos = order.positions.get()
    client.login(email="writer@example.org", password="writer")
    url = f"/control/event/dummy/dummy/orders/{order.code}/"
    response = client.post(
        url + "info",
        {
            f"{pos.pk}-attendee_name_parts_0": "Moritz",
            f"{pos.pk}-question_{api['diet'].pk}": "vegetarian",
            f"{pos.pk}-question_{api['size'].pk}": api["xl"].identifier,
            "is_business": "individual",
            "name_parts_0": "Max",
            "city": "Fulda",
            "country": "DE",
        },
    )
    assert response.status_code == 302

    with scopes_disabled():
        newest, initial = format_modified_entries(order)
        # real pretix flow must not produce false integrity warnings
        assert build_changelog(order).issues == []
    assert initial.initial
    assert [(c.label, c.value) for p in initial.positions for c in p.changes] == [
        ("Attendee name", "Max"),
        ("Diet", "vegan"),
        ("Size", "XL"),
    ]
    rows = {c.label: (c.old, c.value) for p in newest.positions for c in p.changes}
    assert rows["Attendee name"] == ("Max", "Moritz")
    assert rows["Diet"] == ("vegan", "vegetarian")
    assert {c.label: (c.old, c.value) for c in newest.invoice}["City"] == (
        "Kassel",
        "Fulda",
    )

    page = client.get(url).content.decode()
    assert "Initial details when the order was placed" in page
    assert "were not recorded" not in page


@pytest.mark.django_db
def test_order_without_snapshot_shows_hint(client, env):
    client.login(email="writer@example.org", password="writer")
    page = client.get("/control/event/dummy/dummy/orders/ABC32/").content.decode()
    assert "The initial order details were not recorded" in page


@pytest.mark.django_db
def test_old_value_from_earlier_change_and_invalidation(env):
    order, (pos1, _) = env["order"], env["positions"]
    name = {"_scheme": "full", "full_name": "A"}
    with scopes_disabled():
        order.log_action(
            MODIFIED_ACTION,
            {"data": [{"position": pos1.pk, "attendee_name_parts": name}]},
        )
        order.log_action(
            MODIFIED_ACTION,
            {
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": dict(name, full_name="B"),
                    }
                ]
            },
        )
        # customer edit without position: previous values become unknown
        order.log_action(MODIFIED_ACTION, {"data": [{"attendee_name_parts": name}]})
        order.log_action(
            MODIFIED_ACTION,
            {
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": dict(name, full_name="C"),
                    }
                ]
            },
        )
        fourth, third, second, first = format_modified_entries(order)

    def change(entry):
        (c,) = entry.positions[0].changes
        return c.old, c.value

    assert change(first) == (None, "A")
    assert change(second) == ("A", "B")
    assert change(third) == (None, "A")
    assert change(fourth) == (None, "C")


@pytest.mark.django_db
def test_shredder_exports_and_removes_snapshots_and_notes(client, env, api):
    order = _place_order(client, env, api)
    with scopes_disabled():
        order.log_action(
            NOTE_ACTION, {"note": "Called Max Mustermann"}, user=env["writer"]
        )
        shredder = OrderChangelogShredder(env["event"])
        ((name, mime, content),) = list(shredder.generate_files())
        shredder.shred_data()

    assert (name, mime) == ("order-changelog.json", "application/json")
    export = json.loads(content)[order.code]
    assert {e["action_type"] for e in export} == {SNAPSHOT_ACTION, NOTE_ACTION}
    assert "Max Mustermann" in content

    with scopes_disabled():
        snapshot = order.all_logentries().get(action_type=SNAPSHOT_ACTION)
        note = order.all_logentries().get(action_type=NOTE_ACTION)
        pos = order.positions.get()
    assert snapshot.shredded and note.shredded
    assert note.parsed_data == {"note": "█"}
    row = snapshot.parsed_data["data"][0]
    assert row["position"] == pos.pk
    assert row["attendee_name_parts"] == {"_scheme": "█", "full_name": "█"}
    assert "Max" not in snapshot.data and "Kassel" not in snapshot.data

    client.login(email="writer@example.org", password="writer")
    page = client.get(f"/control/event/dummy/dummy/orders/{order.code}/")
    assert page.status_code == 200


@pytest.mark.django_db
def test_shredder_registered_only_when_active(env):
    def registered():
        return [r for _, r in register_data_shredders.send(env["event"]) if r]

    assert OrderChangelogShredder in registered()
    env["organizer"].plugins = ""
    env["organizer"].save()
    env["event"].organizer.refresh_from_db()
    assert OrderChangelogShredder not in registered()
