"""RN-22: ``Idempotency-Key`` for the endpoints that change state (ADR-0013).

- `is_valid_idempotency_key`: the format of a key (1 to 128 characters from 0x21 to 0x7E).
- `request_fingerprint`: the identity of a request ("same body" in RN-22).
- `RunIdempotently`: claims the key in the transaction of the effect, runs the effect and
  stores its response, or replays the response already stored for the key.

Framework free: the API turns requests into `IdempotentRequest` and the stored bytes into
HTTP responses.
"""

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from conciliacao.application.ports import StoredResponse, UnitOfWork
from conciliacao.domain.errors import ConflictingRecordError, IdempotencyKeyReusedError

MAX_IDEMPOTENCY_KEY_LENGTH = 128
"""Maximum length of an ``Idempotency-Key``, in characters (RN-22)."""

_FIRST_ALLOWED = 0x21  # "!"; the space (0x20) is not allowed
_LAST_ALLOWED = 0x7E  # "~"


def is_valid_idempotency_key(key: str) -> bool:
    """Whether `key` has 1 to 128 printable ASCII characters, 0x21 to 0x7E (RN-22).

    The space is left out: HTTP drops spaces at the edges of a header value, so a key with
    them could not be told apart from the trimmed one.
    """
    return 1 <= len(key) <= MAX_IDEMPOTENCY_KEY_LENGTH and all(
        _FIRST_ALLOWED <= ord(char) <= _LAST_ALLOWED for char in key
    )


def request_fingerprint(
    media_type: str, query: Iterable[tuple[str, str]], body: bytes | bytearray
) -> str:
    """SHA-256 (lowercase hex) identifying a request for RN-22.

    Canonical serialization: one line of JSON with the media type and the query pairs, then a
    line feed, then the body bytes exactly as received::

        {"media_type":"text/csv","query":[["batch_type","settlements"],["source","A"]]}\\n<body>

    The JSON has sorted keys, no spaces and ``ensure_ascii``, so it is pure ASCII and never
    holds a raw line feed: the first line feed always ends it, and no query value can be
    mistaken for body bytes. The query pairs are sorted, so their order does not matter.

    Args:
        media_type: Media type already normalized by the caller (lowercase, no parameters).
        query: Query parameters as decoded pairs (``%61`` already turned into ``a``).
        body: The body bytes.
    """
    header = json.dumps(
        {"media_type": media_type, "query": sorted([name, value] for name, value in query)},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(header.encode("ascii"))
    digest.update(b"\n")
    digest.update(body)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class IdempotentRequest:
    """A request with an ``Idempotency-Key`` (RN-22).

    Attributes:
        route: Scope of the key: method and concrete path, e.g. ``POST /batches`` (ADR-0018).
        key: The key, already checked by `is_valid_idempotency_key`.
        request_hash: `request_fingerprint` of the request.
    """

    route: str
    key: str
    request_hash: str


type Effect = Callable[[UnitOfWork], StoredResponse]
"""Runs the effect inside the given open unit of work (without committing) and returns the
response to answer and store."""

type ConflictResponse = Callable[[ConflictingRecordError], StoredResponse]
"""Builds the 409 response of a `ConflictingRecordError` (RN-21), to answer and store."""


class RunIdempotently:
    """Run an effect at most once per ``Idempotency-Key`` of a route (RN-22, ADR-0013).

    In one unit of work:

    1. The key is claimed (`IdempotencyKeyRepository.claim`). A concurrent request with the
       same key waits there until this transaction ends.
    2. Claimed: the effect runs inside a savepoint. A `ConflictingRecordError` undoes the
       savepoint (the whole effect, RN-21) and its 409 response comes from `on_conflict`.
       The response is stored for the key and everything is committed together.
    3. Not claimed (the key was committed by another request): with the same request hash
       the stored response is returned, without running the effect; with another hash,
       `IdempotencyKeyReusedError` is raised and nothing is written.

    Any other exception propagates and rolls back everything, the claim included, so the
    key can be used again.
    """

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(
        self, request: IdempotentRequest, effect: Effect, on_conflict: ConflictResponse
    ) -> StoredResponse:
        """Run `effect` once for `request` and return its response, or replay it.

        Raises:
            IdempotencyKeyReusedError: The key was used on the route by another request.
        """
        with self._uow as uow:
            keys = uow.idempotency_keys
            if not keys.claim(request.route, request.key, request.request_hash):
                return self._replay(uow, request)
            try:
                with uow.savepoint():
                    response = effect(uow)
            except ConflictingRecordError as error:
                response = on_conflict(error)
            keys.complete(request.route, request.key, response)
            uow.commit()
        return response

    @staticmethod
    def _replay(uow: UnitOfWork, request: IdempotentRequest) -> StoredResponse:
        stored = uow.idempotency_keys.find(request.route, request.key)
        if stored is None:
            # Keys are never deleted (RN-22): a key that cannot be claimed nor read means the
            # repository is broken, not a business situation. The key is not quoted.
            raise RuntimeError(
                f"idempotency key of {request.route} reported as taken but not found"
            )
        if stored.request_hash != request.request_hash:
            raise IdempotencyKeyReusedError
        if stored.response is None:
            raise RuntimeError(f"idempotency key of {request.route} has no stored response")
        return stored.response
