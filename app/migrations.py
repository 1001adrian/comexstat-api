from pathlib import Path

from alembic.config import Config

from app.config import normalized_database_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def alembic_config(database_url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["database_url"] = normalized_database_url(database_url)
    return config
