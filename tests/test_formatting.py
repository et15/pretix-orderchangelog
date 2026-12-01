"""Tests for turning ``order.modified`` log data into readable rows."""

import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Question

from pretix_orderchangelog.formatting import MODIFIED_ACTION, format_modified_entries


def _rows(entry):
    return [
        (pos.label, change.label, change.value)
        for pos in entry.positions
        for change in pos.changes
    ]


@pytest.mark.django_db
def test_backend_change_is_readable(env):
    order, (pos1, pos2) = env["order"], env["positions"]
    with scopes_disabled():
        text_q = Question.objects.create(
            event=env["event"], question="Diet", type=Question.TYPE_STRING
        )
        choice_q = Question.objects.create(
            event=env["event"], question="Size", type=Question.TYPE_CHOICE
        )
        opt = choice_q.options.create(answer="XL")
        order.log_action(
            MODIFIED_ACTION,
            {
                "invoice_data": {},
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": {
                            "full_name": "Moritz",
                            "_scheme": "full",
                        },
                        f"question_{text_q.pk}": "vegan",
                    },
                    {
                        "position": pos2.pk,
                        f"question_{choice_q.pk}": {
                            "type": "QuestionOption",
                            "id": opt.pk,
                        },
                    },
                ],
            },
            user=env["writer"],
        )
        (entry,) = format_modified_entries(order)

    assert not entry.by_customer
    assert entry.actor == "writer@example.org"
    assert _rows(entry) == [
        ("Position #1", "Attendee name", "Moritz"),
        ("Position #1", "Diet", "vegan"),
        ("Position #2", "Size", "XL"),
    ]
    assert entry.invoice == []


@pytest.mark.django_db
def test_customer_change_without_position(env):
    order = env["order"]
    with scopes_disabled():
        order.log_action(
            MODIFIED_ACTION,
            {"invoice_data": {}, "data": [{"attendee_email": "new@example.org"}, {}]},
        )
        (entry,) = format_modified_entries(order)

    assert entry.by_customer
    assert _rows(entry) == [("Position (unknown)", "Attendee email", "new@example.org")]


@pytest.mark.django_db
def test_invoice_address_shows_only_differences(env):
    order = env["order"]
    first = {
        "is_business": False,
        "name_parts": {"full_name": "Max", "_scheme": "full"},
        "city": "Kassel",
        "vat_id": "",
    }
    second = dict(first, city="Frankfurt")
    with scopes_disabled():
        order.log_action(
            MODIFIED_ACTION, {"invoice_data": first, "data": []}, user=env["writer"]
        )
        order.log_action(
            MODIFIED_ACTION, {"invoice_data": second, "data": []}, user=env["writer"]
        )
        newest, oldest = format_modified_entries(order)

    assert oldest.invoice_complete
    assert [(c.label, c.value) for c in oldest.invoice] == [
        ("Business customer", "No"),
        ("Name", "Max"),
        ("City", "Kassel"),
    ]
    assert not newest.invoice_complete
    assert [(c.label, c.value) for c in newest.invoice] == [("City", "Frankfurt")]


@pytest.mark.django_db
def test_deleted_question_and_unknown_values(env):
    order, (pos1, _) = env["order"], env["positions"]
    with scopes_disabled():
        order.log_action(
            MODIFIED_ACTION,
            {
                "data": [
                    {
                        "position": pos1.pk,
                        "question_999999": ["a", "b"],
                        "custom_key": None,
                        "attendee_email": "█",
                    }
                ]
            },
            user=env["writer"],
        )
        (entry,) = format_modified_entries(order)

    assert _rows(entry) == [
        ("Position #1", "Attendee email", "█"),
        ("Position #1", "Question #999999 (deleted)", "a, b"),
        ("Position #1", "custom_key", "(empty)"),
    ]


@pytest.mark.django_db
def test_other_log_entries_are_ignored(env):
    order = env["order"]
    with scopes_disabled():
        order.log_action(
            "pretix.event.order.comment", {"new_comment": "x"}, user=env["writer"]
        )
        assert format_modified_entries(order) == []


@pytest.mark.django_db
def test_shredded_entry_is_still_readable(env):
    """Data shape after pretix' attendee, invoice and question shredders ran."""
    order = env["order"]
    with scopes_disabled():
        order.log_action(
            MODIFIED_ACTION,
            {
                "invoice_data": {
                    "city": "█",
                    "name_parts": "█",
                    "transmission_info": {"_shredded": True},
                },
                "data": [
                    {
                        "position": "█",
                        "attendee_name_parts": {"_legacy": "█"},
                        "question_1": "█",
                    }
                ],
            },
            user=env["writer"],
        )
        (entry,) = format_modified_entries(order)

    assert _rows(entry) == [
        ("Position (unknown)", "Attendee name", "█"),
        ("Position (unknown)", "Question #1 (deleted)", "█"),
    ]
    assert {(c.label, c.value) for c in entry.invoice} == {
        ("City", "█"),
        ("Name", "█"),
        ("transmission_info", "█"),
    }


@pytest.mark.django_db
def test_partial_invoice_data_from_api_is_merged(env):
    """The API logs only the submitted invoice fields."""
    order = env["order"]
    full = {"city": "Kassel", "company": "ACME"}
    with scopes_disabled():
        order.log_action(MODIFIED_ACTION, {"invoice_data": full}, user=env["writer"])
        order.log_action(MODIFIED_ACTION, {"invoice_data": {"city": "Fulda"}})
        order.log_action(MODIFIED_ACTION, {"invoice_data": dict(full, city="Fulda")})
        newest, api, _ = format_modified_entries(order)

    assert [(c.label, c.value) for c in api.invoice] == [("City", "Fulda")]
    assert newest.invoice == []
    assert newest.is_empty


@pytest.mark.django_db
def test_empty_invoice_fields_are_not_listed_as_changes(env):
    """The form logs all fields; the snapshot only the filled ones."""
    from pretix_orderchangelog.actions import SNAPSHOT_ACTION

    order = env["order"]
    with scopes_disabled():
        order.log_action(
            SNAPSHOT_ACTION, {"invoice_data": {"city": "Kassel"}, "data": []}
        )
        order.log_action(
            MODIFIED_ACTION,
            {
                "invoice_data": {"city": "Fulda", "company": "", "vat_id": None},
                "data": [],
            },
            user=env["writer"],
        )
        newest, _ = format_modified_entries(order)
    assert [(c.label, c.old, c.value) for c in newest.invoice] == [
        ("City", "Kassel", "Fulda")
    ]
