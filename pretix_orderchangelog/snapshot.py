"""Record an order's initial details when it is placed.

pretix itself logs no data with ``pretix.event.order.placed``. While this plugin
is active, the ``order_placed`` signal stores a snapshot of the order's details
as a log entry (no own database table). The data uses the same shape as
pretix' ``pretix.event.order.modified`` entries, so the formatter can show it
and derive old values for later changes::

    {
        "invoice_data": {"company": ..., "name_parts": {...}, ...},
        "data": [
            {"position": <OrderPosition pk>, "attendee_name_parts": {...},
             "question_<pk>": <answer>, ...},
            {"scope": "order", "question_<pk>": <answer>},  # order-level answers
        ],
    }
"""

import os

from pretix.base.models import Order, Question, QuestionAnswer

from .actions import SNAPSHOT_ACTION

POSITION_FIELDS = (
    "attendee_name_parts",
    "attendee_email",
    "company",
    "street",
    "zipcode",
    "city",
    "state",
    "country",
)

INVOICE_FIELDS = (
    "is_business",
    "company",
    "name_parts",
    "street",
    "zipcode",
    "city",
    "country",
    "state",
    "vat_id",
    "internal_reference",
    "beneficiary",
    "custom_field",
    "transmission_type",
)


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _option_ref(option) -> dict:
    # Same representation pretix' log encoder uses for model instances.
    return {"type": "QuestionOption", "id": option.pk}


def answer_value(answer: QuestionAnswer):
    """Return the JSON value pretix would log for this answer in a form change."""
    qtype = answer.question.type
    if qtype == Question.TYPE_CHOICE:
        options = list(answer.options.all())
        return _option_ref(options[0]) if options else None
    if qtype == Question.TYPE_CHOICE_MULTIPLE:
        return [_option_ref(o) for o in answer.options.all()]
    if qtype == Question.TYPE_BOOLEAN:
        return answer.answer == "True"
    if qtype == Question.TYPE_FILE:
        return os.path.basename(answer.file.name) if answer.file else answer.answer
    return answer.answer


def _answers(answers) -> dict:
    return {
        f"question_{a.question_id}": value
        for a in answers
        if not _empty(value := answer_value(a))
    }


def build_snapshot(order: Order) -> dict:
    """Collect attendee data, question answers and invoice address of ``order``."""
    rows = []
    positions = order.all_positions.prefetch_related(
        "answers", "answers__question", "answers__options"
    ).order_by("positionid")
    for pos in positions:
        row = {k: v for k in POSITION_FIELDS if not _empty(v := getattr(pos, k, None))}
        if "country" in row:
            row["country"] = str(row["country"])
        row.update(_answers(pos.answers.all()))
        if row:
            rows.append({"position": pos.pk, **row})

    order_answers = _answers(
        QuestionAnswer.objects.filter(order=order).select_related("question")
    )
    if order_answers:
        rows.append({"scope": "order", **order_answers})

    invoice = {}
    ia = getattr(order, "invoice_address", None)
    if ia is not None:
        for k in INVOICE_FIELDS:
            value = getattr(ia, k, None)
            if k == "country" and value:
                value = str(value)
            if k == "is_business" or not _empty(value):
                invoice[k] = value

    return {"invoice_data": invoice, "data": rows}


def record_snapshot(order: Order):
    """Store the snapshot as a log entry of ``order``."""
    order.log_action(SNAPSHOT_ACTION, data=build_snapshot(order))
