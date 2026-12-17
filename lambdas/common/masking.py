"""PII masking with Amazon Comprehend DetectPiiEntities.

Only the risky identifier types are masked. Names and addresses are deliberately kept, because
tenant, landlord and property address are fields we must extract.
"""
from collections import Counter
from typing import Callable

from common.pii_regex import mask_eins

MASK_TYPES = {
    "SSN",
    "BANK_ACCOUNT_NUMBER",
    "BANK_ROUTING",
    "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER",
    "DRIVER_ID",
    "PASSPORT_NUMBER",
    "CREDIT_DEBIT_NUMBER",
}

# Comprehend's DetectPiiEntities limit is 100 KB of UTF-8. Stay well under it.
MAX_CHUNK_BYTES = 90_000

DetectFn = Callable[[str], list[dict]]  # returns Comprehend "Entities" for one chunk


def chunk_text(text: str, max_bytes: int = MAX_CHUNK_BYTES) -> list[tuple[int, str]]:
    """Split text into (offset, chunk) pieces under max_bytes, breaking on newlines where possible."""
    chunks: list[tuple[int, str]] = []
    start = 0
    n = len(text)
    while start < n:
        # grow a window by characters until the byte budget is reached
        end = start
        size = 0
        last_break = -1
        while end < n:
            b = len(text[end].encode("utf-8"))
            if size + b > max_bytes:
                break
            size += b
            if text[end] == "\n":
                last_break = end + 1
            end += 1
        if end < n:
            if last_break > start:
                end = last_break
            else:  # no newline: fall back to last space, else hard cut
                space = text.rfind(" ", start, end)
                if space > start:
                    end = space + 1
        chunks.append((start, text[start:end]))
        start = end
    return chunks


def mask_text(text: str, detect: DetectFn) -> tuple[str, Counter]:
    """Mask risky PII spans in text. Returns (masked_text, Counter of masked types)."""
    spans: list[tuple[int, int, str]] = []
    for offset, chunk in chunk_text(text):
        if not chunk.strip():
            continue
        for ent in detect(chunk):
            etype = ent.get("Type")
            if etype in MASK_TYPES:
                spans.append((offset + ent["BeginOffset"], offset + ent["EndOffset"], etype))

    # merge overlaps, then replace from the end so earlier offsets stay valid
    spans.sort()
    merged: list[list] = []
    for s, e, t in spans:
        if merged and s < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e, t])

    counts: Counter = Counter()
    out = text
    for s, e, t in reversed(merged):
        out = out[:s] + f"[{t}]" + out[e:]
        counts[t] += 1

    out, ein_count = mask_eins(out)
    if ein_count:
        counts["EIN"] += ein_count
    return out, counts


def comprehend_detector(client, language: str = "en") -> DetectFn:
    def detect(chunk: str) -> list[dict]:
        resp = client.detect_pii_entities(Text=chunk, LanguageCode=language)
        return resp.get("Entities", [])
    return detect
