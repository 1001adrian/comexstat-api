import threading
import time
from collections.abc import Callable

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(
        self,
        database_url: str,
        health_cache_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        if health_cache_seconds < 0:
            raise ValueError("health_cache_seconds must not be negative")
        self._engine = create_engine(database_url, **self._engine_options(database_url))
        self._session_factory = sessionmaker(bind=self._engine, expire_on_commit=False)
        self._health_cache_seconds = health_cache_seconds
        self._clock = clock
        self._health_lock = threading.Lock()
        self._health_checked_at: float | None = None
        self._health_result = False

    def _engine_options(self, database_url: str) -> dict:
        if database_url.startswith("sqlite"):
            return {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
        return {"pool_pre_ping": True, "hide_parameters": True}

    def dispose(self) -> None:
        self._engine.dispose()

    def session(self):
        return self._session_factory()

    def is_reachable(self) -> bool:
        with self._health_lock:
            now = self._clock()
            if (
                self._health_checked_at is not None
                and now - self._health_checked_at < self._health_cache_seconds
            ):
                return self._health_result
            self._health_result = self._probe_database()
            self._health_checked_at = self._clock()
            return self._health_result

    def _probe_database(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            return False
        return True
