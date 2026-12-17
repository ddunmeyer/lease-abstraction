"""Lease field definitions, the JSON schema for model output, and deterministic sanity checks."""
import json
import re
from datetime import date

CONFIDENCE_THRESHOLD = 0.85

FIELDS: dict[str, str] = {
    "tenant": "Tenant",
    "landlord": "Landlord",
    "property_address": "Property address",
    "lease_start_date": "Lease start date",
    "lease_end_date": "Lease end date",
    "base_rent": "Base rent",
    "rent_escalation": "Rent escalation",
    "security_deposit": "Security deposit",
    "renewal_option": "Renewal option & notice period",
    "renewal_notice_deadline": "Renewal notice deadline",
    "termination_rights": "Termination rights",
}
DATE_FIELDS = {"lease_start_date", "lease_end_date", "renewal_notice_deadline"}

_FIELD_SCHEMA = {
    "type": "object",
    "required": ["value", "confidence", "page"],
    "additionalProperties": False,
    "properties": {
        "value": {"type": ["string", "null"], "maxLength": 1000},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "page": {"type": ["integer", "null"], "minimum": 1},
    },
}

LEASE_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "required": list(FIELDS),
    "additionalProperties": False,
    "properties": {name: _FIELD_SCHEMA for name in FIELDS},
}

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_iso(value) -> date | None:
    if not isinstance(value, str) or not _ISO.match(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def extract_json(raw: str) -> dict:
    """Pull the first JSON object out of a model reply (tolerates ```json fences)."""
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in model output")
    return json.loads(s[start:end + 1])


def apply_rules(fields: dict, page_count: int) -> tuple[dict, list[str]]:
    """Deterministic checks that can only LOWER confidence. Returns (fields, list of rule names hit)."""
    hits: list[str] = []

    def cap(name: str, ceiling: float, rule: str):
        f = fields[name]
        if f["confidence"] > ceiling:
            f["confidence"] = ceiling
        hits.append(f"{name}:{rule}")

    for name, f in fields.items():
        if f["value"] is None or (isinstance(f["value"], str) and not f["value"].strip()):
            f["value"] = None
            f["confidence"] = 0.0
            hits.append(f"{name}:missing")
            continue
        if f["page"] is not None and not (1 <= f["page"] <= max(page_count, 1)):
            f["page"] = None
            cap(name, 0.7, "page_out_of_range")
        if name in DATE_FIELDS and parse_iso(f["value"]) is None:
            cap(name, 0.5, "not_iso_date")

    start = parse_iso(fields["lease_start_date"]["value"])
    end = parse_iso(fields["lease_end_date"]["value"])
    deadline = parse_iso(fields["renewal_notice_deadline"]["value"])
    if start and end and end <= start:
        cap("lease_end_date", 0.5, "end_before_start")
    if deadline and end and deadline > end:
        cap("renewal_notice_deadline", 0.5, "deadline_after_end")
    if deadline and start and deadline < start:
        cap("renewal_notice_deadline", 0.5, "deadline_before_start")
    return fields, hits


def low_confidence(fields: dict) -> list[str]:
    return [n for n, f in fields.items() if float(f.get("confidence") or 0) < CONFIDENCE_THRESHOLD]


def empty_fields() -> dict:
    return {n: {"value": None, "confidence": 0.0, "page": None} for n in FIELDS}
