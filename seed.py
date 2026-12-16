import os
import psycopg
import redis

cache = redis.Redis(host="redis")
if os.getenv("TEST_DATA") != "disposable" or cache.get("worker"):
    raise SystemExit("Requires empty isolated database and stopped worker")
with psycopg.connect() as db:
    db.execute("LOCK TABLE comments IN EXCLUSIVE MODE")
    if db.execute("SELECT id FROM comments LIMIT 1").fetchone():
        raise SystemExit("Database is not empty")
    db.execute("""
    ALTER TABLE comments DISABLE TRIGGER USER;
    INSERT INTO comments(id,parent,root,name,email,home,body,created,ip,agent,attachment)
    SELECT i,
      CASE WHEN i%5<>1 THEN i-((i-1)%5) END,
      CASE WHEN i%5<>1 THEN i-((i-1)%5) END,
      'Visitor'||((i-1)%100000+1),
      'visitor'||((i-1)%100000+1)||'@example.org','',
      'Sample discussion entry '||i,1700000000000+i,'127.0.0.1','fixture',''
    FROM generate_series(1,1000000) AS sequence(i);
    SELECT setval(pg_get_serial_sequence('comments','id'),1000000);
    ALTER TABLE comments ENABLE TRIGGER USER;
    
    
  """)
    print(
        db.execute(
            "SELECT count(*), count(distinct name), count(*) filter(where parent is null) FROM comments"
        ).fetchone()
    )
cache.incr("generation")
