from __future__ import annotations
from typing import Any
from django.http import HttpResponse
from django.test import TestCase
from .views import store


class CommentTests(TestCase):
    def post(self, **fields: Any) -> HttpResponse:
        challenge = self.client.get("/captcha").json()
        key = challenge["id"]
        data = dict(
            id=key,
            code=store.get("challenge:" + key),
            name="Jane",
            email="j@example.com",
            body="Hello",
        )
        return self.client.post(
            "/comments",
            data | fields,
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + challenge["token"],
        )

    def test_invalid(self) -> None:
        for body in [
            "<i>open",
            "<strong><i>x</strong></i>",
            '<i xmlns="urn:extra">x</i>',
            '<a href="https://example.org"><a href="https://example.net">x</a></a>',
            '<code class="foo">x</code>',
            "<script>bad</script>",
            '<a href="javascript:x">x</a>',
        ]:
            self.assertEqual(self.post(body=body).status_code, 400)
        self.assertEqual(self.post(code="").status_code, 400)

    def test_thread(self) -> None:
        root = self.post(body="<strong>Hello</strong>").json()["id"]
        self.assertEqual(
            self.post(parent=root, attachment="data:text/plain;base64,SGk=").status_code, 201
        )
        result = self.client.get("/comments").json()
        self.assertEqual(result["count"], 1)
        self.assertEqual(len(result["rows"]), 1)
        self.assertTrue(result["rows"][0]["hasReplies"])
        child = self.client.get(f"/replies/{root}").json()["rows"][0]
        self.assertTrue(child["file"])
        self.assertEqual(child["parent"], root)
        from .models import Comment

        Comment.objects.bulk_create(
            [
                Comment(
                    parent_id=root,
                    root=root,
                    body=f"Reply {i}",
                    name="A",
                    email="a@example.org",
                    created=i,
                    ip="test",
                )
                for i in range(21)
            ]
        )
        first = self.client.get(f"/replies/{root}").json()
        more = self.client.get(f"/replies/{root}", {"before": first["next"]}).json()
        self.assertEqual(len(first["rows"]), 20)
        self.assertIsNone(more["next"])
        self.assertEqual(len({r["id"] for r in first["rows"] + more["rows"]}), 22)
        self.assertNotIn("ip", result["rows"][0])

    def test_valid_fragment(self) -> None:
        self.assertEqual(
            self.post(
                body='Example xmlns value <a href="https://example.org" title="xmlns"><code><i><strong>Hi &amp; bye</strong></i></code></a>'
            ).status_code,
            201,
        )

    def test_image_formats(self) -> None:
        from .validation import AttachmentService, encode, Image, BytesIO
        from base64 import b64decode

        for kind in ("PNG", "GIF", "JPEG"):
            with self.subTest(kind=kind):
                image = BytesIO()
                Image.new("RGB", (1000, 500)).save(image, kind)
                output = AttachmentService().decode(encode("image/" + kind.lower(), image))
                with Image.open(BytesIO(b64decode(output.split(",")[1]))) as result:
                    self.assertEqual(result.size, (320, 160))

    def test_repeated_publication(self) -> None:
        challenge = self.client.get("/captcha").json()
        key = challenge["id"]
        data = dict(
            id=key,
            code=store.get("challenge:" + key),
            name="Jane",
            email="j@example.com",
            body="Once",
        )

        def send() -> HttpResponse:
            return self.client.post(
                "/comments",
                data,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY="unique-retry-key-001",
                HTTP_AUTHORIZATION="Bearer " + challenge["token"],
            )

        first = send()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(send().json(), first.json())
        data["body"] = "Other"
        self.assertEqual(send().status_code, 409)
        self.assertEqual(self.client.get("/comments").json()["count"], 1)
