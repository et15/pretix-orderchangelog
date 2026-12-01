"""Tests for the old/new value integrity safeguards."""

import json

import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Order, Question

from pretix_orderchangelog.actions import SNAPSHOT_ACTION
from pretix_orderchangelog.formatting import (
    MODIFIED_ACTION,
    ValueFormatter,
    build_changelog,
)

API_URL = "/api/v1/organizers/dummy/events/dummy/orders/"


@pytest.fixture
def number_question(env):
    with scopes_disabled():
        q = Question.objects.create(
            event=env["event"], question="JL-Nummer", type=Question.TYPE_NUMBER
        )
        q.items.add(env["ticket"])
    return q


def _api_order(client, env, answers):
    with scopes_disabled():
        team = env["organizer"].teams.create(name="api", all_event_permissions=True)
        team.limit_events.add(env["event"])
        token = team.tokens.create(name="test").token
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
                "answers": answers,
            }
        ],
    }
    response = client.post(
        API_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Token {token}",
    )
    assert response.status_code == 201, response.content
    with scopes_disabled():
        return Order.objects.get(code=response.json()["code"])


def _changes(entry):
    return {c.label: c for p in entry.positions for c in p.changes}


@pytest.mark.django_db
def test_number_question_resaved_unchanged_is_hidden(client, env, number_question):
    """pretix logs number questions on every save (string vs. Decimal)."""
    order = _api_order(
        client,
        env,
        [{"question": number_question.pk, "answer": "12345", "options": []}],
    )
    with scopes_disabled():
        pos = order.positions.get()
    client.login(email="writer@example.org", password="writer")
    url = f"/control/event/dummy/dummy/orders/{order.code}/"
    response = client.post(
        url + "info",
        {
            f"{pos.pk}-attendee_name_parts_0": "Moritz",
            f"{pos.pk}-question_{number_question.pk}": "12345",
        },
    )
    assert response.status_code == 302

    with scopes_disabled():
        changelog = build_changelog(order)
    newest = changelog.entries[0]
    assert set(_changes(newest)) == {"Attendee name"}  # JL-Nummer hidden
    assert changelog.issues == []

    page = client.get(url).content.decode()
    panel = page[page.index("Detail changes") : page.index("</details>")]
    assert panel.count("JL-Nummer") == 1  # only in the initial details
    assert "inconsistenc" not in panel


@pytest.mark.django_db
def test_change_outside_log_is_reported_inline(client, env):
    order, (pos1, _) = env["order"], env["positions"]
    with scopes_disabled():
        order.log_action(
            SNAPSHOT_ACTION,
            {
                "invoice_data": {},
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": {"_scheme": "full", "full_name": "Max"},
                    }
                ],
            },
        )
        pos1.attendee_name_parts = {"_scheme": "full", "full_name": "Hacker"}
        pos1.company = "ACME"  # empty at placement, never logged
        pos1.save()
        changelog = build_changelog(order)

    labels = {(i.label, i.logged, i.current) for i in changelog.issues}
    assert labels == {
        ("Position #1 – Attendee name", "Max", "Hacker"),
        ("Position #1 – Company", None, "ACME"),
    }
    (initial,) = changelog.entries
    assert _changes(initial)["Attendee name"].current == "Hacker"

    client.login(email="writer@example.org", password="writer")
    page = client.get("/control/event/dummy/dummy/orders/ABC32/").content.decode()
    assert "2 inconsistencies" in page
    assert "Current value differs: Hacker" in page


@pytest.mark.django_db
def test_order_level_answer_changed_outside_log(env):
    order = env["order"]
    with scopes_disabled():
        q = Question.objects.create(
            event=env["event"], question="Group", type=Question.TYPE_STRING
        )
        order.log_action(
            SNAPSHOT_ACTION,
            {"invoice_data": {}, "data": [{"scope": "order", f"question_{q.pk}": "A"}]},
        )
        q.answers.create(order=order, answer="B")
        (issue,) = build_changelog(order).issues
    assert (issue.label, issue.logged, issue.current) == ("Order – Group", "A", "B")


@pytest.mark.django_db
def test_no_issue_for_shredded_invalidated_or_moved_positions(env):
    order, (pos1, pos2) = env["order"], env["positions"]
    with scopes_disabled():
        order.log_action(
            SNAPSHOT_ACTION,
            {
                "invoice_data": {"city": "█"},
                "data": [
                    {"position": pos1.pk, "attendee_name_parts": {"_legacy": "█"}},
                    {
                        "position": pos2.pk,
                        "attendee_name_parts": {
                            "_scheme": "full",
                            "full_name": "Erika",
                        },
                        "attendee_email": "a@example.org",
                    },
                    {"position": 999999, "attendee_email": "moved@example.org"},
                ],
            },
        )
        # customer edit without position: attendee_email becomes unknown
        order.log_action(
            MODIFIED_ACTION, {"data": [{"attendee_email": "b@example.org"}]}
        )
        assert build_changelog(order).issues == []


@pytest.mark.django_db
def test_typed_comparison(env):
    with scopes_disabled():
        dt = Question.objects.create(
            event=env["event"], question="When", type=Question.TYPE_DATETIME
        )
        num = Question.objects.create(
            event=env["event"], question="N", type=Question.TYPE_NUMBER
        )
        f = ValueFormatter(env["order"])
    assert f.same(
        f"question_{dt.pk}", "2026-01-01T10:00:00+01:00", "2026-01-01T09:00:00Z"
    )
    assert f.same(f"question_{num.pk}", "12345", "12345.00")
    assert f.same(f"question_{num.pk}", "1", "2") is False
    assert f.same("zipcode", "01234", "1234") is False  # no numeric coercion
    assert f.same("city", "Kassel", "█") is None
    assert f.same("company", None, "") is True


@pytest.mark.django_db
def test_api_update_hides_unchanged_fields_sent_along(client, env):
    """pretix' API logs every field of the request once anything changed."""
    order, (pos1, _) = env["order"], env["positions"]
    with scopes_disabled():
        pos1.company = "ACME"
        pos1.save()
        order.log_action(
            SNAPSHOT_ACTION,
            {
                "invoice_data": {},
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": {"_scheme": "full", "full_name": "Max"},
                        "company": "ACME",
                    },
                    {
                        "position": env["positions"][1].pk,
                        "attendee_name_parts": {
                            "_scheme": "full",
                            "full_name": "Erika",
                        },
                    },
                ],
            },
        )
        team = env["organizer"].teams.create(name="api", all_event_permissions=True)
        team.limit_events.add(env["event"])
        token = team.tokens.create(name="t").token
    response = client.patch(
        f"/api/v1/organizers/dummy/events/dummy/orderpositions/{pos1.pk}/",
        data=json.dumps(
            {
                "attendee_name_parts": {"_scheme": "full", "full_name": "Moritz"},
                "company": "ACME",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Token {token}",
    )
    assert response.status_code == 200
    with scopes_disabled():
        changelog = build_changelog(order)
        logged = order.all_logentries().get(action_type=MODIFIED_ACTION).parsed_data
    assert "company" in logged["data"][0]  # pretix logged it ...
    assert set(_changes(changelog.entries[0])) == {"Attendee name"}  # ... we hide it
    assert changelog.issues == []
