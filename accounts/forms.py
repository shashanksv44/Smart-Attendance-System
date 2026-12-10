from django.contrib.auth.forms import AuthenticationForm
from django import forms


class RoleLoginForm(AuthenticationForm):
    """Username/password form shared by all four role portals.

    The portal (expected role) is enforced in the view, not the form, so
    error messages never reveal whether an account exists or its role.
    Password verification/hashing is Django's built-in ModelBackend.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs.update(
            {'class': 'form-control', 'autocomplete': 'username', 'autofocus': True}
        )
        self.fields['password'].widget = forms.PasswordInput(
            attrs={'class': 'form-control', 'autocomplete': 'current-password'}
        )
