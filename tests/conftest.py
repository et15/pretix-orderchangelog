"""Shared fixtures: an organizer with the plugin active, an order and two users."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Event, Item, Order, Organizer, Team, User


@pytest.fixture
def env():
    with scopes_disabled():
        organizer = Organizer.objects.create(
            name="Dummy", slug="dummy", plugins="pretix_orderchangelog"
        )
        event = Event.objects.create(
            organizer=organizer,
            name="Dummy",
            slug="dummy",
            date_from=now(),
        )
        event.settings.set("attendee_names_asked", True)

        writer = User.objects.create_user("writer@example.org", "writer")
        team = Team.objects.create(organizer=organizer, all_event_permissions=True)
        team.members.add(writer)
        team.limit_events.add(event)

        reader = User.objects.create_user("reader@example.org", "reader")
        ro_team = Team.objects.create(
            organizer=organizer,
            limit_event_permissions={"event.orders:read": True},
        )
        ro_team.members.add(reader)
        ro_team.limit_events.add(event)

        order = Order.objects.create(
            code="ABC32",
            event=event,
            email="customer@example.org",
            status=Order.STATUS_PENDING,
            datetime=now(),
            expires=now() + timedelta(days=10),
            total=Decimal("28"),
            locale="en",
            sales_channel=organizer.sales_channels.get(identifier="web"),
        )
        ticket = Item.objects.create(
            event=event,
            name="Ticket",
            default_price=Decimal("14"),
            admission=True,
            personalized=True,
        )
        pos1 = order.all_positions.create(
            item=ticket,
            positionid=1,
            price=Decimal("14"),
            attendee_name_parts={"full_name": "Max", "_scheme": "full"},
        )
        pos2 = order.all_positions.create(
            item=ticket,
            positionid=2,
            price=Decimal("14"),
            attendee_name_parts={"full_name": "Erika", "_scheme": "full"},
        )
    return {
        "organizer": organizer,
        "event": event,
        "order": order,
        "ticket": ticket,
        "positions": (pos1, pos2),
        "writer": writer,
        "reader": reader,
    }
