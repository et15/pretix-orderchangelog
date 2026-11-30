"""Turn ``pretix.event.order.modified`` log entries into readable change rows.

pretix stores the *new* values of all fields changed via "Change details" in the
log entry's JSON data, but only shows a generic sentence in the order history.
This module resolves the stored keys and values into labels a human can read.

Data shape written by pretix (control: ``OrderModifyInformation.post``,
presale: ``OrderModify.post``)::

    {
        "invoice_data": {...},  # full invoice address form, not only changes
        "data": [
            {"position": <OrderPosition pk>, "<field>": <new value>, ...},
            ...
        ],
    }

Customer self-service edits omit the ``position`` key.
"""

from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _
from django_scopes import scopes_disabled
from pretix.base.models import LogEntry, Order, QuestionOption
from pretix.helpers.names import build_name

MODIFIED_ACTION = "pretix.event.order.modified"

POSITION_LABELS = {
    "attendee_name_parts": _("Attendee name"),
    "attendee_email": _("Attendee email"),
    "company": _("Company"),
    "street": _("Street"),
    "zipcode": _("ZIP code"),
    "city": _("City"),
    "state": _("State"),
    "country": _("Country"),
    "requested_valid_from": _("Requested start date"),
}

INVOICE_LABELS = {
    "is_business": _("Business customer"),
    "company": _("Company"),
    "name_parts": _("Name"),
    "street": _("Street"),
    "zipcode": _("ZIP code"),
    "city": _("City"),
    "state": _("State"),
    "country": _("Country"),
    "vat_id": _("VAT ID"),
    "internal_reference": _("Internal reference"),
    "beneficiary": _("Beneficiary"),
    "custom_field": _("Custom field"),
    "transmission_type": _("Transmission type"),
}

EMPTY = _("(empty)")


@dataclass
class Change:
    """One changed field with its new value, both ready for display."""

    label: str
    value: str


@dataclass
class PositionChanges:
    """Changes of one order position; ``position`` is ``None`` if unknown."""

    position: int | None
    changes: list[Change]


@dataclass
class ModifiedEntry:
    """A readable view of one ``pretix.event.order.modified`` log entry."""

    logentry: LogEntry
    actor: str
    by_customer: bool
    positions: list[PositionChanges] = field(default_factory=list)
    invoice: list[Change] = field(default_factory=list)
    invoice_complete: bool = False

    @property
    def datetime(self):
        return self.logentry.datetime

    @property
    def shredded(self):
        return self.logentry.shredded

    @property
    def is_empty(self):
        return not self.positions and not self.invoice


def _is_name_parts(value) -> bool:
    return isinstance(value, dict) and ("_scheme" in value or "_legacy" in value)


def _is_model_ref(value) -> bool:
    return isinstance(value, dict) and set(value) == {"type", "id"}


class ValueFormatter:
    """Formats stored log values and field keys for one order."""

    def __init__(self, order: Order):
        self.order = order
        self.event = order.event
        with scopes_disabled():
            self.questions = {q.pk: q for q in self.event.questions.all()}
            self.options = {
                o.pk: o
                for o in QuestionOption.objects.filter(question__event=self.event)
            }
            self.positions = dict(order.all_positions.values_list("pk", "positionid"))

    def field_label(self, key: str, labels: dict) -> str:
        """Return a readable label for a stored form field key."""
        if key.startswith("question_"):
            try:
                pk = int(key.removeprefix("question_"))
            except ValueError:
                return key
            question = self.questions.get(pk)
            if question is None:
                return str(_("Question #{pk} (deleted)").format(pk=pk))
            return str(question.question)
        return str(labels.get(key, key))

    def value(self, value) -> str:
        """Return a readable representation of a stored (JSON) value."""
        if value is None or value == "" or value == [] or value == {}:
            return str(EMPTY)
        if isinstance(value, dict) and value.get("_shredded"):
            return "█"
        if isinstance(value, bool):
            return str(_("Yes") if value else _("No"))
        if _is_model_ref(value):
            if value["type"] == "QuestionOption":
                option = self.options.get(value["id"])
                if option is not None:
                    return str(option.answer)
            return f"{value['type']} #{value['id']}"
        if _is_name_parts(value):
            try:
                name = build_name(
                    value, fallback_scheme=lambda: self.event.settings.name_scheme
                )
            except (KeyError, TypeError):
                name = None
            return name or str(EMPTY)
        if isinstance(value, list):
            return ", ".join(self.value(v) for v in value) or str(EMPTY)
        if isinstance(value, dict):
            return ", ".join(f"{k}: {self.value(v)}" for k, v in value.items())
        return str(value)

    def ordered(self, keys, labels: dict) -> list:
        """Sort field keys like the form: known fields, then questions, then rest."""
        known = list(labels)

        def sort_key(key):
            if key in labels:
                return (0, known.index(key), "")
            if key.startswith("question_"):
                question = self.questions.get(
                    int(key.removeprefix("question_"))
                    if key.removeprefix("question_").isdigit()
                    else None
                )
                return (1, question.position if question else 0, key)
            return (2, 0, key)

        return sorted(keys, key=sort_key)

    def position_label(self, pk) -> int | None:
        return self.positions.get(pk)


def _actor(logentry: LogEntry) -> tuple[str, bool]:
    """Return (display name, by_customer) for whoever caused the entry."""
    if logentry.user:
        return logentry.user.get_full_name() or logentry.user.email, False
    if logentry.api_token:
        return str(logentry.api_token.name), False
    if logentry.oauth_application:
        return str(logentry.oauth_application.name), False
    if logentry.device:
        return str(logentry.device.name), False
    return str(_("Customer")), True


def format_modified_entries(order: Order) -> list[ModifiedEntry]:
    """Return readable entries for all detail changes of ``order``, newest first."""
    formatter = ValueFormatter(order)
    logentries = (
        order.all_logentries()
        .filter(action_type=MODIFIED_ACTION)
        .select_related("user", "api_token", "oauth_application", "device")
        .order_by("datetime", "pk")
    )

    result = []
    previous_invoice = None
    for le in logentries:
        data = le.parsed_data if isinstance(le.parsed_data, dict) else {}
        actor, by_customer = _actor(le)
        entry = ModifiedEntry(logentry=le, actor=actor, by_customer=by_customer)

        rows = data.get("data")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            keys = formatter.ordered(
                [k for k in row if k != "position"], POSITION_LABELS
            )
            changes = [
                Change(
                    formatter.field_label(k, POSITION_LABELS), formatter.value(row[k])
                )
                for k in keys
            ]
            if changes:
                entry.positions.append(
                    PositionChanges(
                        formatter.position_label(row.get("position")), changes
                    )
                )

        invoice = data.get("invoice_data")
        if isinstance(invoice, dict) and invoice:
            if previous_invoice is None:
                keys = [k for k, v in invoice.items() if v not in (None, "", [], {})]
                entry.invoice_complete = True
            else:
                keys = [k for k, v in invoice.items() if previous_invoice.get(k) != v]
            entry.invoice = [
                Change(
                    formatter.field_label(k, INVOICE_LABELS),
                    formatter.value(invoice[k]),
                )
                for k in formatter.ordered(keys, INVOICE_LABELS)
            ]
            previous_invoice = {**(previous_invoice or {}), **invoice}

        result.append(entry)

    result.reverse()
    return result
