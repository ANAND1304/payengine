"""
Django settings for payout_engine — Windows dev friendly, no Redis required.
"""

import os
import dj_database_url
from decouple import config

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECRET_KEY  = config("DJANGO_SECRET_KEY", default="dev-secret-key-change-in-prod")
DEBUG       = config("DEBUG", default=True, cast=bool)
ALLOWED_HOSTS = ["*"]   # wide open for local dev

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "django_celery_beat",
    "payouts",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",        # ← MUST be FIRST
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "payout_engine.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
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

WSGI_APPLICATION = "payout_engine.wsgi.application"

# ── Database ──────────────────────────────────────────────────────────────────
DATABASE_URL = config(
    "DATABASE_URL",
    default=f"sqlite:///{os.path.join(BASE_DIR, 'db.sqlite3')}",
)
DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=600)}

# ── Celery — no Redis needed in dev ──────────────────────────────────────────
REDIS_URL = config("REDIS_URL", default="")

if REDIS_URL:
    CELERY_BROKER_URL     = REDIS_URL
    CELERY_RESULT_BACKEND = REDIS_URL
else:
    CELERY_BROKER_URL             = "memory://"
    CELERY_RESULT_BACKEND         = "cache+memory://"
    CELERY_TASK_ALWAYS_EAGER      = True   # tasks run instantly, no worker needed
    CELERY_TASK_EAGER_PROPAGATES  = True

CELERY_TASK_SERIALIZER   = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT    = ["json"]
CELERY_TIMEZONE          = "UTC"

# ── Django REST Framework ─────────────────────────────────────────────────────
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES":   ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "payouts.exceptions.custom_exception_handler",
}

# ── CORS — allow everything for local dev ─────────────────────────────────────
CORS_ALLOW_ALL_ORIGINS = True       # allow any origin (file://, localhost, etc.)
CORS_ALLOW_CREDENTIALS = True

CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "idempotency-key",       # ← our custom header
    "http-idempotency-key",
]

CORS_ALLOW_METHODS = [
    "DELETE",
    "GET",
    "OPTIONS",
    "PATCH",
    "POST",
    "PUT",
]

# ── Logging ───────────────────────────────────────────────────────────────────
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "payouts": {
            "handlers":  ["console"],
            "level":     "DEBUG",
            "propagate": False,
        },
    },
}

# ── Misc ──────────────────────────────────────────────────────────────────────
LANGUAGE_CODE      = "en-us"
TIME_ZONE          = "UTC"
USE_I18N           = True
USE_TZ             = True
STATIC_URL         = "/static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"