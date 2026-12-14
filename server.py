import os
import asyncio
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
from django.core.asgi import get_asgi_application

http = get_asgi_application()
from board.views import clients

async def application(scope, receive, send):
    if scope["type"] == "http":
        return await http(scope, receive, send)
    if scope["type"] != "websocket":
        raise NotImplementedError
    await receive()
    if scope["path"] != "/ws":
        return await send({"type": "websocket.close"})
    await send({"type": "websocket.accept"})
    event = asyncio.Event()
    clients.add(event)
    reader = asyncio.create_task(receive())
    try:
        while True:
            update = asyncio.create_task(event.wait())
            await asyncio.wait([reader, update], return_when=asyncio.FIRST_COMPLETED)
            if reader.done():
                if reader.result()["type"] == "websocket.disconnect":
                    break
                reader = asyncio.create_task(receive())
            if event.is_set():
                event.clear()
                await send({"type": "websocket.send", "text": "updated"})
            update.cancel()
    finally:
        clients.discard(event)
        reader.cancel()
        update.cancel()
