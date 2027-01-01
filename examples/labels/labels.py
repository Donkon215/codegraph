"""User-facing label formats."""

from cleanups import clean


def title(value: str) -> str:
    return clean(value).title()


def caption(value: str) -> str:
    return clean(value).lower()


def tag(value: str) -> str:
    return clean(value).upper()
