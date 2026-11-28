"""PostgreSQL persistence: SQLAlchemy models, Alembic schema and domain <-> model mappers.

ORM models never leave the infrastructure layer: every entity crosses this boundary through
the explicit mappers in `conciliacao.infrastructure.db.mappers`, which rebuild domain objects
with their constructors so that data loaded from the database is revalidated.

Ordering and collation (RN-16): the deterministic order of reconciliation results comes from
the domain, which sorts by `MatchKey` with plain `str` comparison (code point order) in
`conciliacao.domain.matching.match_by_key`. The database is not relied upon for ordering, so
the schema does not depend on the server collation and no column uses ``COLLATE "C"``.
The repositories keep it that way: they read in surrogate primary key order (insertion order)
and never assume an ``ORDER BY`` on text columns matches the domain order.

The schema is created and evolved only by the Alembic migrations in the top-level
``migrations/`` directory (ADR-0003); ``metadata.create_all()`` is not used outside tests.
"""
