"""Backend views of the order changelog plugin."""

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View
from pretix.base.models import Order
from pretix.control.permissions import EventPermissionRequiredMixin

from .actions import NOTE_ACTION
from .formatting import build_changelog
from .forms import NoteForm


class AddNoteView(EventPermissionRequiredMixin, View):
    """Append a staff note to an order's history (POST only)."""

    permission = "event.orders:write"
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        try:
            order = Order.objects.get(event=request.event, code=kwargs["code"].upper())
        except Order.DoesNotExist as e:
            raise Http404(
                _("Unknown order code or not authorized to access this order.")
            ) from e

        # Only changes shown in this order's changelog can be referenced.
        choices = build_changelog(order).change_choices
        form = NoteForm(request.POST, change_choices=choices)
        if form.is_valid():
            data = {"note": form.cleaned_data["note"]}
            if form.cleaned_data["refers_to"] is not None:
                data["refers_to"] = form.cleaned_data["refers_to"]
            order.log_action(NOTE_ACTION, data=data, user=request.user)
            messages.success(
                request, _("The note has been added to the order history.")
            )
        else:
            messages.error(
                request,
                _("The note could not be saved: {errors}").format(
                    errors=" ".join(e for errs in form.errors.values() for e in errs)
                ),
            )
        return redirect(
            reverse(
                "control:event.order",
                kwargs={
                    "organizer": request.event.organizer.slug,
                    "event": request.event.slug,
                    "code": order.code,
                },
            )
        )
