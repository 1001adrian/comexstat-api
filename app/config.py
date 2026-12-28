import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql+psycopg://comexstat:comexstat@localhost:5432/comexstat",
            ),
            jwt_secret=os.environ.get("JWT_SECRET", "development-only-secret-change-me"),
        )
