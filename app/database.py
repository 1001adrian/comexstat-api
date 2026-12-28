from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, database_url: str):
        self._engine = create_engine(database_url, **self._engine_options(database_url))
        self._session_factory = sessionmaker(bind=self._engine, expire_on_commit=False)

    def _engine_options(self, database_url: str) -> dict:
        if database_url.startswith("sqlite"):
            return {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
        return {"pool_pre_ping": True, "hide_parameters": True}

    def create_tables(self) -> None:
        from app import models

        models.Base.metadata.create_all(bind=self._engine)

    def dispose(self) -> None:
        self._engine.dispose()

    def session(self):
        return self._session_factory()

    def is_reachable(self) -> bool:
        from sqlalchemy import text

        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            return False
        return True
