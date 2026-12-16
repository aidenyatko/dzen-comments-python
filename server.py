import asyncio
import json
import os
from collections import defaultdict

import redis.asyncio as redis
from redis.exceptions import RedisError
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
http = get_asgi_application()


class DiscussionHub:
    def __init__(self):
        self.channels = defaultdict(set)
        self.pending = defaultdict(set)
        self.timer = None
        self.ready = asyncio.Event()
        self.cache = redis.Redis(host="redis")

    async def listen(self):
        while True:
            try:
                async with self.cache.pubsub() as stream:
                    await stream.subscribe("updates")
                    await stream.get_message(timeout=5)
                    self.ready.set()
                    async for item in stream.listen():
                        if item["type"] != "message":
                            continue
                        event = json.loads(item["data"])
                        root = event["root"] or 0
                        if root in self.channels:
                            self.pending[root].add(event["parent"] or 0)
                            if self.timer is None:
                                self.timer = asyncio.get_running_loop().call_later(0.3, self.flush)
            except (RedisError, ValueError, TypeError):
                self.ready.clear()
                await asyncio.sleep(1)

    def flush(self):
        self.timer = None
        for root, parents in self.pending.items():
            message = json.dumps({"root":root,"parents":list(parents)})
            for queue in self.channels.get(root, ()):
                if queue.full():
                    queue.get_nowait()
                    queue.put_nowait(None)
                else:
                    queue.put_nowait(message)
        self.pending.clear()

    async def connect(self, receive, send):
        queue = asyncio.Queue(maxsize=16)
        joined = set()
        def subscribe(roots):
            for root in joined - roots:
                self.channels[root].discard(queue)
                if not self.channels[root]:
                    del self.channels[root]
            for root in roots - joined:
                self.channels[root].add(queue)
            joined.clear()
            joined.update(roots)

        await self.ready.wait()
        await send({"type":"websocket.accept"})
        subscribe({0})
        async def forward():
            while True:
                message = await queue.get()
                if message is None:
                    await send({"type":"websocket.close","code":1013})
                    return
                await asyncio.wait_for(send({"type":"websocket.send", "text":message}),10)

        async def watch():
            while True:
                event = await receive()
                if event["type"] == "websocket.disconnect":
                    return
                try:
                    text = event.get("text","")
                    if len(text)>1024:
                        raise ValueError
                    data = json.loads(text)
                    roots = data["roots"]
                    if not isinstance(roots,list) or len(roots)>25 or not all(type(i) is int and i>0 for i in roots):
                        raise ValueError
                    subscribe(set(roots) | ({0} if data.get("listing") else set()))
                except (TypeError, KeyError, ValueError):
                    await send({"type":"websocket.close","code":1008})
                    return

        tasks = [asyncio.create_task(forward()), asyncio.create_task(watch())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            subscribe(set())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


hub = DiscussionHub()

async def application(scope, receive, send):
    if scope["type"] == "http":
        return await http(scope,receive,send)
    if scope["type"] == "lifespan":
        await receive()
        listener = asyncio.create_task(hub.listen())
        await send({"type":"lifespan.startup.complete"})
        await receive()
        listener.cancel()
        await asyncio.gather(listener,return_exceptions=True)
        await hub.cache.aclose()
        return await send({"type":"lifespan.shutdown.complete"})
    await receive()
    if scope["path"] != "/ws":
        return await send({"type":"websocket.close"})
    await hub.connect(receive,send)
