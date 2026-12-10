from django.contrib.auth.models import UserManager as BaseUserManager


class UserManager(BaseUserManager):
    """User manager that treats role as a first-class field.

    ``create_superuser`` produces role=ADMIN with staff/superuser flags, so
    Django's own /admin/ and the SmartAttend admin portal agree.
    """

    def _create_user(self, username, email, password, **extra_fields):
        role = extra_fields.get('role', self.model.Role.STUDENT)
        if role not in self.model.Role.values:
            raise ValueError(f'Invalid role: {role!r}')
        extra_fields.setdefault('role', role)
        return super()._create_user(username, email, password, **extra_fields)

    def create_user(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', self.model.Role.ADMIN)
        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        if extra_fields.get('role') != self.model.Role.ADMIN:
            raise ValueError('Superuser must have role ADMIN.')
        return self._create_user(username, email, password, **extra_fields)
