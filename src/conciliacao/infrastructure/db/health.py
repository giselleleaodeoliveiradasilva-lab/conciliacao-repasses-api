"""`DatabaseProbe` on SQLAlchemy: ``SELECT 1`` for the readiness check (ADR-0021)."""

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.ports import DatabaseUnavailableError


class SqlAlchemyDatabaseProbe:
    """Pings the database through a new session of `session_factory`."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def ping(self) -> None:
        """Run ``SELECT 1`` in a session that is closed (and rolled back) right after.

        Raises:
            DatabaseUnavailableError: SQLAlchemy raised an error (connection refused,
                authentication, timeout...). Only the type of that error is kept; it is not
                chained, so its message (host, user, SQL) never reaches a log or a response.
        """
        try:
            with self._session_factory() as session:
                session.execute(text("SELECT 1")).scalar_one()
        except SQLAlchemyError as error:
            cause_type = f"{type(error).__module__}.{type(error).__qualname__}"
            raise DatabaseUnavailableError(cause_type) from None
