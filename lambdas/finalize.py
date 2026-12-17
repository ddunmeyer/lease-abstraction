"""Auto-approve path (every field >= 0.85): mark APPROVED and create renewal schedules."""
from common.approval import approve


def handler(event, _ctx):
    result = approve(event["leaseId"], approved_by="auto", auto=True)
    return {**event, "approval": {k: result[k] for k in ("status", "alert90At", "alert30At")}}
