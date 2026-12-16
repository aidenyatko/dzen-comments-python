from typing import NotRequired, TypedDict


class Draft(TypedDict):
    name: str
    email: str
    body: str
    home: NotRequired[str]
    attachment: NotRequired[str]
    parent: NotRequired[int | None]
    id: NotRequired[str]
    code: NotRequired[str]
    member: NotRequired[bool]
    author_id: NotRequired[int | None]
