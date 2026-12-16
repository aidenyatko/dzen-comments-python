from __future__ import annotations
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from django.http import HttpRequest, JsonResponse
import base64
import json
import os
import re
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import psycopg


class CommentIndex:
    @staticmethod
    def call(
        path: str = "", method: str = "GET", payload: str | dict[str, Any] | None = None
    ) -> dict[str, Any]:
        auth = base64.b64encode(("elastic:" + os.environ["SEARCH_PASSWORD"]).encode()).decode()
        bulk = isinstance(payload, str)
        headers = {
            "Authorization": "Basic " + auth,
            "Content-Type": "application/x-ndjson" if bulk else "application/json",
        }
        data = (
            (payload if isinstance(payload, str) else json.dumps(payload)).encode()
            if payload is not None
            else None
        )
        req = Request(
            "http://elastic:9200/discussion" + path, data=data, method=method, headers=headers
        )
        with urlopen(req, timeout=12) as response:
            return {} if method == "HEAD" else json.load(response)

    def create(self, db: psycopg.Connection) -> None:
        try:
            self.call(method="HEAD")
        except HTTPError as error:
            if error.code != 404:
                raise
            self.call(
                "",
                "PUT",
                {
                    "settings": {"number_of_replicas": 0},
                    "mappings": {
                        "dynamic": "strict",
                        "properties": {"body": {"type": "text"}, "name": {"type": "text"}},
                    },
                },
            )
            db.execute(
                "INSERT INTO search_queue(id) SELECT id FROM comments ON CONFLICT DO NOTHING"
            )

    def sync(self, db: psycopg.Connection) -> bool:
        rows = db.execute("""SELECT q.id,q.version,c.name,c.body FROM search_queue q
            LEFT JOIN comments c ON c.id=q.id ORDER BY q.id LIMIT 250""").fetchall()
        if not rows:
            return False
        lines: list[dict[str, Any]] = []
        for pk, version, name, body in rows:
            if body is None:
                lines.append({"delete": {"_id": str(pk)}})
            else:
                lines.extend(
                    [
                        {"index": {"_id": str(pk)}},
                        {"name": name, "body": re.sub("<[^>]+>", " ", body)},
                    ]
                )
        result = self.call("/_bulk", "POST", "".join(json.dumps(item) + "\n" for item in lines))
        for item in result["items"]:
            action, meta = next(iter(item.items()))
            if meta["status"] >= 300 and not (action == "delete" and meta["status"] == 404):
                raise RuntimeError("Indexing failed")
        db.execute(
            """DELETE FROM search_queue q USING unnest(%s::int[],%s::bigint[]) AS sent(id,version)
            WHERE q.id=sent.id AND q.version=sent.version""",
            ([r[0] for r in rows], [r[1] for r in rows]),
        )
        return True

    def run(self) -> None:
        with psycopg.connect(autocommit=True) as db:
            self.create(db)
            while True:
                if not self.sync(db):
                    time.sleep(0.75)

    def query(self, request: HttpRequest) -> JsonResponse:
        from django.http import JsonResponse
        from .graph import DiscussionQueries

        term = request.GET.get("q", "").strip()
        page = request.GET.get("page", "1")
        if (
            not term
            or len(term) > 150
            or not re.fullmatch("[0-9]{1,3}", page)
            or not 1 <= int(page) <= 400
        ):
            return JsonResponse({"error": "Check search terms and page"}, status=400)
        try:
            result = self.call(
                "/_search",
                "POST",
                {
                    "_source": False,
                    "from": (int(page) - 1) * 25,
                    "size": 25,
                    "query": {
                        "multi_match": {
                            "query": term,
                            "fields": ["body", "name^2"],
                            "operator": "and",
                        }
                    },
                },
            )
        except (OSError, ValueError):
            return JsonResponse({}, status=503)
        ids = [int(hit["_id"]) for hit in result["hits"]["hits"]]
        rows = {row["id"]: row for row in DiscussionQueries().rows().filter(id__in=ids)}
        return JsonResponse(
            {
                "count": min(result["hits"]["total"]["value"], 10000),
                "rows": [rows[pk] for pk in ids if pk in rows],
            }
        )


if __name__ == "__main__":
    CommentIndex().run()
