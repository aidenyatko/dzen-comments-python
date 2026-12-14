import json
import re
import uuid
from datetime import datetime, timezone, timedelta
import jwt
import redis
from django.conf import settings
from django.contrib.auth.hashers import make_password, check_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from .models import Account

class SessionService:
    cookies = (("access", "/", 900), ("refresh", "/auth", 604800))

    def __init__(self):
        self.redis = redis.Redis(host="redis", decode_responses=True)

    def issue(self, user, status=200):
        response = self.identity(user, status)
        sid = uuid.uuid4().hex
        self.redis.set("session:"+sid, str(user.pk), ex=604800)
        for kind, path, ttl in self.cookies:
            token = jwt.encode({"sid":sid, "sub":str(user.pk), "iss":"margin", "aud":kind,
                "exp":datetime.now(timezone.utc)+timedelta(seconds=ttl)}, settings.SECRET_KEY, algorithm="HS256")
            response.set_cookie("py_"+kind, token, path=path, max_age=ttl, httponly=True,
                secure=settings.BEHIND_CADDY, samesite="Strict")
        return response

    def resolve(self, request, kind="access", consume=False):
        try:
            claims = jwt.decode(request.COOKIES.get("py_"+kind, ""), settings.SECRET_KEY,
                algorithms=["HS256"], issuer="margin", audience=kind, options={"require":["sub","sid","exp"]})
        except jwt.InvalidTokenError:
            return None
        fetch = self.redis.getdel if consume else self.redis.get
        if fetch("session:"+claims["sid"]) != claims["sub"]:
            return None
        return Account.objects.filter(pk=claims["sub"]).first()

    @staticmethod
    def identity(user, status=200):
        if not user:
            return JsonResponse({"error":"Sign in again"}, status=401)
        return JsonResponse({"id":user.pk,"name":user.name,"email":user.email}, status=status)

    def handle(self, request, action):
        if request.method == "GET" and action == "me":
            return self.identity(self.resolve(request))
        if request.method != "POST" or request.content_type != "application/json":
            return JsonResponse({"error":"Expected JSON"}, status=400)
        if action == "refresh":
            user = self.resolve(request, "refresh", True)
            return self.issue(user) if user else self.identity(None)
        if action == "logout":
            response = JsonResponse({"ok":True})
            for kind, path, _ in self.cookies:
                self.resolve(request, kind, True)
                response.delete_cookie("py_"+kind, path=path, samesite="Strict")
            return response
        try:
            data = json.loads(request.body)
            email = data["email"].strip().lower()
            validate_email(email)
            password = data["password"]
            if len(email)>254 or not isinstance(password,str) or not 12<=len(password)<=128:
                raise ValueError
            if action == "register":
                name = data["name"]
                if not re.fullmatch("[a-zA-Z0-9]{1,64}", name):
                    raise ValueError
                with transaction.atomic():
                    user = Account.objects.create(name=name, email=email, password_hash=make_password(password))
                return self.issue(user, 201)
            if action != "login":
                raise ValueError
            user = Account.objects.filter(email=email).first()
            if not user:
                make_password(password)
            if not user or not check_password(password, user.password_hash):
                return self.identity(None)
            return self.issue(user)
        except IntegrityError:
            return JsonResponse({"error":"Account unavailable"}, status=409)
        except (KeyError, AttributeError, TypeError, ValueError, ValidationError):
            return JsonResponse({"error":"Invalid name, email or password"}, status=400)

sessions = SessionService()
