from alembic import command
from sqlalchemy import create_engine, inspect

from app.migrations import alembic_config


def table_names(database_url):
    engine = create_engine(database_url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_migrations_build_the_schema_without_drift(database_url):
    config = alembic_config(database_url)
    assert {"users", "trade_records", "alembic_version"} <= table_names(database_url)
    command.check(config)


def test_downgrade_to_base_removes_the_schema(database_url):
    config = alembic_config(database_url)
    try:
        command.downgrade(config, "base")
        assert not {"users", "trade_records"} & table_names(database_url)
    finally:
        command.upgrade(config, "head")
    assert {"users", "trade_records"} <= table_names(database_url)
