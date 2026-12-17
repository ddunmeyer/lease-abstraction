"""POST /leases/{leaseId}/approve  (API Gateway, IAM auth)

Body: {"fields": {"<field>": "<corrected value or null>", ...}}   (send only fields you changed; {} = approve as-is)
Works for PENDING_REVIEW leases and for corrections to APPROVED leases (schedules are updated).
The approver is taken from the SigV4-signed caller identity, never from the request body.
"""
import json
import re

from common.approval import ApprovalError, approve
from common.log import log

ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _resp(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def handler(event, _ctx):
    lease_id = (event.get("pathParameters") or {}).get("leaseId", "")
    if not ID_RE.match(lease_id):
        return _resp(400, {"error": "invalid leaseId"})
    identity = (event.get("requestContext") or {}).get("identity") or {}
    approver = identity.get("userArn") or identity.get("caller") or "unknown"
    try:
        body = json.loads(event.get("body") or "{}")
        result = approve(lease_id, approved_by=approver, corrections=body.get("fields") or {})
        return _resp(200, result)
    except json.JSONDecodeError:
        return _resp(400, {"error": "body must be JSON"})
    except ApprovalError as e:
        log("approve_rejected", level="WARN", leaseId=lease_id, httpStatus=e.status, reason=e.message)
        return _resp(e.status, {"error": e.message})
