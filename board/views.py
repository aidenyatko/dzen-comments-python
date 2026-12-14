import json
import secrets
from io import BytesIO
from threading import Lock
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.http import JsonResponse, Http404
from django.urls import path
from django.views.static import serve
from PIL import Image, ImageDraw, ImageFont
from .models import Comment
from .comments import CommentService, CommentRepository
from .validation import AttachmentService, CommentPolicy, check, encode

clients = set()
lock = Lock()
repository = CommentRepository()
policy = CommentPolicy()
service = CommentService(repository, policy, AttachmentService())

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

def handle(request):
    if request.method == "GET" and request.path == "/comments":
        return JsonResponse(repository.listing(request.GET))
    check(request.method == "POST" and request.content_type == "application/json")
    data = json.loads(request.body)
    if request.path == "/preview":
        policy.validate(data)
        return JsonResponse({"body": data["body"]})
    with lock:
        expected = cache.get(data["id"])
        cache.delete(data["id"])
    if not expected or expected != data["code"].upper():
        return JsonResponse({"error":"Incorrect or expired CAPTCHA"}, status=400)
    row = service.publish(data, request)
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
