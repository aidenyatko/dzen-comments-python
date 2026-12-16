from __future__ import annotations
from typing import Any, Callable, Mapping
from django.db.models import QuerySet
from .validation import CommentPolicy, AttachmentService
from .contracts import Draft
import hashlib
import json
import re
from django.db import transaction, connection
from dataclasses import dataclass
import time
from django.db.models import Exists, OuterRef, BooleanField, Case, When, Value
from .models import Comment
from .validation import check


class CommentRepository:
    def __init__(self, model: type[Comment] = Comment) -> None:
        self.model = model

    def get(self, pk: int) -> Comment:
        return self.model.objects.get(pk=pk)

    def create(self, **fields: Any) -> Comment:
        return self.model.objects.create(**fields)

    def listing(self, query: Mapping[str, str]) -> dict[str, Any]:
        sort = query.get("sort", "created")
        direction = query.get("direction", "desc")
        page = int(query.get("page", 1))
        check(
            sort in ("name", "email", "created")
            and direction in ("asc", "desc")
            and 1 <= page <= 9999999
        )
        prefix = "-" if direction == "desc" else ""
        rows = self.public_rows()
        roots = rows.filter(root=None).order_by(prefix + sort, prefix + "id")
        items = list(roots[(page - 1) * 25 : page * 25])
        return {"count": roots.count(), "rows": items}

    def public_rows(self) -> QuerySet:
        return self.model.objects.annotate(
            file=Case(
                When(attachment="", then=Value(False)),
                default=Value(True),
                output_field=BooleanField(),
            ),
            hasReplies=Exists(self.model.objects.filter(parent_id=OuterRef("pk"))),
        ).values(
            "id", "name", "email", "home", "body", "created", "parent", "root", "file", "hasReplies"
        )

    def children(self, parent: int, before: str | None = None) -> dict[str, Any]:
        check(0 < parent <= 2147483647)
        rows = self.public_rows().filter(parent_id=parent)
        if before is not None:
            check(0 < int(before) <= 2147483647)
            rows = rows.filter(pk__lt=int(before))
        items = list(rows.order_by("-id")[:21])
        return {"rows": items[:20], "next": items[19]["id"] if len(items) > 20 else None}


class PublicationConflict(Exception):
    pass


def digest(values: list[object]) -> str:
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class ClientContext:
    author_id: int | None
    fingerprint: str
    device: str


class CommentService:
    def __init__(
        self, repository: CommentRepository, policy: CommentPolicy, files: AttachmentService
    ) -> None:
        self.repository = repository
        self.policy = policy
        self.files = files

    @transaction.atomic
    def publish(
        self,
        data: Draft,
        client: ClientContext,
        request_key: str | None,
        verify: Callable[[], None],
    ) -> Comment:
        key = payload_hash = None
        if request_key is not None:
            check(re.fullmatch("[A-Za-z0-9_-]{16,128}", request_key))
            key = digest([client.author_id, request_key])
            payload_hash = digest(
                [
                    data.get("name"),
                    data.get("email"),
                    data.get("home", ""),
                    data.get("body"),
                    data.get("parent"),
                    data.get("attachment", ""),
                ]
            )
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", [key])
            prior = (
                self.repository.model.objects.only("id", "publication_hash")
                .filter(publication_key=key)
                .first()
            )
            if prior:
                if prior.publication_hash != payload_hash:
                    raise PublicationConflict
                return prior
        verify()
        self.policy.validate(data)
        parent = data.get("parent")
        check(parent is None or type(parent) is int)
        target = self.repository.get(parent) if parent is not None else None
        return self.repository.create(
            publication_key=key,
            publication_hash=payload_hash,
            author_id=client.author_id,
            name=data["name"],
            email=data["email"],
            home=data.get("home", ""),
            body=data["body"],
            created=time.time_ns() // 1000000,
            parent=target,
            root=(target.root or target.pk) if target else None,
            ip=client.fingerprint,
            agent=client.device,
            attachment=self.files.decode(data.get("attachment")),
        )
