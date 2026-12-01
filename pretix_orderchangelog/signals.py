"""Signal receivers and log entry types of the order changelog plugin."""

import logging

from django.db import transaction
from django.dispatch import receiver
from django.template.loader import get_template
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from pretix.base.logentrytypes import OrderLogEntryType, log_entry_types
from pretix.base.signals import order_placed, register_data_shredders
from pretix.control.signals import order_info

from .actions import NOTE_ACTION, SNAPSHOT_ACTION
from .formatting import build_changelog
from .forms import NoteForm
from .snapshot import record_snapshot

__all__ = ["NOTE_ACTION", "SNAPSHOT_ACTION"]

logger = logging.getLogger(__name__)


@log_entry_types.new()
class OrderNoteLogEntryType(OrderLogEntryType):
    """Displays staff notes in pretix' regular order history."""

    action_type = NOTE_ACTION

    def display(self, logentry, data):
        note = data.get("note", "")
        refers_to = data.get("refers_to")
        if isinstance(refers_to, int):
            change = (
                logentry.content_object.all_logentries().filter(pk=refers_to).first()
                if logentry.content_object
                else None
            )
            if change is not None:
                when = date_format(localtime(change.datetime), "SHORT_DATETIME_FORMAT")
                return _("Note on the detail change of {datetime}: {note}").format(
                    datetime=when, note=note
                )
        return _("Note: {note}").format(note=note)


@log_entry_types.new()
class OrderSnapshotLogEntryType(OrderLogEntryType):
    """Shown in pretix' order history when the initial details were recorded."""

    action_type = SNAPSHOT_ACTION
    plain = _("The initial order details have been recorded.")


@receiver(order_placed, dispatch_uid="pretix_orderchangelog_order_placed")
def record_initial_details(sender, order, **kwargs):
    """Snapshot the order's details; only called while the plugin is active.

    pretix sends ``order_placed`` with ``send()``, so an exception here would
    abort the checkout. A failed snapshot must never cost an order; the
    savepoint keeps a database error from breaking the surrounding transaction.
    """
    try:
        with transaction.atomic():
            record_snapshot(order)
    except Exception:
        logger.exception("Could not record initial details of order %s", order.code)


@receiver(register_data_shredders, dispatch_uid="pretix_orderchangelog_shredders")
def register_shredder(sender, **kwargs):
    from .shredder import OrderChangelogShredder

    return OrderChangelogShredder


@receiver(order_info, dispatch_uid="pretix_orderchangelog_order_info")
def order_info_panel(sender, request, order, **kwargs):
    """Render the "Detail changes" panel and note form on the order page."""
    user = request.user
    if not user.has_event_permission(
        request.organizer, sender, "event.orders:read", request=request
    ):
        return ""
    can_write = user.has_event_permission(
        request.organizer, sender, "event.orders:write", request=request
    )
    changelog = build_changelog(order)
    entries = [e for e in changelog.entries if not e.is_empty]
    if not entries and not changelog.issues and not can_write:
        return ""

    template = get_template("pretix_orderchangelog/order_info.html")
    return template.render(
        {
            "entries": entries,
            "has_snapshot": changelog.has_snapshot,
            "issues": changelog.issues,
            "can_write": can_write,
            "form": NoteForm(change_choices=changelog.change_choices),
            "note_url": reverse(
                "plugins:pretix_orderchangelog:note",
                kwargs={
                    "organizer": sender.organizer.slug,
                    "event": sender.slug,
                    "code": order.code,
                },
            ),
        },
        request=request,
    )
