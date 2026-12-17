"""S3 'Object Created' (quarantine bucket) -> create the lease record with status SCANNING."""
import re

from botocore.exceptions import ClientError

from common import store
from common.log import log

KEY_RE = re.compile(r"^uploads/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.pdf$")


def handler(event, _ctx):
    key = event["detail"]["object"]["key"]
    m = KEY_RE.match(key)
    if not m:
        log("upload_ignored", level="WARN", key=key, reason="key_not_random_id_pdf")
        return {"ignored": True}
    lease_id = m.group(1)
    now = store.now_iso()
    try:
        store.table().put_item(
            Item={"leaseId": lease_id, "status": "SCANNING", "createdAt": now, "updatedAt": now,
                  "quarantineKey": key, "sizeBytes": event["detail"]["object"].get("size", 0)},
            ConditionExpression="attribute_not_exists(leaseId)",
        )
        log("upload_registered", leaseId=lease_id, key=key)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        log("upload_already_registered", leaseId=lease_id)
    return {"leaseId": lease_id}
