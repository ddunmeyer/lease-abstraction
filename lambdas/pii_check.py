"""Regex backstop after masking. Any hit -> BLOCKED_PII (nothing goes to Bedrock)."""
import json
import os

import boto3

from common.log import log
from common.pii_regex import find_pii

WORK_BUCKET = os.environ["WORK_BUCKET"]
_s3 = boto3.client("s3")


def handler(event, _ctx):
    doc = json.loads(_s3.get_object(Bucket=WORK_BUCKET, Key=event["maskedKey"])["Body"].read())
    types = sorted({f.type for p in doc["pages"] for f in find_pii(p["text"])})
    log("pii_regex_check", leaseId=event["leaseId"], found=bool(types), types=types)
    return {**event, "piiFound": bool(types), "piiTypes": ",".join(types)}
