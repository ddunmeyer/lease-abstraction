"""Regex backstop for PII that must never reach Bedrock.

`find_pii(text)` runs after Comprehend masking. Any finding blocks the lease (BLOCKED_PII).
`mask_eins(text)` is used *during* masking, because Comprehend has no EIN entity type and a
business EIN in a lease would otherwise always trip the backstop.

Findings carry only the PII type and character offsets, never the matched value.
"""
import re
from dataclasses import dataclass

# 3-2-4 with dash / space / en-dash separators. Excludes never-issued areas 000, 666, 9xx.
_SSN_DELIMITED = re.compile(r"(?<![\d-])(?!000|666|9\d\d)\d{3}[-‐– ](?!00)\d{2}[-‐– ](?!0000)\d{4}(?![\d-])")
# Undelimited 9 digits only counts as an SSN when labelled as one.
_SSN_LABELLED = re.compile(r"(?i)\b(?:ssn|s\.s\.n\.?|social\s+security(?:\s+(?:number|no\.?|#))?)\s*[:#.]?\s*(\d{9})\b")
_NINE_DIGITS = re.compile(r"(?<![\d-])\d{9}(?![\d-])")
_ACCOUNT = re.compile(
    r"(?i)\b(?:account|acct|a/c)\b(?:\s*(?:number|no\.?|#|num\.?))?[^\d\n\[\]]{0,20}?(\d(?:[ -]?\d){5,16})(?!\d)")
_EIN = re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])")
_CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")

# Valid first-two-digit prefixes for ABA routing numbers (Federal Reserve districts, thrifts, electronic, travellers cheques).
_ABA_PREFIXES = set(range(0, 13)) | set(range(21, 33)) | set(range(61, 73)) | {80}


@dataclass(frozen=True)
class Finding:
    type: str
    start: int
    end: int


def luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def aba_ok(digits: str) -> bool:
    if len(digits) != 9 or not digits.isdigit() or int(digits[:2]) not in _ABA_PREFIXES:
        return False
    d = [int(c) for c in digits]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def find_pii(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for m in _SSN_DELIMITED.finditer(text):
        findings.append(Finding("SSN", m.start(), m.end()))
    for m in _SSN_LABELLED.finditer(text):
        findings.append(Finding("SSN", m.start(1), m.end(1)))
    for m in _NINE_DIGITS.finditer(text):
        if aba_ok(m.group()):
            findings.append(Finding("BANK_ROUTING", m.start(), m.end()))
    for m in _ACCOUNT.finditer(text):
        if 6 <= len(_digits(m.group(1))) <= 17:
            findings.append(Finding("BANK_ACCOUNT", m.start(1), m.end(1)))
    for m in _EIN.finditer(text):
        findings.append(Finding("TAX_ID", m.start(), m.end()))
    for m in _CARD.finditer(text):
        digits = _digits(m.group())
        if 13 <= len(digits) <= 19 and digits[0] in "3456" and luhn_ok(digits):
            findings.append(Finding("CARD_NUMBER", m.start(), m.end()))
    # de-duplicate identical spans (e.g. labelled + delimited SSN)
    unique = {(f.type, f.start, f.end): f for f in findings}
    return sorted(unique.values(), key=lambda f: f.start)


def mask_eins(text: str, label: str = "[TAX_ID]") -> tuple[str, int]:
    """Replace NN-NNNNNNN employer identification numbers. Returns (masked_text, count)."""
    return _EIN.subn(label, text)
