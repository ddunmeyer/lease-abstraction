"""First Step Functions state: normalise the GuardDuty scan-result event.

Input:  {"detail": <GuardDuty Malware Protection Object Scan Result detail>}
Output: {"leaseId", "bucket", "key", "scanResult"}  (scanResult is one of the GuardDuty result statuses)
"""
from register_upload import KEY_RE
from common.log import log

KNOWN = {"NO_THREATS_FOUND", "THREATS_FOUND", "UNSUPPORTED", "ACCESS_DENIED", "FAILED"}


def handler(event, _ctx):
    detail = event["detail"]
    obj = detail.get("s3ObjectDetails", {})
    key = obj.get("objectKey", "")
    m = KEY_RE.match(key)
    if not m:
        raise ValueError("unexpected object key format")
    result = (detail.get("scanResultDetails") or {}).get("scanResultStatus") or detail.get("scanStatus") or "FAILED"
    if result not in KNOWN:
        result = "FAILED"  # anything unexpected is treated as a failed scan, never passed through
    out = {"leaseId": m.group(1), "bucket": obj.get("bucketName"), "key": key, "scanResult": result}
    log("scan_result", leaseId=out["leaseId"], scanResult=result)
    return out
