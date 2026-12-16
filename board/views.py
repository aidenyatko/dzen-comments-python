from __future__ import annotations
from typing import Any
from django.http import HttpRequest
from .contracts import Draft
import json
import secrets
from django.core.exceptions import ValidationError
from xml.etree.ElementTree import ParseError
from defusedxml.common import DefusedXmlException
from io import BytesIO
import jwt
import redis
from datetime import datetime, timedelta, timezone
from django.conf import settings
from django.http import JsonResponse, Http404, HttpResponse
from django.urls import path
from django.views.static import serve
from PIL import Image, ImageDraw, ImageFont
from .models import Comment
from .comments import CommentService, CommentRepository, ClientContext, PublicationConflict
from .validation import AttachmentService, CommentPolicy, check, encode
from .graph import graphql_view
from .search import CommentIndex
from .session_controller import sessions

store = redis.Redis(host="redis", decode_responses=True)
repository = CommentRepository()
policy = CommentPolicy()
service = CommentService(repository, policy, AttachmentService())


class Challenge:
    audience = "comments:create"

    def issue(self, key: str, code: str) -> str:
        store.set("challenge:" + key, code, ex=180)
        return jwt.encode(
            {
                "iss": "margin",
                "aud": self.audience,
                "sub": key,
                "exp": datetime.now(timezone.utc) + timedelta(seconds=180),
            },
            settings.SECRET_KEY,
            algorithm="HS256",
        )

    def consume(self, header: str, data: Draft) -> bool:
        token = header.removeprefix("Bearer ")
        claims = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=["HS256"],
            audience=self.audience,
            issuer="margin",
            options={"require": ["exp", "sub"]},
        )
        if not header.startswith("Bearer ") or claims["sub"] != data.get("id"):
            raise jwt.InvalidTokenError
        code = store.getdel("challenge:" + claims["sub"])
        if not code:
            raise jwt.InvalidTokenError
        return code == str(data.get("code", "")).upper()


challenge = Challenge()


def captcha(request: HttpRequest) -> JsonResponse:
    key = secrets.token_hex(20)
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
    token = challenge.issue(key, code)
    image = Image.new("RGB", (160, 50), "#edf1ff")
    pen = ImageDraw.Draw(image)
    for i, letter in enumerate(code):
        pen.text(
            (14 + i * 27, secrets.randbelow(8)), letter, "#242038", ImageFont.load_default(size=31)
        )
    pen.line((0, 32, 160, 14), "#9685cf")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return JsonResponse(
        {"id": key, "token": token, "image": encode("image/png", buffer)},
        headers={"Cache-Control": "no-store"},
    )


def listing(request: HttpRequest) -> HttpResponse:
    sort = request.GET.get("sort", "created")
    direction = request.GET.get("direction", "desc")
    page = int(request.GET.get("page", 1))
    check(sort in ("created", "name", "email") and direction in ("asc", "desc") and page > 0)
    version = store.get("generation") or 0
    key = f"page:{version}:{sort}:{direction}:{page}"
    cached = store.get(key)
    if cached is not None:
        return HttpResponse(cached, content_type="application/json", headers={"X-Cache": "HIT"})
    response = JsonResponse(repository.listing(request.GET))
    if page <= 100 and len(response.content) < 500000:
        store.set(key, response.content, ex=30)
    response["X-Cache"] = "MISS"
    return response


class IncorrectCode(Exception):
    pass


def invalidate() -> None:
    try:
        store.incr("generation")
    except redis.RedisError:
        print('{"event":"cache_invalidation_delayed"}', flush=True)


def replies(request: HttpRequest, pk: int) -> JsonResponse:
    try:
        return JsonResponse(repository.children(pk, request.GET.get("before")))
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid cursor"}, status=400)


def handle(request: HttpRequest) -> HttpResponse:
    if request.method == "GET" and request.path == "/comments":
        return listing(request)
    check(request.method == "POST" and request.content_type == "application/json")
    data = json.loads(request.body)
    check(isinstance(data, dict))
    if request.path == "/graphql":
        return graphql_view(data)
    if request.path == "/preview":
        policy.validate(data)
        return JsonResponse({"body": data["body"]})
    data.pop("author_id", None)
    if data.get("member") or "py_access" in request.COOKIES:
        user = sessions.resolve(request)
        if not user:
            return JsonResponse({"code": "session_expired", "error": "Sign in again"}, status=401)
        data.update(name=user.name, email=user.email, author_id=user.pk)

    def verify() -> None:
        if not challenge.consume(request.headers.get("Authorization", ""), data):
            raise IncorrectCode

    mobile = any(
        k in request.headers.get("User-Agent", "").lower() for k in ("mobile", "android", "iphone")
    )
    client = ClientContext(
        data.get("author_id"), request.fingerprint, "mobile" if mobile else "other"
    )
    row = service.publish(data, client, request.headers.get("Idempotency-Key"), verify)
    invalidate()
    return JsonResponse({"id": row.pk}, status=201)


def comments(request: HttpRequest) -> HttpResponse:
    try:
        return handle(request)
    except PublicationConflict:
        return JsonResponse(
            {"error": "Publication key already used with different content"}, status=409
        )
    except IncorrectCode:
        return JsonResponse({"error": "Incorrect or expired CAPTCHA"}, status=400)
    except jwt.InvalidTokenError:
        return JsonResponse({"error": "Refresh your verification code"}, status=401)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        ValidationError,
        ParseError,
        DefusedXmlException,
        Comment.DoesNotExist,
        Image.DecompressionBombError,
    ):
        return JsonResponse({"error": "Check your fields, markup and attachment"}, status=400)


def health(request: HttpRequest) -> JsonResponse:
    ready = bool(store.get("worker"))
    return JsonResponse({"ready": ready}, status=200 if ready else 503)


def download(request: HttpRequest, pk: int) -> JsonResponse:
    data = Comment.objects.filter(pk=pk).values_list("attachment", flat=True).first()
    if not data:
        raise Http404
    return JsonResponse({"data": data})


urlpatterns = [
    path("replies/<int:pk>", replies),
    path("search", CommentIndex().query),
    path("auth/<str:action>", sessions.handle),
    path("health", health),
    path("graphql", comments),
    path("captcha", captcha),
    path("comments", comments),
    path("preview", comments),
    path("files/<int:pk>", download),
    path("", serve, {"document_root": "public", "path": "index.html"}),
    path("<path:path>", serve, {"document_root": "public"}),
]
