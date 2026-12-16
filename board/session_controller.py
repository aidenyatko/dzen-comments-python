from __future__ import annotations
from django.http import HttpRequest
from .models import Account
import json
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import JsonResponse
from .sessions import SessionService


class SessionController:
    def __init__(self) -> None:
        self.service = SessionService()

    def resolve(
        self, request: HttpRequest, kind: str = "access", consume: bool = False
    ) -> Account | None:
        return self.service.resolve(request.COOKIES.get("py_" + kind, ""), kind, consume)

    def issue(self, user: Account, status: int = 200) -> JsonResponse:
        response = self.identity(user, status)
        tokens = self.service.issue(user)
        for kind, path, ttl in self.service.cookies:
            response.set_cookie(
                "py_" + kind,
                tokens[kind],
                path=path,
                max_age=ttl,
                httponly=True,
                secure=settings.BEHIND_CADDY,
                samesite="Strict",
            )
        return response

    @staticmethod
    def identity(user: Account | None, status: int = 200) -> JsonResponse:
        if not user:
            return JsonResponse({"error": "Sign in again"}, status=401)
        return JsonResponse({"id": user.pk, "name": user.name, "email": user.email}, status=status)

    def handle(self, request: HttpRequest, action: str) -> JsonResponse:
        if request.method == "GET" and action == "me":
            return self.identity(self.resolve(request))
        if request.method != "POST" or request.content_type != "application/json":
            return JsonResponse({"error": "Expected JSON"}, status=400)
        if action == "refresh":
            user = self.resolve(request, "refresh", True)
            return self.issue(user) if user else self.identity(None)
        if action == "logout":
            response = JsonResponse({"ok": True})
            for kind, path, _ in self.service.cookies:
                self.resolve(request, kind, True)
                response.delete_cookie("py_" + kind, path=path, samesite="Strict")
            return response
        try:
            data = json.loads(request.body)
            user = self.service.authenticate(action, data)
            if user is None:
                return self.identity(None)
            return self.issue(user, 201 if action == "register" else 200)
        except IntegrityError:
            return JsonResponse({"error": "Account unavailable"}, status=409)
        except (KeyError, AttributeError, TypeError, ValueError, ValidationError):
            return JsonResponse({"error": "Invalid name, email or password"}, status=400)


sessions = SessionController()
