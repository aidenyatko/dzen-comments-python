from django.test import TestCase
from django.core.cache import cache

class CommentTests(TestCase):
    def post(self, **fields):
        key = self.client.get("/captcha").json()["id"]
        data = dict(id=key, code=cache.get(key), name="Jane", email="j@example.com", body="Hello")
        return self.client.post("/comments", data | fields, content_type="application/json")

    def test_invalid(self):
        for body in ["<i>x", "<script>x</script>", '<a href="javascript:x">x</a>']:
            self.assertEqual(self.post(body=body).status_code, 400)
        self.assertEqual(self.post(code="").status_code, 400)

    def test_thread(self):
        root = self.post(body="<strong>Hello</strong>").json()["id"]
        self.assertEqual(self.post(parent=root, attachment="data:text/plain;base64,SGk=").status_code, 201)
        result = self.client.get("/comments").json()
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][1]["parent"], root)
        self.assertTrue(result["rows"][1]["file"])
        self.assertNotIn("ip", result["rows"][0])
