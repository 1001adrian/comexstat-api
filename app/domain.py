import re
from dataclasses import dataclass, field
from enum import StrEnum

LARGEST_STORABLE_AMOUNT = 2**63 - 1


class DomainError(ValueError):
    pass


class TradeFlow(StrEnum):
    EXPORT = "export"
    IMPORT = "import"


def matching(pattern: re.Pattern, value: str, message: str) -> str:
    if not pattern.fullmatch(value):
        raise DomainError(message)
    return value


@dataclass(frozen=True)
class EmailAddress:
    PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().casefold()
        matching(self.PATTERN, normalized, "email must be valid")
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class PlainPassword:
    MINIMUM_LENGTH = 8

    value: str = field(repr=False)

    def __post_init__(self) -> None:
        if len(self.value) < self.MINIMUM_LENGTH:
            raise DomainError("password must be at least 8 characters")

    def reveal(self) -> str:
        return self.value


@dataclass(frozen=True)
class NcmCode:
    PATTERN = re.compile(r"[0-9]{8}")

    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip()
        matching(self.PATTERN, normalized, "ncm_code must contain exactly 8 digits")
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class YearMonth:
    FIRST_YEAR = 1997
    LAST_YEAR = 2100

    year: int
    month: int

    def __post_init__(self) -> None:
        if self.year < self.FIRST_YEAR or self.year > self.LAST_YEAR:
            raise DomainError("year must be between 1997 and 2100")
        if self.month < 1 or self.month > 12:
            raise DomainError("month must be between 1 and 12")


@dataclass(frozen=True)
class BrazilianState:
    FEDERATIVE_UNITS = frozenset(
        [
            "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO",
            "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI",
            "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
        ]
    )
    COMEXSTAT_SPECIAL_CODES = frozenset(["CB", "EX", "MN", "ND", "RE", "ZN", "ZZ"])

    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().upper()
        if normalized not in self.FEDERATIVE_UNITS | self.COMEXSTAT_SPECIAL_CODES:
            raise DomainError("state_code must be a Brazilian UF or a Comexstat special code")
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class CountryCode:
    PATTERN = re.compile(r"[A-Z]{3}")

    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().upper()
        matching(self.PATTERN, normalized, "country_code must be an ISO alpha-3 code")
        object.__setattr__(self, "value", normalized)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class NonNegativeAmount:
    value: int
    field_name: str = field(compare=False)

    def __post_init__(self) -> None:
        if self.value < 0:
            raise DomainError(f"{self.field_name} must not be negative")
        if self.value > LARGEST_STORABLE_AMOUNT:
            raise DomainError(f"{self.field_name} is too large")
