from __future__ import annotations
from typing import Any
from email.message import Message
import json
import os
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from websockets.sync.client import connect
import psycopg

if os.environ.get("TEST_DATA") != "disposable":
    raise SystemExit("Use an isolated database")


def request(
    path: str, data: dict[str, Any] | None = None, token: str | None = None
) -> tuple[int, dict[str, Any], Message]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(
        "http://localhost:8000" + path,
        headers=headers,
        data=json.dumps(data).encode() if data is not None else None,
    )
    try:
        with urlopen(req, timeout=10) as response:
            return response.status, json.load(response), response.headers
    except HTTPError as error:
        return error.code, json.load(error), error.headers


status, challenge, headers = request("/captcha")
body = {"id": challenge["id"], "code": "00000"}
token = challenge["token"]
assert request("/comments", body, token + "bad")[0] == 401
assert request("/comments", {"id": "wrong"}, token)[0] == 401
assert request("/comments", body, token)[0] == 400
assert request("/comments", body, token)[0] == 401
count = request("/comments")[1]["count"]
assert request("/comments")[2]["X-Cache"] == "HIT"
with connect("ws://127.0.0.1:8000/ws") as socket:
    with psycopg.connect() as db:
        db.execute("""INSERT INTO comments(name,email,home,body,created,ip,agent,attachment)
            VALUES('Tester','test@example.org','','Hello',123,'127.0.0.1','test','')""")
    assert json.loads(socket.recv(timeout=15))["root"] == 0
assert request("/comments")[1]["count"] == count + 1
feed = request("/graphql", {"query": "{threads(first:1){items{id body}}}"})[1]
item = feed["data"]["threads"]["items"][0]
assert item["body"] == "Hello"
assert request("/graphql", {"query": "{replies(parent:" + item["id"] + "){items{id}}}"})[0] == 200
assert request("/graphql", {"query": "{threads(first:51){next}}"})[0] == 400
assert request("/graphql", {"query": "{threads{items{ip}}}"})[0] == 400
print("Django JWT, cache, RabbitMQ, WebSocket and GraphQL OK")
