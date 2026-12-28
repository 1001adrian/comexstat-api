import pytest

from app.domain import BrazilianState, DomainError, EmailAddress, NcmCode, YearMonth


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
