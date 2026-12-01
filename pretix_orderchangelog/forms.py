"""Forms of the order changelog plugin."""

from django import forms
from django.utils.translation import gettext_lazy as _

NOTE_MAX_LENGTH = 2000


class NoteForm(forms.Form):
    """A free-text note for the order history, optionally about one change."""

    note = forms.CharField(
        label=_("Note"),
        max_length=NOTE_MAX_LENGTH,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "placeholder": _("e.g. what was changed and why"),
            }
        ),
    )
    refers_to = forms.TypedChoiceField(
        label=_("Refers to change"),
        required=False,
        coerce=int,
        empty_value=None,
    )

    def __init__(self, *args, change_choices=(), **kwargs):
        """``change_choices``: (log entry pk, label) of the order's changes."""
        super().__init__(*args, **kwargs)
        field = self.fields["refers_to"]
        field.choices = [("", _("– not about a specific change –")), *change_choices]
        if not change_choices:
            field.widget = forms.HiddenInput()
