from __future__ import annotations
from typing import Any
import re
import uuid
from datetime import datetime, timezone, timedelta
import jwt
import redis
from django.conf import settings
from django.contrib.auth.hashers import make_password, check_password
from django.core.validators import validate_email
from django.db import transaction
from .models import Account


class SessionService:
    cookies = (("access", "/", 900), ("refresh", "/auth", 604800))

    def __init__(self) -> None:
        self.redis = redis.Redis(host="redis", decode_responses=True)

    def issue(self, user: Account) -> dict[str, str]:
        tokens = {}
        sid = uuid.uuid4().hex
        self.redis.set("session:" + sid, str(user.pk), ex=604800)
        for kind, path, ttl in self.cookies:
            token = jwt.encode(
                {
                    "sid": sid,
                    "sub": str(user.pk),
                    "iss": "margin",
                    "aud": kind,
                    "exp": datetime.now(timezone.utc) + timedelta(seconds=ttl),
                },
                settings.SECRET_KEY,
                algorithm="HS256",
            )
            tokens[kind] = token
        return tokens

    def resolve(self, token: str, kind: str = "access", consume: bool = False) -> Account | None:
        try:
            claims = jwt.decode(
                token,
                settings.SECRET_KEY,
                algorithms=["HS256"],
                issuer="margin",
                audience=kind,
                options={"require": ["sub", "sid", "exp"]},
            )
        except jwt.InvalidTokenError:
            return None
        fetch = self.redis.getdel if consume else self.redis.get
        if fetch("session:" + claims["sid"]) != claims["sub"]:
            return None
        return Account.objects.filter(pk=claims["sub"]).first()

    def authenticate(self, action: str, data: dict[str, Any]) -> Account | None:
        email = data["email"].strip().lower()
        validate_email(email)
        password = data["password"]
        if len(email) > 254 or not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise ValueError
        if action == "register":
            name = data["name"]
            if not re.fullmatch("[a-zA-Z0-9]{1,64}", name):
                raise ValueError
            with transaction.atomic():
                user = Account.objects.create(
                    name=name, email=email, password_hash=make_password(password)
                )
            return user
        if action != "login":
            raise ValueError
        user = Account.objects.filter(email=email).first()
        if not user:
            make_password(password)
        if not user or not check_password(password, user.password_hash):
            return None
        return user
