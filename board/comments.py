import hashlib
import json
import re
from django.db import transaction, connection
from dataclasses import dataclass
import time
from django.db.models import BooleanField, Case, When, Value
from .models import Comment
from .validation import check

class CommentRepository:
    def __init__(self, model=Comment):
        self.model = model

    def get(self, pk):
        return self.model.objects.get(pk=pk)

    def create(self, **fields):
        return self.model.objects.create(**fields)

    def listing(self, query):
        sort = query.get("sort", "created")
        direction = query.get("direction", "desc")
        page = int(query.get("page", 1))
        check(sort in ("name", "email", "created") and direction in ("asc", "desc") and 1 <= page <= 9999999)
        prefix = "-" if direction == "desc" else ""
        rows = self.model.objects.annotate(file=Case(When(attachment="", then=Value(False)), default=Value(True), output_field=BooleanField())).values("id","name","email","home","body","created","parent","root","file")
        roots = rows.filter(root=None).order_by(prefix+sort, prefix+"id")
        items = list(roots[(page-1)*25:page*25])
        replies = rows.filter(root__in=[r["id"] for r in items]).order_by("id")
        return {"count": roots.count(), "rows": items+list(replies)}


class PublicationConflict(Exception):
    pass

def digest(values):
    return hashlib.sha256(json.dumps(values, separators=(",",":")).encode()).hexdigest()

@dataclass(frozen=True)
class ClientContext:
    author_id: int | None
    fingerprint: str
    device: str

class CommentService:
    def __init__(self, repository, policy, files):
        self.repository = repository
        self.policy = policy
        self.files = files

    @transaction.atomic
    def publish(self, data, client: ClientContext, request_key, verify):
        key = payload_hash = None
        if request_key is not None:
            check(re.fullmatch("[A-Za-z0-9_-]{16,128}", request_key))
            key = digest([client.author_id, request_key])
            payload_hash = digest([data.get("name"),data.get("email"),data.get("home",""),
                data.get("body"),data.get("parent"),data.get("attachment","")])
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", [key])
            prior = self.repository.model.objects.only("id","publication_hash").filter(publication_key=key).first()
            if prior:
                if prior.publication_hash != payload_hash:
                    raise PublicationConflict
                return prior
        verify()
        self.policy.validate(data)
        parent = data.get("parent")
        check(parent is None or type(parent) is int)
        target = self.repository.get(parent) if parent is not None else None
        return self.repository.create(publication_key=key, publication_hash=payload_hash,author_id=client.author_id, name=data["name"], email=data["email"], home=data.get("home",""),
            body=data["body"], created=time.time_ns()//1000000, parent=target,
            root=(target.root or target.pk) if target else None, ip=client.fingerprint,
            agent=client.device, attachment=self.files.decode(data.get("attachment")))
