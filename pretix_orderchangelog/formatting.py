"""Turn order detail log entries into readable change rows.

Two kinds of log entries are read:

* ``pretix_orderchangelog.snapshot``: the order's details when it was placed,
  recorded by this plugin (see :mod:`pretix_orderchangelog.snapshot`);
* ``pretix.event.order.modified``: written by pretix on every detail change.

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

Customer self-service edits omit the ``position`` key. Old values are not
logged by pretix; they are derived from the snapshot and earlier changes.
"""

from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _
from django_scopes import scopes_disabled
from pretix.base.models import LogEntry, Order, QuestionOption
from pretix.helpers.names import build_name

from .actions import SNAPSHOT_ACTION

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
    """One field with its value (and the previous value, if known) for display."""

    label: str
    value: str
    old: str | None = None


@dataclass
class PositionChanges:
    """Changes of one order position, or of order-level answers."""

    label: str
    changes: list[Change]


@dataclass
class ModifiedEntry:
    """A readable view of one snapshot or ``order.modified`` log entry."""

    logentry: LogEntry
    actor: str
    by_customer: bool
    initial: bool = False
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

    def row_label(self, row: dict) -> str:
        """Return "Position #n", "Order" or "Position (unknown)" for a log row."""
        if row.get("scope") == "order":
            return str(_("Order"))
        positionid = self.positions.get(row.get("position"))
        if positionid is None:
            return str(_("Position (unknown)"))
        return str(_("Position #{pos}").format(pos=positionid))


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


_UNKNOWN = object()
_ROW_META = ("position", "scope")


def _row_key(row: dict):
    """Identify whose data a row holds; ``None`` if pretix did not log it."""
    if row.get("scope") == "order":
        return "order"
    return row.get("position")


def format_modified_entries(order: Order) -> list[ModifiedEntry]:
    """Return readable entries for the details of ``order``, newest first.

    The initial snapshot (if recorded) comes last. For every change the previous
    value is shown when it is known from the snapshot or an earlier change.
    """
    formatter = ValueFormatter(order)
    logentries = (
        order.all_logentries()
        .filter(action_type__in=(SNAPSHOT_ACTION, MODIFIED_ACTION))
        .select_related("user", "api_token", "oauth_application", "device")
        .order_by("datetime", "pk")
    )

    result = []
    known = {}  # (row key, field) -> last known raw value
    previous_invoice = None
    for le in logentries:
        data = le.parsed_data if isinstance(le.parsed_data, dict) else {}
        initial = le.action_type == SNAPSHOT_ACTION
        actor, by_customer = _actor(le)
        entry = ModifiedEntry(
            logentry=le,
            actor=actor,
            by_customer=by_customer and not initial,
            initial=initial,
        )

        rows = data.get("data")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            row_key = _row_key(row)
            keys = formatter.ordered(
                [k for k in row if k not in _ROW_META], POSITION_LABELS
            )
            changes = []
            for k in keys:
                if row_key is None:
                    # Unknown position: the previous value of this field is no
                    # longer reliable for any position.
                    old = _UNKNOWN
                    for known_key in [kk for kk in known if kk[1] == k]:
                        del known[known_key]
                else:
                    old = known.get((row_key, k), _UNKNOWN)
                    known[(row_key, k)] = row[k]
                changes.append(
                    Change(
                        formatter.field_label(k, POSITION_LABELS),
                        formatter.value(row[k]),
                        None if initial or old is _UNKNOWN else formatter.value(old),
                    )
                )
            if changes:
                entry.positions.append(
                    PositionChanges(formatter.row_label(row), changes)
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
                    formatter.value(previous_invoice[k])
                    if previous_invoice is not None and k in previous_invoice
                    else None,
                )
                for k in formatter.ordered(keys, INVOICE_LABELS)
            ]
            previous_invoice = {**(previous_invoice or {}), **invoice}

        result.append(entry)

    result.reverse()
    return result


def has_snapshot(order: Order) -> bool:
    """Whether the initial details of ``order`` were recorded."""
    return order.all_logentries().filter(action_type=SNAPSHOT_ACTION).exists()
