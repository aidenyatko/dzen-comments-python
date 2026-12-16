from __future__ import annotations
from .contracts import Draft
import base64
import re
from io import BytesIO
from defusedxml.ElementTree import iterparse
from django.core.validators import validate_email, URLValidator
from PIL import Image, ImageOps

url = URLValidator(schemes=["http", "https"])


def check(condition: object) -> None:
    if not condition:
        raise ValueError


def encode(kind: str, buffer: BytesIO) -> str:
    return "data:" + kind + ";base64," + base64.b64encode(buffer.getvalue()).decode()


class CommentPolicy:
    def validate(self, data: Draft) -> None:
        check(re.fullmatch("[a-zA-Z0-9]{1,64}", data["name"]))
        validate_email(data["email"])
        check(len(data["email"]) <= 254)
        if data.get("home", "") != "":
            url(data["home"])
            check(len(data["home"]) <= 500)
        body = data["body"]
        check(len(body) <= 5000 and not re.search(r"<[!?]|<[^>]*/>", body))
        parser = iterparse(
            BytesIO(("<root>" + body + "</root>").encode()), events=("start-ns", "end")
        )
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


class AttachmentService:
    def decode(self, value: str | None) -> str:
        if not value:
            return ""
        prefix, payload = value.split(",", 1)
        raw = base64.b64decode(payload, validate=True)
        if prefix == "data:text/plain;base64":
            check(len(raw) <= 102400 and "\0" not in raw.decode())
            return value
        with Image.open(BytesIO(raw), formats=["JPEG", "GIF", "PNG"]) as image:
            check(image.format is not None)
            check(prefix == "data:image/" + (image.format or "").lower() + ";base64")
            check(image.width * image.height <= 20000000)
            result = ImageOps.exif_transpose(image).convert("RGBA")
            result.thumbnail((320, 240))
            buffer = BytesIO()
            result.save(buffer, "PNG")
            return encode("image/png", buffer)
