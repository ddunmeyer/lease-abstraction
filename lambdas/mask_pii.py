"""Mask risky PII with Comprehend, save masked text, then delete the raw text immediately."""
import json
import os

import boto3

from common import store
from common.log import log
from common.masking import comprehend_detector, mask_text

WORK_BUCKET = os.environ["WORK_BUCKET"]
KMS_KEY_ARN = os.environ["KMS_KEY_ARN"]
_s3 = boto3.client("s3")
_detect = comprehend_detector(boto3.client("comprehend"))


def handler(event, _ctx):
    lease_id, raw_key = event["leaseId"], event["rawKey"]
    doc = json.loads(_s3.get_object(Bucket=WORK_BUCKET, Key=raw_key)["Body"].read())

    totals = {}
    for page in doc["pages"]:
        page["text"], counts = mask_text(page["text"], _detect)
        for t, n in counts.items():
            totals[t] = totals.get(t, 0) + n

    masked_key = f"masked/{lease_id}.json"
    _s3.put_object(Bucket=WORK_BUCKET, Key=masked_key, Body=json.dumps(doc).encode("utf-8"),
                   ServerSideEncryption="aws:kms", SSEKMSKeyId=KMS_KEY_ARN, ContentType="application/json")
    # The masked copy is safely stored: delete the raw text now (work bucket is unversioned -> real delete).
    _s3.delete_object(Bucket=WORK_BUCKET, Key=raw_key)

    store.update(lease_id, maskedKey=masked_key, piiMaskedCounts=totals, pageCount=doc.get("pageCount", 0))
    log("pii_masked", leaseId=lease_id, maskedCounts=totals, rawDeleted=True)
    out = {k: v for k, v in event.items() if k != "rawKey"}
    return {**out, "maskedKey": masked_key}
