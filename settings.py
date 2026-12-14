import os
import secrets

SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
ALLOWED_HOSTS = os.getenv("HOSTS", "localhost,127.0.0.1,testserver,app").split(",")
INSTALLED_APPS = ["board"]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "HOST": os.environ["PGHOST"],
    "USER": os.environ["PGUSER"],
    "PASSWORD": os.environ["PGPASSWORD"],
    "NAME": os.environ["PGDATABASE"],
}}
ROOT_URLCONF = "board.views"
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
DATA_UPLOAD_MAX_MEMORY_SIZE = 8388608
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware"]
BEHIND_CADDY = os.getenv("BEHIND_CADDY") == "1"
