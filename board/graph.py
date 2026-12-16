from __future__ import annotations
from typing import Any
from django.db.models import QuerySet
from graphql import GraphQLResolveInfo
from graphql import build_schema, parse, execute_sync, validate, GraphQLError
from django.http import JsonResponse
from django.db.models import BooleanField, Case, Value, When
from .models import Comment

schema = build_schema("""
  type Comment {
    id: ID!
    parent: ID
    root: ID
    name: String!
    email: String!
    home: String!
    body: String!
    created: Float!
    file: Boolean!
  }
  type Connection {
    items: [Comment!]!
    next: ID
  }
  type Query {
    threads(before: ID, first: Int = 25): Connection!
    replies(parent: ID!, before: ID, first: Int = 25): Connection!
    comment(id: ID!): Comment
  }
""")


class DiscussionQueries:
    def rows(self) -> QuerySet:
        return Comment.objects.annotate(
            file=Case(
                When(attachment="", then=Value(False)),
                default=Value(True),
                output_field=BooleanField(),
            )
        ).values("id", "parent", "root", "name", "email", "home", "body", "created", "file")

    @staticmethod
    def key(value: str) -> int:
        if not str(value).isdigit() or not 0 < int(value) <= 2147483647:
            raise GraphQLError("Invalid identifier")
        return int(value)

    def page(self, parent: int | None, before: str | None, first: int) -> dict[str, Any]:
        if not first or not 1 <= first <= 50:
            raise GraphQLError("Request between 1 and 50 items")
        rows = self.rows().filter(parent_id=parent)
        if before is not None:
            rows = rows.filter(id__lt=self.key(before))
        items = list(rows.order_by("-id")[: first + 1])
        return {
            "items": items[:first],
            "next": items[first - 1]["id"] if len(items) > first else None,
        }

    def threads(
        self, info: GraphQLResolveInfo, before: str | None = None, first: int = 25
    ) -> dict[str, Any]:
        return self.page(None, before, first)

    def replies(
        self, info: GraphQLResolveInfo, parent: str, before: str | None = None, first: int = 25
    ) -> dict[str, Any]:
        return self.page(self.key(parent), before, first)

    def comment(self, info: GraphQLResolveInfo, id: str) -> dict[str, Any] | None:
        return self.rows().filter(pk=self.key(id)).first()


def graphql_view(data: dict[str, Any]) -> JsonResponse:
    try:
        query = data["query"]
        if len(query) > 4096 or "..." in query:
            raise ValueError
        document = parse(query, max_tokens=400)
        if len(document.definitions) != 1 or validate(schema, document):
            raise ValueError

        def count(node: Any) -> int:
            if not getattr(node, "selection_set", None):
                return 1
            return 1 + sum(count(child) for child in node.selection_set.selections)

        if count(document.definitions[0]) > 41:
            raise ValueError
        response = execute_sync(
            schema,
            document,
            root_value=DiscussionQueries(),
            variable_values=data.get("variables"),
            operation_name=data.get("operationName"),
        )
        if response.errors:
            raise ValueError
        return JsonResponse(response.formatted)
    except (KeyError, TypeError, ValueError, GraphQLError):
        return JsonResponse({"errors": [{"message": "Invalid query"}]}, status=400)
