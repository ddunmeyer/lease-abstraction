"""Unit tests for the post-masking regex backstop (all numbers below are synthetic)."""
import pytest

from common.pii_regex import aba_ok, find_pii, luhn_ok, mask_eins


def types(text):
    return sorted({f.type for f in find_pii(text)})


# ---------------------------------------------------------------- SSN
@pytest.mark.parametrize("text", [
    "Guarantor SSN: 078-05-1120.",
    "social security number 078 05 1120",
    "SSN 078051120",
    "Social Security No. 219-09-9999 on file",
])
def test_ssn_found(text):
    assert "SSN" in types(text)


@pytest.mark.parametrize("text", [
    "Phone (312) 555-0147",
    "Call 312-555-0147 for maintenance",
    "Invalid area 000-12-3456 and 666-12-3456 and 900-12-3456",
    "Zip 60173-4421",
    "Lease dated 2026-01-15",
])
def test_ssn_not_found(text):
    assert "SSN" not in types(text)


# ---------------------------------------------------------------- routing numbers (ABA checksum)
def test_aba_checksum():
    assert aba_ok("011000015")      # Federal Reserve Bank of Boston (public)
    assert aba_ok("021000021")      # well-known public routing number
    assert not aba_ok("123456789")  # fails prefix/checksum
    assert not aba_ok("021000022")  # checksum off by one


def test_routing_found_and_random_nine_digits_ignored():
    assert "BANK_ROUTING" in types("Wire to routing 021000021 please")
    assert "BANK_ROUTING" not in types("Parcel 123456789")


# ---------------------------------------------------------------- bank account near keyword
@pytest.mark.parametrize("text", [
    "Account No. 4401 2293 8812",
    "acct #000123456789",
    "deposit to a/c 98765432",
    "Bank account number: 1234-5678-90",
])
def test_account_found(text):
    assert "BANK_ACCOUNT" in types(text)


@pytest.mark.parametrize("text", [
    "Account No. 42",                       # too short
    "for the account of Tenant, $12,500",   # money, not an account number
    "Account Number: [BANK_ACCOUNT_NUMBER]",  # already masked
    "The account manager is Pat Lee.",
])
def test_account_not_found(text):
    assert "BANK_ACCOUNT" not in types(text)


# ---------------------------------------------------------------- EIN / tax id
def test_ein_found_and_masked():
    text = "Tenant EIN 12-3456789; landlord FEIN 98-7654321."
    assert "TAX_ID" in types(text)
    masked, n = mask_eins(text)
    assert n == 2
    assert "12-3456789" not in masked and "[TAX_ID]" in masked
    assert types(masked) == []


def test_ein_not_confused_with_dates_or_zip():
    assert "TAX_ID" not in types("Commencement 01-01-2027, ZIP 60173-4421, Suite 12-B")


# ---------------------------------------------------------------- cards (Luhn)
def test_luhn():
    assert luhn_ok("4111111111111111")
    assert luhn_ok("378282246310005")
    assert not luhn_ok("4111111111111112")


@pytest.mark.parametrize("text", [
    "Card 4111 1111 1111 1111 exp 12/29",
    "Amex 3782-822463-10005",
    "charged to 5555555555554444",
])
def test_card_found(text):
    assert "CARD_NUMBER" in types(text)


def test_card_requires_luhn():
    assert "CARD_NUMBER" not in types("Ref 4111 1111 1111 1112")


# ---------------------------------------------------------------- clean lease text / masked labels
def test_clean_lease_text_has_no_findings():
    text = (
        "[[PAGE 1]]\nCOMMERCIAL LEASE between Lakeview Commons Holdings LP (Landlord) and Northwind Dental "
        "Group, LLC (Tenant) for 1450 Meridian Parkway, Suite 210, Schaumburg, IL 60173.\n"
        "Base Rent: $12,500.00 per month, increasing 3% annually. Security Deposit: $25,000.00.\n"
        "Term: January 1, 2027 to December 31, 2031. Notice by June 30, 2031. Rentable area 4,250 sq ft.\n"
        "Guarantor SSN: [SSN]. Account: [BANK_ACCOUNT_NUMBER]. Routing: [BANK_ROUTING]. EIN: [TAX_ID]."
    )
    assert find_pii(text) == []


def test_findings_never_carry_values():
    f = find_pii("SSN 078-05-1120")[0]
    assert set(f.__dataclass_fields__) == {"type", "start", "end"}
