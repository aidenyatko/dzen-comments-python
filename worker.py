import os
import time
from pathlib import Path
import pika
import psycopg
import redis

class EventWorker:
    queue = "comments.created"

    def __init__(self):
        self.cache = redis.Redis(host="redis")
        credentials = pika.PlainCredentials("board", os.environ["BROKER_PASSWORD"])
        self.connection = pika.BlockingConnection(pika.ConnectionParameters("rabbit", credentials=credentials,
            connection_attempts=10, retry_delay=2))
        self.publisher = self.connection.channel()
        self.publisher.queue_declare(queue=self.queue, durable=True)
        self.publisher.confirm_delivery()
        self.consumer = self.connection.channel()
        self.consumer.basic_qos(prefetch_count=1)
        self.consumer.basic_consume(self.queue, self.deliver)

    def deliver(self, channel, method, properties, body):
        self.cache.eval("""
            if redis.call('SET', 'event:'..ARGV[1], '1', 'NX', 'EX', 86400) then
              redis.call('INCR','generation')
              redis.call('PUBLISH','updates',ARGV[1])
            end
            return 1
        """, 0, body)
        channel.basic_ack(method.delivery_tag)

    def run(self):
        with psycopg.connect(autocommit=True) as db:
            while True:
                rows = db.execute("SELECT id FROM comment_events ORDER BY id LIMIT 128").fetchall()
                for (pk,) in rows:
                    self.publisher.basic_publish("", self.queue, str(pk).encode(), mandatory=True,
                        properties=pika.BasicProperties(delivery_mode=2, message_id=str(pk)))
                if rows:
                    db.execute("DELETE FROM comment_events WHERE id=ANY(%s)", ([row[0] for row in rows],))
                self.connection.process_data_events(time_limit=0.25)
                self.cache.set("worker", "ready", ex=15)
                Path("/tmp/ready").touch()

if __name__ == "__main__":
    EventWorker().run()
