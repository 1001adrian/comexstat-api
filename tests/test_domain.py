from dataclasses import FrozenInstanceError

import pytest

from app.domain import (
    BrazilianState,
    CountryCode,
    DomainError,
    EmailAddress,
    NcmCode,
    NonNegativeAmount,
    PlainPassword,
    YearMonth,
)


def test_email_is_normalized():
    assert str(EmailAddress("  Adrian@Example.COM ")) == "adrian@example.com"


def test_invalid_email_is_rejected():
    with pytest.raises(DomainError):
        EmailAddress("not-an-email")


def test_ncm_code_requires_eight_digits():
    assert str(NcmCode("09012100")) == "09012100"
    with pytest.raises(DomainError):
        NcmCode("0901210")


def test_year_month_rejects_invalid_month():
    with pytest.raises(DomainError):
        YearMonth(2026, 13)


def test_brazilian_state_accepts_uf_and_rejects_unknown():
    assert str(BrazilianState("df")) == "DF"
    with pytest.raises(DomainError):
        BrazilianState("XX")
    with pytest.raises(DomainError):
        BrazilianState("ZZ")


@pytest.mark.parametrize("code", ["ND", "EX", "ZN", "RE", "MN", "CB", "ED"])
def test_brazilian_state_accepts_comexstat_special_codes(code):
    assert str(BrazilianState(code.lower())) == code


@pytest.mark.parametrize(
    "first, second",
    [
        (EmailAddress("A@example.com"), EmailAddress("a@example.com")),
        (NcmCode("02023000"), NcmCode(" 02023000 ")),
        (YearMonth(2026, 11), YearMonth(2026, 11)),
        (BrazilianState("df"), BrazilianState("DF")),
        (CountryCode("ury"), CountryCode("URY")),
        (NonNegativeAmount(1, "a"), NonNegativeAmount(1, "b")),
        (PlainPassword("12345678"), PlainPassword("12345678")),
    ],
)
def test_value_objects_compare_by_value(first, second):
    assert first == second
    assert hash(first) == hash(second)


@pytest.mark.parametrize(
    "value_object",
    [
        EmailAddress("a@example.com"),
        NcmCode("02023000"),
        BrazilianState("DF"),
        CountryCode("URY"),
        NonNegativeAmount(1, "a"),
        PlainPassword("12345678"),
    ],
)
def test_value_objects_are_immutable(value_object):
    with pytest.raises(FrozenInstanceError):
        value_object.value = "changed"


def test_year_month_is_immutable():
    with pytest.raises(FrozenInstanceError):
        YearMonth(2026, 11).month = 12


def test_password_is_not_exposed_by_repr():
    assert "12345678" not in repr(PlainPassword("12345678"))


def test_ncm_code_rejects_non_ascii_digits():
    with pytest.raises(DomainError):
        NcmCode("\u0661" * 8)


def test_amount_larger_than_the_column_is_rejected():
    with pytest.raises(DomainError):
        NonNegativeAmount(2**63, "net_weight_kg")
