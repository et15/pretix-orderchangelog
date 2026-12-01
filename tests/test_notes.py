"""Tests for staff notes in the changelog panel, optionally linked to a change."""

import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Order

from pretix_orderchangelog.actions import NOTE_ACTION, SNAPSHOT_ACTION
from pretix_orderchangelog.formatting import MODIFIED_ACTION, build_changelog
from pretix_orderchangelog.shredder import OrderChangelogShredder

ORDER_URL = "/control/event/dummy/dummy/orders/ABC32/"
NOTE_URL = ORDER_URL + "changelog/note/"


def _panel(client):
    page = client.get(ORDER_URL).content.decode()
    return page[page.index("Detail changes") : page.index("</details>")]


@pytest.fixture
def change(env):
    """One visible detail change of position #1."""
    order, (pos1, _) = env["order"], env["positions"]
    with scopes_disabled():
        return order.log_action(
            MODIFIED_ACTION,
            {
                "data": [
                    {
                        "position": pos1.pk,
                        "attendee_name_parts": {
                            "_scheme": "full",
                            "full_name": "Moritz",
                        },
                    }
                ]
            },
            user=env["writer"],
        )


def _note(order):
    with scopes_disabled():
        return order.all_logentries().filter(action_type=NOTE_ACTION).first()


@pytest.mark.django_db
def test_unlinked_note_appears_in_panel(client, env, change):
    client.login(email="writer@example.org", password="writer")
    client.post(NOTE_URL, {"note": "Called the customer"})
    note = _note(env["order"])
    assert note.parsed_data == {"note": "Called the customer"}
    with scopes_disabled():
        changelog = build_changelog(env["order"])
    assert changelog.entries[0].is_note
    assert changelog.entries[1].notes == []
    assert "Called the customer" in _panel(client)


@pytest.mark.django_db
def test_note_linked_to_change(client, env, change):
    client.login(email="writer@example.org", password="writer")
    panel = _panel(client)
    assert f'<option value="{change.pk}">' in panel  # change offered in select

    client.post(NOTE_URL, {"note": "Name corrected on phone", "refers_to": change.pk})
    note = _note(env["order"])
    assert note.parsed_data == {
        "note": "Name corrected on phone",
        "refers_to": change.pk,
    }
    assert note.display().startswith("Note on the detail change of ")
    assert note.display().endswith(": Name corrected on phone")

    with scopes_disabled():
        changelog = build_changelog(env["order"])
    assert not any(e.is_note for e in changelog.entries)  # not standalone
    (linked,) = changelog.entries[0].notes
    assert linked.text == "Name corrected on phone"

    panel = _panel(client)
    assert panel.index("Moritz") < panel.index("Name corrected on phone")
    # the note is a row of the change's table, not a block below it
    note_at = panel.index("Name corrected on phone")
    table = panel[panel.rindex("<table", 0, note_at) :]
    table = table[: table.index("</table>")]
    assert "Moritz" in table  # same table as the change it refers to
    assert '<tr class="info">' in table


@pytest.mark.django_db
def test_note_cannot_refer_to_foreign_or_initial_entries(client, env, change):
    order = env["order"]
    with scopes_disabled():
        snapshot = order.log_action(SNAPSHOT_ACTION, {"invoice_data": {}, "data": []})
        other = Order.objects.create(
            code="OTHER",
            event=env["event"],
            email="x@example.org",
            status=Order.STATUS_PENDING,
            datetime=order.datetime,
            expires=order.expires,
            total=0,
            sales_channel=order.sales_channel,
        )
        foreign = other.log_action(MODIFIED_ACTION, {"data": []})
    client.login(email="writer@example.org", password="writer")
    for bad in (snapshot.pk, foreign.pk, 999999, "abc"):
        client.post(NOTE_URL, {"note": "x", "refers_to": bad})
    assert _note(order) is None


@pytest.mark.django_db
def test_dangling_reference_is_shown_standalone(client, env, change):
    with scopes_disabled():
        env["order"].log_action(
            NOTE_ACTION, {"note": "Old note", "refers_to": 999999}, user=env["writer"]
        )
        (note,) = [e for e in build_changelog(env["order"]).entries if e.is_note]
    assert note.dangling
    client.login(email="writer@example.org", password="writer")
    assert "refers to a change that is not shown" in _panel(client)
    assert _note(env["order"]).display() == "Note: Old note"


@pytest.mark.django_db
def test_select_hidden_without_changes(client, env):
    client.login(email="writer@example.org", password="writer")
    panel = _panel(client)
    assert 'type="hidden" name="refers_to"' in panel
    assert "<select" not in panel


@pytest.mark.django_db
def test_shredder_keeps_note_link(env, change):
    with scopes_disabled():
        env["order"].log_action(
            NOTE_ACTION, {"note": "secret", "refers_to": change.pk}, user=env["writer"]
        )
        OrderChangelogShredder(env["event"]).shred_data()
        note = _note(env["order"])
        (linked,) = build_changelog(env["order"]).entries[0].notes
    assert note.parsed_data == {"note": "█", "refers_to": change.pk}
    assert linked.text == "█"


@pytest.mark.django_db
def test_unlinked_note_is_a_block_not_a_row(client, env, change):
    client.login(email="writer@example.org", password="writer")
    client.post(NOTE_URL, {"note": "Called the customer"})
    panel = _panel(client)
    at = panel.index("Called the customer")
    block = panel.rindex('<div class="text-info">', 0, at)
    assert panel.rfind("<table", 0, at) < panel.rfind("</table>", 0, at) or (
        panel.rfind("<table", 0, at) == -1
    )  # not inside a table
    assert block < at
