"""Tests for the order page panel and the note view."""

import pytest
from django_scopes import scopes_disabled

from pretix_orderchangelog.formatting import MODIFIED_ACTION
from pretix_orderchangelog.signals import NOTE_ACTION

ORDER_URL = "/control/event/dummy/dummy/orders/ABC32/"
NOTE_URL = ORDER_URL + "changelog/note/"


def _notes(order):
    with scopes_disabled():
        return list(order.all_logentries().filter(action_type=NOTE_ACTION))


@pytest.mark.django_db
def test_writer_adds_note_shown_in_order_history(client, env):
    client.login(email="writer@example.org", password="writer")
    response = client.post(NOTE_URL, {"note": "Name corrected after phone call <b>"})
    assert response.status_code == 302
    assert response["Location"].endswith(ORDER_URL)

    (note,) = _notes(env["order"])
    assert note.user == env["writer"]
    assert note.display() == "Note: Name corrected after phone call <b>"

    page = client.get(ORDER_URL).content.decode()
    assert "Note: Name corrected after phone call &lt;b&gt;" in page


@pytest.mark.django_db
def test_empty_note_is_rejected(client, env):
    client.login(email="writer@example.org", password="writer")
    client.post(NOTE_URL, {"note": "   "})
    assert _notes(env["order"]) == []


@pytest.mark.django_db
def test_reader_cannot_add_note(client, env):
    client.login(email="reader@example.org", password="reader")
    assert client.post(NOTE_URL, {"note": "hello"}).status_code == 403
    assert _notes(env["order"]) == []


@pytest.mark.django_db
def test_get_not_allowed(client, env):
    client.login(email="writer@example.org", password="writer")
    assert client.get(NOTE_URL).status_code == 405


@pytest.mark.django_db
def test_unknown_order_404(client, env):
    client.login(email="writer@example.org", password="writer")
    url = "/control/event/dummy/dummy/orders/ZZZZZ/changelog/note/"
    assert client.post(url, {"note": "x"}).status_code == 404


@pytest.mark.django_db
def test_order_page_panel(client, env):
    order, (pos1, _) = env["order"], env["positions"]
    with scopes_disabled():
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
                    }
                ],
            },
            user=env["writer"],
        )

    client.login(email="writer@example.org", password="writer")
    page = client.get(ORDER_URL).content.decode()
    assert "Detail changes" in page
    assert "Moritz" in page
    assert NOTE_URL in page

    client.logout()
    client.login(email="reader@example.org", password="reader")
    page = client.get(ORDER_URL).content.decode()
    assert "Detail changes" in page
    assert "Moritz" in page
    assert NOTE_URL not in page


@pytest.mark.django_db
def test_panel_hidden_when_plugin_inactive_for_organizer(client, env):
    env["organizer"].plugins = ""
    env["organizer"].save()
    client.login(email="writer@example.org", password="writer")
    page = client.get(ORDER_URL).content.decode()
    assert "Detail changes" not in page


@pytest.mark.django_db
def test_event_plugin_setting_does_not_disable_panel(client, env):
    """Organizer-level plugin: the event's own plugin list is irrelevant."""
    env["event"].plugins = ""
    env["event"].save()
    client.login(email="writer@example.org", password="writer")
    page = client.get(ORDER_URL).content.decode()
    assert "Detail changes" in page


@pytest.mark.django_db
def test_real_change_details_form_end_to_end(client, env):
    """Edit an attendee name via pretix' own /info page and check the panel."""
    pos1, pos2 = env["positions"]
    client.login(email="writer@example.org", password="writer")
    response = client.post(
        ORDER_URL + "info",
        {
            f"{pos1.pk}-attendee_name_parts_0": "Moritz",
            f"{pos2.pk}-attendee_name_parts_0": "Erika",
            "is_business": "individual",
            "city": "Kassel",
        },
    )
    assert response.status_code == 302

    page = client.get(ORDER_URL).content.decode()
    assert "Detail changes" in page
    assert "Position #1" in page
    assert "&rarr; Moritz" in page
    assert "Position #2" not in page
    assert "&rarr; Kassel" in page


@pytest.mark.django_db
def test_panel_is_collapsed_by_default(client, env):
    client.login(email="writer@example.org", password="writer")
    page = client.get(ORDER_URL).content.decode()
    start = page.index("Detail changes")
    tag = page.rfind("<details", 0, start)
    assert tag != -1
    assert " open" not in page[tag : page.index(">", tag)]
