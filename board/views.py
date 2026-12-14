import base64
import json
import re
import secrets
import time
from io import BytesIO
from threading import Lock

from asgiref.sync import sync_to_async
from defusedxml.ElementTree import iterparse
from django.core.cache import cache
from django.core.validators import validate_email, URLValidator
from django.db.models import BooleanField, Case, When, Value
from django.http import JsonResponse, Http404
from django.urls import path
from django.views.static import serve
from PIL import Image, ImageDraw, ImageFont, ImageOps
from .models import Comment

clients = set()
lock = Lock()
url = URLValidator(schemes=["http", "https"])

def check(condition):
    if not condition:
        raise ValueError

def encode(kind, buffer):
    return "data:" + kind + ";base64," + base64.b64encode(buffer.getvalue()).decode()

def captcha(request):
    key = secrets.token_hex(20)
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
    cache.set(key, code, 180)
    image = Image.new("RGB", (160, 50), "#edf1ff")
    pen = ImageDraw.Draw(image)
    for i, letter in enumerate(code):
        pen.text((14+i*27, secrets.randbelow(8)), letter, "#242038", ImageFont.load_default(size=31))
    pen.line((0, 32, 160, 14), "#9685cf")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return JsonResponse({"id": key, "image": encode("image/png", buffer)}, headers={"Cache-Control": "no-store"})

def validate(data):
    check(re.fullmatch("[a-zA-Z0-9]{1,64}", data["name"]))
    validate_email(data["email"])
    check(len(data["email"]) <= 254)
    if data.get("home", "") != "":
        url(data["home"])
        check(len(data["home"]) <= 500)
    body = data["body"]
    check(len(body) <= 5000 and not re.search(r"<[!?]|<[^>]*/>", body))
    parser = iterparse(BytesIO(("<root>" + body + "</root>").encode()), events=("start-ns", "end"))
    for event, _ in parser:
        check(event != "start-ns")
    root = parser.root
    check("".join(root.itertext()).strip())
    for node in root.iter():
        if node is root:
            continue
        if node.tag == "a":
            check(set(node.attrib) <= {"href", "title"} and node.find(".//a") is None)
            url(node.attrib["href"])
        else:
            check(node.tag in ("strong", "i", "code") and not node.attrib)

def attachment(value):
    if not value:
        return ""
    prefix, payload = value.split(",", 1)
    raw = base64.b64decode(payload, validate=True)
    if prefix == "data:text/plain;base64":
        check(len(raw) <= 102400 and "\0" not in raw.decode())
        return value
    with Image.open(BytesIO(raw), formats=["JPEG", "GIF", "PNG"]) as image:
        check(prefix == "data:image/" + image.format.lower() + ";base64")
        check(image.width * image.height <= 20000000)
        result = ImageOps.exif_transpose(image).convert("RGBA")
        result.thumbnail((320, 240))
        buffer = BytesIO()
        result.save(buffer, "PNG")
        return encode("image/png", buffer)

def listing(query):
    sort = query.get("sort", "created")
    direction = query.get("direction", "desc")
    page = int(query.get("page", 1))
    check(sort in ("name", "email", "created") and direction in ("asc", "desc") and 1 <= page <= 9999999)
    prefix = "-" if direction == "desc" else ""
    rows = Comment.objects.annotate(file=Case(When(attachment="", then=Value(False)), default=Value(True), output_field=BooleanField())).values("id","name","email","home","body","created","parent","root","file")
    roots = rows.filter(root=None).order_by(prefix+sort, prefix+"id")
    items = list(roots[(page-1)*25:page*25])
    replies = rows.filter(root__in=[r["id"] for r in items]).order_by("id")
    return JsonResponse({"count": roots.count(), "rows": items+list(replies)})

def handle(request):
    if request.method == "GET" and request.path == "/comments":
        return listing(request.GET)
    check(request.method == "POST" and request.content_type == "application/json")
    data = json.loads(request.body)
    if request.path == "/preview":
        validate(data)
        return JsonResponse({"body": data["body"]})
    with lock:
        expected = cache.get(data["id"])
        cache.delete(data["id"])
    if not expected or expected != data["code"].upper():
        return JsonResponse({"error":"Incorrect or expired CAPTCHA"}, status=400)
    validate(data)
    parent = data.get("parent")
    check(parent is None or type(parent) is int)
    target = Comment.objects.get(pk=parent) if parent is not None else None
    row = Comment.objects.create(name=data["name"], email=data["email"], home=data.get("home",""),
        body=data["body"], created=time.time_ns()//1000000, parent=target,
        root=(target.root or target.pk) if target else None, ip=request.headers.get("X-Client-IP",request.META.get("REMOTE_ADDR","127.0.0.1")),
        agent=request.headers.get("User-Agent","")[:512], attachment=attachment(data.get("attachment")))
    return JsonResponse({"id":row.pk}, status=201)

async def comments(request):
    try:
        response = await sync_to_async(handle)(request)
    except Exception:
        return JsonResponse({"error":"Check your fields, markup and attachment"}, status=400)
    if response.status_code == 201:
        for event in clients.copy():
            event.set()
    return response

def download(request, pk):
    data = Comment.objects.filter(pk=pk).values_list("attachment", flat=True).first()
    if not data:
        raise Http404
    return JsonResponse({"data":data})

urlpatterns = [
    path("captcha", captcha), path("comments", comments), path("preview", comments),
    path("files/<int:pk>", download),
    path("", serve, {"document_root":"public", "path":"index.html"}),
    path("<path:path>", serve, {"document_root":"public"}),
]
