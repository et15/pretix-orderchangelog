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

Integrity safeguards: values are compared by type (numbers, dates, choices),
changes that do not change anything are marked as such, and the last logged
value of every field is compared with the order's current data. A difference
means the data was changed without a log entry, so derived old values may be
wrong; it is reported as an :class:`Issue`.
"""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.utils.dateparse import parse_date, parse_datetime, parse_time
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from django_scopes import scopes_disabled
from pretix.base.models import LogEntry, Order, Question, QuestionOption
from pretix.helpers.names import build_name

from .actions import NOTE_ACTION, SNAPSHOT_ACTION
from .snapshot import INVOICE_FIELDS, POSITION_FIELDS, build_snapshot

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
    #: pretix logged the field although the value equals the previous one.
    #: Such changes are not displayed. Known causes: number questions are
    #: logged on every form save (pretix compares stored text with the
    #: submitted number), and API position updates log every field sent.
    noop: bool = False
    #: Current value, if it differs from this (last logged) value.
    current: str | None = None


@dataclass
class Issue:
    """A field whose current value does not match the log."""

    label: str
    logged: str | None
    current: str


@dataclass
class Changelog:
    """Everything the order panel shows."""

    entries: list
    issues: list[Issue]
    has_snapshot: bool
    #: (log entry pk, label) of the changes a new note can refer to.
    change_choices: list = field(default_factory=list)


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
    #: Staff notes that refer to this change.
    notes: list = field(default_factory=list)
    is_note = False

    @property
    def datetime(self):
        return self.logentry.datetime

    @property
    def shredded(self):
        return self.logentry.shredded

    @property
    def is_empty(self):
        return not self.positions and not self.invoice


@dataclass
class NoteEntry:
    """A staff note (``pretix_orderchangelog.note``)."""

    logentry: LogEntry
    actor: str
    text: str
    #: pk of the change the note refers to, if any.
    refers_to: int | None = None
    #: The note refers to a change that is not shown (anymore).
    dangling: bool = False
    is_note = True
    is_empty = False
    initial = False

    @property
    def datetime(self):
        return self.logentry.datetime

    @property
    def shredded(self):
        return self.logentry.shredded


def _is_name_parts(value) -> bool:
    return isinstance(value, dict) and ("_scheme" in value or "_legacy" in value)


def _is_model_ref(value) -> bool:
    return isinstance(value, dict) and set(value) == {"type", "id"}


SHREDDED = "█"
SKIP = object()


def _contains_shredded(value) -> bool:
    if isinstance(value, str):
        return SHREDDED in value
    if isinstance(value, dict):
        return bool(value.get("_shredded")) or any(
            _contains_shredded(v) for v in value.values()
        )
    if isinstance(value, list):
        return any(_contains_shredded(v) for v in value)
    return False


# Set by pretix itself (defaults) rather than by the person editing, so the
# logged form data does not reliably contain them.
_INVOICE_NOT_CHECKED = ("transmission_type",)


def _comparable(key: str) -> bool:
    return key in POSITION_FIELDS or key.startswith("question_")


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

    def question(self, key: str):
        pk = key.removeprefix("question_")
        return self.questions.get(int(pk)) if pk.isdigit() else None

    def normalize(self, key: str, value):
        """Return a comparable form of a stored value, or ``SKIP``.

        ``SKIP`` means "cannot be compared reliably" (shredded data, files,
        unknown formats); such fields never produce warnings or no-op marks.
        """
        if _contains_shredded(value):
            return SKIP
        if value is None or value == "" or value == [] or value == {}:
            return None
        if key.startswith("question_"):
            question = self.question(key)
            qtype = question.type if question else None
            if qtype == Question.TYPE_FILE or question is None:
                return SKIP
            if qtype == Question.TYPE_NUMBER:
                try:
                    return Decimal(str(value)).normalize()
                except InvalidOperation:
                    return SKIP
            if qtype == Question.TYPE_BOOLEAN:
                return value if isinstance(value, bool) else str(value) == "True"
            if qtype in (Question.TYPE_CHOICE, Question.TYPE_CHOICE_MULTIPLE):
                refs = value if isinstance(value, list) else [value]
                if not all(_is_model_ref(r) for r in refs):
                    return SKIP
                return frozenset(r["id"] for r in refs)
            parser = {
                Question.TYPE_DATE: parse_date,
                Question.TYPE_TIME: parse_time,
                Question.TYPE_DATETIME: parse_datetime,
            }.get(qtype)
            if parser:
                try:
                    parsed = parser(str(value))
                except ValueError:
                    parsed = None
                return parsed if parsed is not None else SKIP
        if isinstance(value, dict):
            return frozenset(
                (k, str(v).strip())
                for k, v in value.items()
                if v not in (None, "", [], {})
            )
        if isinstance(value, bool):
            return value
        if isinstance(value, list | tuple):
            return SKIP
        return str(value).strip()

    def same(self, key: str, a, b):
        """``True``/``False`` if comparable, ``None`` if undecidable."""
        na, nb = self.normalize(key, a), self.normalize(key, b)
        if na is SKIP or nb is SKIP:
            return None
        try:
            return na == nb
        except TypeError:  # e.g. naive vs. aware datetime
            return None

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


def build_changelog(order: Order) -> Changelog:
    """Build the panel data for ``order``: entries (newest first) and issues.

    The initial snapshot (if recorded) comes last. For every change the previous
    value is shown when it is known from the snapshot or an earlier change.
    """
    formatter = ValueFormatter(order)
    logentries = (
        order.all_logentries()
        .filter(action_type__in=(SNAPSHOT_ACTION, MODIFIED_ACTION, NOTE_ACTION))
        .select_related("user", "api_token", "oauth_application", "device")
        .order_by("datetime", "pk")
    )

    result = []
    notes = []
    known = {}  # (row key, field) -> last known raw value or _UNKNOWN
    last_change = {}  # (row key, field) -> Change that set the known value
    invalidated = set()  # fields edited by the customer without position
    snapshot_rows = None  # row keys present in the snapshot
    previous_invoice = None
    last_invoice_change = {}
    for le in logentries:
        data = le.parsed_data if isinstance(le.parsed_data, dict) else {}
        actor, by_customer = _actor(le)
        if le.action_type == NOTE_ACTION:
            refers_to = data.get("refers_to")
            notes.append(
                NoteEntry(
                    logentry=le,
                    actor=actor,
                    text=str(data.get("note", "")),
                    refers_to=refers_to if isinstance(refers_to, int) else None,
                )
            )
            continue
        initial = le.action_type == SNAPSHOT_ACTION
        entry = ModifiedEntry(
            logentry=le,
            actor=actor,
            by_customer=by_customer and not initial,
            initial=initial,
        )

        rows = data.get("data")
        rows = (
            [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        )
        if initial and snapshot_rows is None:
            snapshot_rows = {_row_key(r) for r in rows}
        for row in rows:
            row_key = _row_key(row)
            keys = formatter.ordered(
                [k for k in row if k not in _ROW_META], POSITION_LABELS
            )
            changes = []
            for k in keys:
                change = Change(
                    formatter.field_label(k, POSITION_LABELS), formatter.value(row[k])
                )
                if row_key is None:
                    # Unknown position: the previous value of this field is no
                    # longer reliable for any position.
                    invalidated.add(k)
                    for known_key in [kk for kk in known if kk[1] == k]:
                        known[known_key] = _UNKNOWN
                        last_change.pop(known_key, None)
                else:
                    old = known.get((row_key, k), _UNKNOWN)
                    if not initial and old is not _UNKNOWN:
                        change.old = formatter.value(old)
                        change.noop = formatter.same(k, old, row[k]) is True
                    known[(row_key, k)] = row[k]
                    if change.noop:
                        continue  # hidden; warnings stay on the visible change
                    last_change[(row_key, k)] = change
                changes.append(change)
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
                # A missing key was empty before (the snapshot and the first
                # logged address only contain filled fields), so empty -> empty
                # is not a change.
                keys = [
                    k
                    for k, v in invoice.items()
                    if previous_invoice.get(k) != v
                    and not (
                        v in (None, "", [], {})
                        and previous_invoice.get(k) in (None, "", [], {})
                    )
                ]
            for k in formatter.ordered(keys, INVOICE_LABELS):
                change = Change(
                    formatter.field_label(k, INVOICE_LABELS),
                    formatter.value(invoice[k]),
                )
                if previous_invoice is not None and k in previous_invoice:
                    change.old = formatter.value(previous_invoice[k])
                    change.noop = (
                        formatter.same(k, previous_invoice[k], invoice[k]) is True
                    )
                    if change.noop:
                        continue
                entry.invoice.append(change)
                last_invoice_change[k] = change
            previous_invoice = {**(previous_invoice or {}), **invoice}

        result.append(entry)

    issues = _check_integrity(
        order,
        formatter,
        known,
        last_change,
        invalidated,
        snapshot_rows,
        previous_invoice,
        last_invoice_change,
    )
    changes = {e.logentry.pk: e for e in result if not e.initial and not e.is_empty}
    timeline = list(result)
    for note in notes:
        target = changes.get(note.refers_to)
        if target is not None:
            target.notes.append(note)
        else:
            note.dangling = note.refers_to is not None
            timeline.append(note)
    timeline.sort(key=lambda e: (e.datetime, e.logentry.pk), reverse=True)

    return Changelog(
        entries=timeline,
        issues=issues,
        has_snapshot=snapshot_rows is not None,
        change_choices=[
            (pk, change_label(e)) for pk, e in sorted(changes.items(), reverse=True)
        ],
    )


def change_label(entry: ModifiedEntry, max_fields: int = 3) -> str:
    """Short description of a change, e.g. for the note's "refers to" select."""
    labels = [c.label for p in entry.positions for c in p.changes]
    labels += [c.label for c in entry.invoice]
    fields = ", ".join(dict.fromkeys(labels[:max_fields]))
    if len(labels) > max_fields:
        fields += ", …"
    when = date_format(localtime(entry.datetime), "SHORT_DATETIME_FORMAT")
    return f"{when} – {entry.actor}: {fields}"


def _check_integrity(
    order,
    formatter,
    known,
    last_change,
    invalidated,
    snapshot_rows,
    previous_invoice,
    last_invoice_change,
) -> list[Issue]:
    """Compare the last logged values with the order's current data."""
    current = build_snapshot(order)
    current_rows = {_row_key(r): r for r in current["data"]}
    issues = []

    def report(row_label, field_label, logged, now, change):
        shown_now = formatter.value(now)
        if change is not None:
            change.current = shown_now
        issues.append(
            Issue(
                label=f"{row_label} – {field_label}" if row_label else field_label,
                logged=None if logged is _UNKNOWN else formatter.value(logged),
                current=shown_now,
            )
        )

    def still_in_order(row_key):
        return row_key == "order" or row_key in formatter.positions

    # Fields with a logged value: does the order still hold that value?
    for (row_key, k), logged in sorted(known.items(), key=lambda i: str(i[0])):
        if logged is _UNKNOWN or not _comparable(k) or not still_in_order(row_key):
            continue
        now = current_rows.get(row_key, {}).get(k)
        if formatter.same(k, logged, now) is False:
            row = {"scope": "order"} if row_key == "order" else {"position": row_key}
            report(
                formatter.row_label(row),
                formatter.field_label(k, POSITION_LABELS),
                logged,
                now,
                last_change.get((row_key, k)),
            )

    # Fields that were empty at placement and were never logged since.
    for row_key in snapshot_rows or ():
        if row_key is None or not still_in_order(row_key):
            continue
        for k, now in current_rows.get(row_key, {}).items():
            if k in _ROW_META or not _comparable(k) or k in invalidated:
                continue
            if (row_key, k) in known or formatter.normalize(k, now) in (None, SKIP):
                continue
            row = {"scope": "order"} if row_key == "order" else {"position": row_key}
            report(
                formatter.row_label(row),
                formatter.field_label(k, POSITION_LABELS),
                _UNKNOWN,
                now,
                None,
            )

    # Invoice address: compare the merged logged state with the current one.
    if previous_invoice is not None:
        current_invoice = current["invoice_data"]
        complete = snapshot_rows is not None
        for k in INVOICE_FIELDS:
            if k in _INVOICE_NOT_CHECKED:
                continue
            if k not in previous_invoice and not complete:
                continue
            logged = previous_invoice.get(k)
            now = current_invoice.get(k)
            if formatter.same(k, logged, now) is False:
                report(
                    str(_("Invoice address")),
                    formatter.field_label(k, INVOICE_LABELS),
                    logged,
                    now,
                    last_invoice_change.get(k),
                )
    return issues


def format_modified_entries(order: Order) -> list[ModifiedEntry]:
    """Return readable detail entries of ``order`` (without notes), newest first."""
    return [e for e in build_changelog(order).entries if not e.is_note]


def has_snapshot(order: Order) -> bool:
    """Whether the initial details of ``order`` were recorded."""
    return order.all_logentries().filter(action_type=SNAPSHOT_ACTION).exists()
