"""
Django settings for smartattend project.
Supports local development, Render, and Vercel deployment.
"""

import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Environment and secrets
DEBUG = os.environ.get("DEBUG", "False").lower() == "true"
SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "django-insecure-local-development-only-change-before-production" if DEBUG else "",
)
if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY in the deployment environment.")
if not DEBUG and SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("A secure SECRET_KEY is required when DEBUG=False.")

# Hosts and CSRF origins
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
vercel_host = os.environ.get("VERCEL_URL")
if render_host:
    ALLOWED_HOSTS.append(render_host)
if vercel_host:
    ALLOWED_HOSTS.append(vercel_host)
if os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
    ALLOWED_HOSTS.append(os.environ["VERCEL_PROJECT_PRODUCTION_URL"])
ALLOWED_HOSTS.extend(
    host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
)
ALLOWED_HOSTS = list(dict.fromkeys(ALLOWED_HOSTS))

CSRF_TRUSTED_ORIGINS = [
    "https://smart-attendance-system-1-qu6h.onrender.com",
]
if render_host:
    CSRF_TRUSTED_ORIGINS.append(f"https://{render_host}")
if vercel_host:
    CSRF_TRUSTED_ORIGINS.append(f"https://{vercel_host}")
production_vercel_host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
if production_vercel_host:
    CSRF_TRUSTED_ORIGINS.append(f"https://{production_vercel_host}")
CSRF_TRUSTED_ORIGINS.extend(
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
)
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys(CSRF_TRUSTED_ORIGINS))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "accounts",
    "students",
    "faculty",
    "academics",
    "attendance",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "smartattend.urls"
WSGI_APPLICATION = "smartattend.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Vercel's function filesystem is ephemeral. Use a managed PostgreSQL
# DATABASE_URL in Vercel; SQLite remains the local-development fallback.
DATABASE_URL = os.environ.get("DATABASE_URL")
if os.environ.get("VERCEL") and not DATABASE_URL:
    raise ImproperlyConfigured(
        "DATABASE_URL is required on Vercel. Configure a managed PostgreSQL database."
    )
if DATABASE_URL:
    try:
        import dj_database_url
    except ImportError as exc:
        raise ImproperlyConfigured(
            "Install dj-database-url to use DATABASE_URL."
        ) from exc
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            ssl_require=not DEBUG,
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Local media storage only. Configure object storage before relying on
# user-uploaded profile photos in a serverless deployment.
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

QR_TOKEN_TTL_MINUTES = 10
FACE_RECOGNIZER_BACKEND = "auto"
FACE_SIMILARITY_THRESHOLD = 0.40
FACE_MODELS_DIR = BASE_DIR / "face_models"
FACE_YUNET_MODEL = "face_detection_yunet_2023mar.onnx"
FACE_SFACE_MODEL = "face_recognition_sface_2021dec.onnx"
FACE_RECOGNITION_THRESHOLD = 40.0
FACE_MIN_FACE_SIZE_PX = 60
FACE_MIN_LAPLACIAN_VARIANCE = 15.0
FACE_IMAGE_SIZE_PX = 200

ATTENDANCE_SHORTAGE_PERCENTAGE = 75
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "dashboard:home"
LOGOUT_REDIRECT_URL = "home"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
