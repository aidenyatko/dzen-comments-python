import asyncio
import os
import redis.asyncio as redis
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
http = get_asgi_application()
cache = redis.Redis(host="redis", max_connections=1000)

async def application(scope, receive, send):
    if scope["type"] == "http":
        return await http(scope, receive, send)
    if scope["type"] != "websocket":
        raise NotImplementedError
    await receive()
    if scope["path"] != "/ws":
        return await send({"type":"websocket.close"})
    async with cache.pubsub() as stream:
        await stream.subscribe("updates")
        await stream.get_message(timeout=5)
        await send({"type":"websocket.accept"})
        async def forward():
            async for item in stream.listen():
                if item["type"] == "message":
                    await send({"type":"websocket.send", "text":"updated"})
        async def disconnect():
            while (await receive())["type"] != "websocket.disconnect":
                pass
        tasks = [asyncio.create_task(forward()), asyncio.create_task(disconnect())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
