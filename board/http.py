from __future__ import annotations
from typing import Callable
from django.http import HttpRequest, HttpResponse
import os
import json
import hashlib
import hmac
import ipaddress
import redis
from django.conf import settings
import time
import uuid
from django.http import JsonResponse


class RequestPolicy:
    messages = {
        400: "Invalid request",
        401: "Authentication required",
        403: "Request denied",
        404: "Not found",
        405: "Method not allowed",
        409: "Account unavailable",
        413: "File too large",
        429: "Try again shortly",
        503: "Service unavailable",
    }
    codes = {
        400: "invalid",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method",
        409: "conflict",
        413: "too_large",
        429: "rate_limited",
    }

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.cache = redis.Redis(host="redis", socket_timeout=2, socket_connect_timeout=2)

    def dispatch(self, request: HttpRequest, route: str) -> HttpResponse:
        if request.method == "POST" and (
            request.content_type != "application/json"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return JsonResponse({}, status=403)
        ip = request.META.get("REMOTE_ADDR", "127.0.0.1")
        if settings.BEHIND_CADDY:
            ip = request.headers.get("X-Forwarded-For", ip).split(",")[-1].strip()
        address = ipaddress.ip_address(ip).packed
        request.fingerprint = hmac.new(
            settings.SECRET_KEY.encode(), address, hashlib.sha256
        ).hexdigest()
        if route not in ("/health", "/other"):
            limit = {"/auth": 40, "/captcha": 30}.get(
                route, int(os.getenv("READS_PER_MINUTE", "300"))
            )
            if route == "/comments" and request.method == "POST":
                limit = 20
            key = f"limit:{request.fingerprint}:{route}:{request.method}"
            count = self.cache.eval(
                """
                local n=redis.call('INCR',KEYS[1])
                if n==1 then redis.call('EXPIRE',KEYS[1],60) end
                return n
            """,
                1,
                key,
            )
            if not isinstance(count, int):
                raise TypeError("Invalid quota counter")
            if count > limit:
                return JsonResponse({}, status=429)
        return self.get_response(request)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        start = time.monotonic()
        rid = uuid.uuid4().hex
        route = (
            request.path
            if request.path
            in ("/captcha", "/graphql", "/health", "/comments", "/preview", "/search")
            else (
                "/replies"
                if request.path.startswith("/replies/")
                else "/auth"
                if request.path.startswith("/auth/")
                else "/other"
            )
        )
        try:
            response = self.dispatch(request, route)
        except Exception:
            response = JsonResponse({}, status=503)
        status = response.status_code
        if status >= 400:
            try:
                info = json.loads(response.content)
            except (ValueError, AttributeError):
                info = {}
            message = (
                self.messages[503]
                if status >= 500
                else info.get("error", self.messages.get(status, "Invalid request"))
            )
            code = (
                "unavailable"
                if status >= 500
                else info.get("code", self.codes.get(status, "invalid"))
            )
            body = {"error": message, "code": code, "requestId": rid}
            if route == "/graphql":
                body["errors"] = [{"message": message}]
            response = JsonResponse(body, status=status)
            if status == 429:
                response["Retry-After"] = "60"
        response["Cache-Control"] = "no-store"
        response["X-Request-ID"] = rid
        response["X-Frame-Options"] = "DENY"
        response["Referrer-Policy"] = "no-referrer"
        print(
            json.dumps(
                {
                    "requestId": rid,
                    "route": route,
                    "method": request.method,
                    "status": status,
                    "ms": round((time.monotonic() - start) * 1000, 1),
                }
            ),
            flush=True,
        )
        return response
