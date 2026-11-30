"""Deterministic identifier generator for tests: sequential, yet valid UUID4 values."""

from uuid import UUID


class SequentialIdGenerator:
    """`IdGenerator` returning ``UUID(int=n, version=4)`` for n = `start`, `start` + 1, ...

    The version and variant bits are set as in a random UUID4, so the values have the
    format of production identifiers (e.g. ``00000000-0000-4000-8000-000000000001``).
    """

    def __init__(self, start: int = 1) -> None:
        self._next = start

    def new_id(self) -> UUID:
        value = UUID(int=self._next, version=4)
        self._next += 1
        return value
