import os
from dataclasses import dataclass, field

DEFAULT_DATABASE_URL = "postgresql+psycopg://comexstat:comexstat@localhost:5432/comexstat"
MINIMUM_SECRET_BYTES = 32
PUBLISHED_SECRETS = frozenset(
    {
        "change-me-to-a-long-random-secret",
        "development-only-secret-change-me",
        "development-only-secret-change-me-32chars",
    }
)


class ConfigurationError(RuntimeError):
    pass


def database_url_from_environment() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str = field(repr=False)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    def __post_init__(self) -> None:
        if len(self.jwt_secret.encode()) < MINIMUM_SECRET_BYTES:
            raise ConfigurationError("JWT_SECRET is required and must have at least 32 bytes")
        if self.jwt_secret in PUBLISHED_SECRETS:
            raise ConfigurationError("JWT_SECRET must not be a value published in the repository")

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            database_url=database_url_from_environment(),
            jwt_secret=os.environ.get("JWT_SECRET", ""),
        )
