"""Unit tests for Comprehend-based masking (Comprehend is faked; no AWS calls)."""
import re

from common.masking import MASK_TYPES, chunk_text, comprehend_detector, mask_text
from common.pii_regex import find_pii

# A fake detector that behaves like Comprehend: finds entities by regex and reports chunk-relative offsets.
_PATTERNS = {
    "SSN": r"\b[0-8]\d{2}-\d{2}-\d{4}",
    "NAME": r"Jordan Avery|Lakeview Commons Holdings LP",
    "ADDRESS": r"1450 Meridian Parkway, Suite 210, Schaumburg, IL 60173",
    "BANK_ACCOUNT_NUMBER": r"(?<=Account )\d{10}",
    "BANK_ROUTING": r"(?<=Routing )\d{9}",
    "DRIVER_ID": r"D\d{3}-\d{4}-\d{4}",
    "PASSPORT_NUMBER": r"(?<=Passport )[A-Z]\d{8}",
    "CREDIT_DEBIT_NUMBER": r"4111 1111 1111 1111",
    "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER": r"9\d{2}-7\d-\d{4}",
    "PHONE": r"\(312\) 555-0147",
    "DATE_TIME": r"January 1, 2027",
}

calls = []


def fake_detect(chunk):
    calls.append(len(chunk.encode()))
    ents = []
    for etype, pat in _PATTERNS.items():
        for m in re.finditer(pat, chunk):
            ents.append({"Type": etype, "BeginOffset": m.start(), "EndOffset": m.end(), "Score": 0.99})
    return ents


LEASE = (
    "Landlord: Lakeview Commons Holdings LP. Premises: 1450 Meridian Parkway, Suite 210, Schaumburg, IL 60173.\n"
    "Commencement: January 1, 2027. Guarantor Jordan Avery, SSN 078-05-1120, phone (312) 555-0147.\n"
    "Refund to Account 4401229388 Routing 021000021. Driver license D123-4567-8901. Passport X12345678.\n"
    "Card 4111 1111 1111 1111. ITIN 912-70-1234. Tenant EIN 12-3456789.\n"
)


def test_masks_only_risky_types_and_keeps_names_addresses():
    out, counts = mask_text(LEASE, fake_detect)
    # risky identifiers are gone
    for secret in ["078-05-1120", "4401229388", "021000021", "D123-4567-8901", "X12345678",
                   "4111 1111 1111 1111", "912-70-1234", "12-3456789"]:
        assert secret not in out
    # fields we need are kept
    for keep in ["Lakeview Commons Holdings LP", "1450 Meridian Parkway, Suite 210, Schaumburg, IL 60173",
                 "Jordan Avery", "January 1, 2027", "(312) 555-0147"]:
        assert keep in out
    assert "[SSN]" in out and "[BANK_ACCOUNT_NUMBER]" in out and "[TAX_ID]" in out
    assert counts["SSN"] == 1 and counts["EIN"] == 1
    assert set(counts) - {"EIN"} <= MASK_TYPES


def test_masked_output_passes_regex_backstop():
    out, _ = mask_text(LEASE, fake_detect)
    assert find_pii(out) == []


def test_unmasked_text_would_fail_backstop():
    assert {f.type for f in find_pii(LEASE)} >= {"SSN", "BANK_ROUTING", "BANK_ACCOUNT", "TAX_ID", "CARD_NUMBER"}


def test_chunking_respects_byte_limit_and_preserves_text():
    big = ("Clause text with café ünïcode. " * 40 + "\n") * 300  # ~400 KB, multibyte chars
    chunks = chunk_text(big, max_bytes=90_000)
    assert len(chunks) > 1
    assert all(len(c.encode("utf-8")) <= 90_000 for _, c in chunks)
    assert "".join(c for _, c in chunks) == big
    assert all(big[o:o + len(c)] == c for o, c in chunks)


def test_offsets_are_correct_across_chunks():
    filler = ("x" * 99 + "\n") * 1200  # 120 KB -> forces 2 chunks
    text = filler + "SSN 078-05-1120 end\n" + filler + "SSN 219-09-9999 end\n"
    calls.clear()
    out, counts = mask_text(text, fake_detect)
    assert counts["SSN"] == 2
    assert "078-05-1120" not in out and "219-09-9999" not in out
    assert out.count("[SSN]") == 2
    assert all(c <= 90_000 for c in calls)


def test_overlapping_entities_are_merged():
    def overlapping(_chunk):
        return [{"Type": "SSN", "BeginOffset": 4, "EndOffset": 15},
                {"Type": "BANK_ACCOUNT_NUMBER", "BeginOffset": 8, "EndOffset": 15}]
    out, counts = mask_text("SSN 078-05-1120 x", overlapping)
    assert out == "SSN [SSN] x"
    assert sum(counts.values()) == 1


def test_comprehend_detector_calls_api_correctly():
    class FakeClient:
        def detect_pii_entities(self, Text, LanguageCode):
            assert LanguageCode == "en"
            return {"Entities": [{"Type": "SSN", "BeginOffset": 0, "EndOffset": 11, "Score": 0.9}]}
    detect = comprehend_detector(FakeClient())
    assert detect("078-05-1120")[0]["Type"] == "SSN"
