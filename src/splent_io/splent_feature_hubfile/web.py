"""Who makes the current request, for the services, which do not read it."""

from typing import NamedTuple

from flask import request
from flask_login import current_user


class Visitor(NamedTuple):
    """Who opens or downloads a file: their account, None without one, and
    the cookie that tells them apart, None on their first visit."""

    user_id: int | None
    cookie: str | None


def signed_in_id() -> int | None:
    return current_user.id if current_user.is_authenticated else None


def current_visitor(cookie_name: str) -> Visitor:
    return Visitor(signed_in_id(), request.cookies.get(cookie_name))
