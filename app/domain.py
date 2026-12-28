import re
from enum import StrEnum


class DomainError(ValueError):
    pass


class TradeFlow(StrEnum):
    EXPORT = "export"
    IMPORT = "import"


class EmailAddress:
    PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    def __init__(self, value: str):
        normalized = value.strip().casefold()
        if not self.PATTERN.match(normalized):
            raise DomainError("email must be valid")
        self._value = normalized

    def __str__(self) -> str:
        return self._value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EmailAddress) and self._value == other._value

    def __hash__(self) -> int:
        return hash(self._value)


class PlainPassword:
    MINIMUM_LENGTH = 8

    def __init__(self, value: str):
        if len(value) < self.MINIMUM_LENGTH:
            raise DomainError("password must be at least 8 characters")
        self._value = value

    def reveal(self) -> str:
        return self._value


class NcmCode:
    PATTERN = re.compile(r"^\d{8}$")

    def __init__(self, value: str):
        normalized = value.strip()
        if not self.PATTERN.match(normalized):
            raise DomainError("ncm_code must contain exactly 8 digits")
        self._value = normalized

    def __str__(self) -> str:
        return self._value


class YearMonth:
    FIRST_YEAR = 1997
    LAST_YEAR = 2100

    def __init__(self, year: int, month: int):
        if year < self.FIRST_YEAR or year > self.LAST_YEAR:
            raise DomainError("year must be between 1997 and 2100")
        if month < 1 or month > 12:
            raise DomainError("month must be between 1 and 12")
        self._year = year
        self._month = month

    @property
    def year(self) -> int:
        return self._year

    @property
    def month(self) -> int:
        return self._month


class BrazilianState:
    CODES = frozenset([
        "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO",
        "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI",
        "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
    ])

    def __init__(self, value: str):
        normalized = value.strip().upper()
        if normalized not in self.CODES:
            raise DomainError("state_code must be a Brazilian UF")
        self._value = normalized

    def __str__(self) -> str:
        return self._value


class CountryCode:
    PATTERN = re.compile(r"^[A-Z]{3}$")

    def __init__(self, value: str):
        normalized = value.strip().upper()
        if not self.PATTERN.match(normalized):
            raise DomainError("country_code must be an ISO alpha-3 code")
        self._value = normalized

    def __str__(self) -> str:
        return self._value


class NonNegativeAmount:
    def __init__(self, value: int, field_name: str):
        if value < 0:
            raise DomainError(f"{field_name} must not be negative")
        self._value = value

    def value(self) -> int:
        return self._value
