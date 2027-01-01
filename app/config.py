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


def normalized_database_url(database_url: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url[len(prefix) :]
    return database_url


def database_url_from_environment() -> str:
    return normalized_database_url(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))


def positive_int_from_environment(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigurationError(f"{name} must be a positive integer") from error
    if value < 1:
        raise ConfigurationError(f"{name} must be a positive integer")
    return value


def bool_from_environment(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in ("true", "1", "yes", "on"):
        return True
    if normalized in ("false", "0", "no", "off"):
        return False
    raise ConfigurationError(f"{name} must be a boolean (true/false)")


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str = field(repr=False)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    login_account_max_attempts: int = 5
    login_account_window_seconds: int = 900
    login_ip_max_attempts: int = 30
    login_ip_window_seconds: int = 900
    register_ip_max_attempts: int = 10
    register_ip_window_seconds: int = 3600
    global_ip_max_requests: int = 300
    global_ip_window_seconds: int = 60
    authenticated_user_max_requests: int = 300
    authenticated_user_window_seconds: int = 60
    block_scanner_user_agents: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "database_url", normalized_database_url(self.database_url))
        if len(self.jwt_secret.encode()) < MINIMUM_SECRET_BYTES:
            raise ConfigurationError("JWT_SECRET is required and must have at least 32 bytes")
        if self.jwt_secret in PUBLISHED_SECRETS:
            raise ConfigurationError("JWT_SECRET must not be a value published in the repository")
        rate_limits = (
            self.login_account_max_attempts,
            self.login_account_window_seconds,
            self.login_ip_max_attempts,
            self.login_ip_window_seconds,
            self.register_ip_max_attempts,
            self.register_ip_window_seconds,
            self.global_ip_max_requests,
            self.global_ip_window_seconds,
            self.authenticated_user_max_requests,
            self.authenticated_user_window_seconds,
        )
        if any(value < 1 for value in rate_limits):
            raise ConfigurationError("rate limit settings must be positive integers")

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            database_url=database_url_from_environment(),
            jwt_secret=os.environ.get("JWT_SECRET", ""),
            login_account_max_attempts=positive_int_from_environment(
                "LOGIN_ACCOUNT_MAX_ATTEMPTS", 5
            ),
            login_account_window_seconds=positive_int_from_environment(
                "LOGIN_ACCOUNT_WINDOW_SECONDS", 900
            ),
            login_ip_max_attempts=positive_int_from_environment("LOGIN_IP_MAX_ATTEMPTS", 30),
            login_ip_window_seconds=positive_int_from_environment(
                "LOGIN_IP_WINDOW_SECONDS", 900
            ),
            register_ip_max_attempts=positive_int_from_environment(
                "REGISTER_IP_MAX_ATTEMPTS", 10
            ),
            register_ip_window_seconds=positive_int_from_environment(
                "REGISTER_IP_WINDOW_SECONDS", 3600
            ),
            global_ip_max_requests=positive_int_from_environment(
                "GLOBAL_IP_MAX_REQUESTS", 300
            ),
            global_ip_window_seconds=positive_int_from_environment(
                "GLOBAL_IP_WINDOW_SECONDS", 60
            ),
            authenticated_user_max_requests=positive_int_from_environment(
                "AUTHENTICATED_USER_MAX_REQUESTS", 300
            ),
            authenticated_user_window_seconds=positive_int_from_environment(
                "AUTHENTICATED_USER_WINDOW_SECONDS", 60
            ),
            block_scanner_user_agents=bool_from_environment(
                "BLOCK_SCANNER_USER_AGENTS", True
            ),
        )
