"""Signal receivers and log entry types of the order changelog plugin."""

from django.dispatch import receiver
from django.template.loader import get_template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from pretix.base.logentrytypes import OrderLogEntryType, log_entry_types
from pretix.control.signals import order_info

from .formatting import format_modified_entries
from .forms import NoteForm

NOTE_ACTION = "pretix_orderchangelog.note"


@log_entry_types.new()
class OrderNoteLogEntryType(OrderLogEntryType):
    """Displays staff notes in pretix' regular order history."""

    action_type = NOTE_ACTION
    plain = _("Note: {note}")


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
    entries = [e for e in format_modified_entries(order) if not e.is_empty]
    if not entries and not can_write:
        return ""

    template = get_template("pretix_orderchangelog/order_info.html")
    return template.render(
        {
            "entries": entries,
            "can_write": can_write,
            "form": NoteForm(),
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
