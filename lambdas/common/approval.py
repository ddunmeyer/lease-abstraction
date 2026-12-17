"""Approve a lease (auto or by a reviewer), apply corrections, and (re)create renewal schedules."""
from common import renewals, store
from common.fields import DATE_FIELDS, FIELDS, parse_iso
from common.log import log, metric


class ApprovalError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def validate_corrections(corrections: dict) -> dict:
    """corrections: {field_name: new_value_or_None}. Returns the cleaned dict or raises ApprovalError(400)."""
    if not isinstance(corrections, dict):
        raise ApprovalError(400, "fields must be an object")
    clean = {}
    for name, value in corrections.items():
        if name not in FIELDS:
            raise ApprovalError(400, f"unknown field: {name}")
        if value is not None and not isinstance(value, str):
            raise ApprovalError(400, f"{name}: value must be a string or null")
        value = value.strip() if isinstance(value, str) else None
        if value is not None and len(value) > 1000:
            raise ApprovalError(400, f"{name}: value too long")
        if name in DATE_FIELDS and value and parse_iso(value) is None:
            raise ApprovalError(400, f"{name}: use YYYY-MM-DD")
        clean[name] = value or None
    return clean


def approve(lease_id: str, approved_by: str, corrections: dict | None = None, auto: bool = False) -> dict:
    item = store.get(lease_id)
    if not item:
        raise ApprovalError(404, "lease not found")
    allowed = {"PROCESSING"} if auto else {"PENDING_REVIEW", "APPROVED"}
    if item.get("status") not in allowed:
        raise ApprovalError(409, f"lease is {item.get('status')}, cannot approve")
    fields = item.get("fields")
    if not fields:
        raise ApprovalError(409, "lease has no extracted fields")

    changed = []
    for name, value in validate_corrections(corrections or {}).items():
        if fields[name].get("value") != value:
            fields[name] = {"value": value, "confidence": 1.0, "page": fields[name].get("page"),
                            "source": "reviewer"}
            changed.append(name)

    deadline = parse_iso(fields["renewal_notice_deadline"]["value"])
    alerts = renewals.upsert(lease_id, fields["tenant"]["value"], fields["property_address"]["value"], deadline)

    now = store.now_iso()
    history = item.get("reviewHistory", [])
    history.append({"by": approved_by, "at": now, "changedFields": changed, "auto": auto})
    was_approved = item.get("status") == "APPROVED"
    store.update(
        lease_id,
        status="APPROVED",
        fields=fields,
        approvedBy=approved_by,
        approvedAt=now,
        reviewHistory=history[-50:],
        tenant=fields["tenant"]["value"],
        propertyAddress=fields["property_address"]["value"],
        renewalNoticeDeadline=deadline.isoformat() if deadline else None,
        **alerts,
    )
    metric("AutoApproved" if auto else ("Corrected" if was_approved else "Approved"))
    log("lease_approved", leaseId=lease_id, auto=auto, correction=was_approved, changedFields=changed,
        alertsSkipped=alerts["alertsSkipped"])
    return {"leaseId": lease_id, "status": "APPROVED", "changedFields": changed,
            "alert90At": alerts["alert90At"], "alert30At": alerts["alert30At"],
            "alertsSkipped": alerts["alertsSkipped"]}
