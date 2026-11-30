"""Forms of the order changelog plugin."""

from django import forms
from django.utils.translation import gettext_lazy as _

NOTE_MAX_LENGTH = 2000


class NoteForm(forms.Form):
    """A free-text note that is appended to the order history."""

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
