"""Structured JSON logging and CloudWatch Embedded Metric Format (EMF) helpers.

Rules for every log line in this project:
  * never log document text, extracted field values, or PII
  * log only ids (leaseId), S3 keys (random ids), statuses, counts, and PII *types*
"""
import json
import os
import sys
import time

SERVICE = os.environ.get("SERVICE_NAME", "lease-dev")
NAMESPACE = "LeaseAbstraction"

_BANNED_KEYS = {"text", "value", "values", "document", "content", "fields", "prompt", "body"}


def log(event: str, level: str = "INFO", **kv) -> None:
    """Emit one structured log line. Keys that could carry document content are dropped."""
    safe = {k: v for k, v in kv.items() if k not in _BANNED_KEYS}
    line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "level": level,
            "service": SERVICE, "event": event, **safe}
    print(json.dumps(line, default=str), file=sys.stdout, flush=True)


def metric(name: str, value: float = 1, unit: str = "Count") -> None:
    """Emit a single custom metric using EMF (no API call needed)."""
    payload = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": NAMESPACE,
                "Dimensions": [["Service"]],
                "Metrics": [{"Name": name, "Unit": unit}],
            }],
        },
        "Service": SERVICE,
        name: value,
    }
    print(json.dumps(payload), flush=True)
