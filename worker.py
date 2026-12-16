from __future__ import annotations
from typing import Any
import json
import os
import time
from pathlib import Path
import pika
import psycopg
import redis


class EventWorker:
    queue = "comments.created"

    def __init__(self) -> None:
        self.cache = redis.Redis(host="redis")
        credentials = pika.PlainCredentials("board", os.environ["BROKER_PASSWORD"])
        self.connection = pika.BlockingConnection(
            pika.ConnectionParameters(
                "rabbit", credentials=credentials, connection_attempts=10, retry_delay=2
            )
        )
        self.publisher = self.connection.channel()
        self.publisher.queue_declare(queue=self.queue, durable=True)
        self.publisher.confirm_delivery()
        self.consumer = self.connection.channel()
        self.consumer.basic_qos(prefetch_count=1)
        self.consumer.basic_consume(self.queue, self.deliver)

    def deliver(
        self,
        channel: pika.adapters.blocking_connection.BlockingChannel,
        method: pika.spec.Basic.Deliver,
        properties: pika.BasicProperties,
        body: bytes,
    ) -> None:
        self.cache.eval(
            """
            if redis.call('SET', 'event:'..ARGV[1], '1', 'NX', 'EX', 86400) then
              redis.call('INCR','generation')
              redis.call('PUBLISH','updates',ARGV[2])
            end
            return 1
        """,
            0,
            str(json.loads(body)["id"]),
            body.decode(),
        )
        if method.delivery_tag is None:
            raise ValueError("Missing AMQP delivery tag")
        channel.basic_ack(method.delivery_tag)

    def run(self) -> None:
        with psycopg.connect(autocommit=True) as db:
            while True:
                rows = db.execute(
                    "SELECT c.id,c.parent,c.root FROM comment_events e JOIN comments c ON e.id=c.id ORDER BY e.id LIMIT 128"
                ).fetchall()
                for pk, parent, root in rows:
                    payload = json.dumps({"id": pk, "parent": parent, "root": root}).encode()
                    self.publisher.basic_publish(
                        "",
                        self.queue,
                        payload,
                        mandatory=True,
                        properties=pika.BasicProperties(delivery_mode=2, message_id=str(pk)),
                    )
                if rows:
                    db.execute(
                        "DELETE FROM comment_events WHERE id=ANY(%s)", ([row[0] for row in rows],)
                    )
                self.connection.process_data_events(time_limit=0.25)
                self.cache.set("worker", "ready", ex=15)
                Path("/tmp/ready").touch()


if __name__ == "__main__":
    EventWorker().run()
