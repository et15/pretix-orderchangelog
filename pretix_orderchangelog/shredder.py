"""Data shredder for the personal data this plugin stores in log entries.

The plugin stores two kinds of data, both as pretix log entries (no own tables):

* ``pretix_orderchangelog.snapshot``: initial order details (names, emails,
  addresses, question answers, invoice address);
* ``pretix_orderchangelog.note``: free-text staff notes, which may mention
  personal data.

pretix' own shredders do not know these action types, so this shredder offers
them for download and then replaces all values with "█".
"""

import json

from django.utils.translation import gettext_lazy as _
from pretix.base.shredder import BaseDataShredder
from pretix.helpers.json import CustomJSONEncoder

from .actions import NOTE_ACTION, SNAPSHOT_ACTION

SHREDDED = "█"
_KEEP = ("position", "scope")
_KEEP_TOP = ("refers_to",)  # link of a note to a change, no personal data


def _shred_value(value):
    if isinstance(value, dict):
        return {k: _shred_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shred_value(v) for v in value]
    if value is None or value == "":
        return value
    return SHREDDED


def shred_data(data: dict) -> dict:
    """Replace every value with "█", keeping only the row structure."""
    result = {}
    for key, value in data.items():
        if key == "data" and isinstance(value, list):
            result[key] = [
                {k: (v if k in _KEEP else _shred_value(v)) for k, v in row.items()}
                if isinstance(row, dict)
                else SHREDDED
                for row in value
            ]
        elif key in _KEEP_TOP:
            result[key] = value
        else:
            result[key] = _shred_value(value)
    return result


class OrderChangelogShredder(BaseDataShredder):
    """Exports and removes initial order details and notes of one event."""

    verbose_name = _("Order changelog: initial details and notes")
    identifier = "pretix_orderchangelog"
    description = _(
        "This will remove the initial order details recorded by the order "
        "changelog plugin (attendee data, question answers, invoice address) "
        "and the text of all notes added to orders."
    )

    def _logentries(self):
        return (
            self.event.logentry_set.filter(
                action_type__in=(SNAPSHOT_ACTION, NOTE_ACTION)
            )
            .exclude(data="")
            .order_by("pk")
        )

    def generate_files(self):
        codes = dict(self.event.orders.values_list("pk", "code"))
        export = {}
        for le in self._logentries():
            export.setdefault(codes.get(le.object_id, str(le.object_id)), []).append(
                {
                    "datetime": le.datetime.isoformat(),
                    "action_type": le.action_type,
                    "data": le.parsed_data,
                }
            )
        yield (
            "order-changelog.json",
            "application/json",
            json.dumps(export, cls=CustomJSONEncoder, indent=4),
        )

    def shred_data(self, progress_callback=None):
        entries = list(self._logentries())
        for i, le in enumerate(entries):
            data = le.parsed_data if isinstance(le.parsed_data, dict) else {}
            shredded = shred_data(data)
            if shredded != data or not le.shredded:
                le.data = json.dumps(shredded)
                le.shredded = True
                le.save(update_fields=["data", "shredded"])
            if progress_callback and entries:
                progress_callback(int((i + 1) * 100 / len(entries)))
