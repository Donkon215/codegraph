"""Shared label formatting settings."""

PREFIX = "@"


def clean(value: str) -> str:
    return PREFIX + value.strip()
