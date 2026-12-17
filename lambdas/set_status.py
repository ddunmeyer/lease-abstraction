"""Set a terminal/intermediate status, emit its metric, and alert the right SNS topic.

Input: {"leaseId", "status", "reason"?, "notify": "security"|"reviewer"|null}
The SNS message never contains document text or field values: only the id, status and a reason code.
"""
import json
import os

import boto3

from common import store
from common.log import log, metric

TOPICS = {"security": os.environ.get("SECURITY_TOPIC_ARN"), "reviewer": os.environ.get("REVIEWER_TOPIC_ARN")}
METRICS = {"INFECTED": "Infected", "SCAN_FAILED": "ScanFailed", "BLOCKED_PII": "BlockedPII",
           "BLOCKED_INJECTION": "BlockedInjection", "PENDING_REVIEW": "SentToReview", "FAILED": "PipelineFailed"}
_sns = boto3.client("sns")


def handler(event, _ctx):
    lease_id = event["leaseId"]
    status = event["status"]
    reason = str(event.get("reason") or "")[:200]
    attrs = {"status": status}
    if reason:
        attrs["statusReason"] = reason
    store.update(lease_id, **attrs)
    if status in METRICS:
        metric(METRICS[status])
    log("status_set", leaseId=lease_id, status=status, reason=reason)

    topic = TOPICS.get(event.get("notify") or "")
    if topic:
        subject = f"[lease-dev] Lease {status.replace('_', ' ').title()}"
        body = {"leaseId": lease_id, "status": status, "reason": reason,
                "action": ("Open the Review queue in the Lease Abstraction Demo app."
                           if status == "PENDING_REVIEW" else "Investigate; the file stays locked.")}
        _sns.publish(TopicArn=topic, Subject=subject[:100], Message=json.dumps(body, indent=2))
    return {"leaseId": lease_id, "status": status}
