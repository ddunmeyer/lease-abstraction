"""Copy a clean (NO_THREATS_FOUND) upload from quarantine to the documents bucket.

The quarantine bucket policy only allows GetObject once GuardDuty has tagged the object
NO_THREATS_FOUND, so this copy is itself proof the tag is present. The scan-result event can
arrive a moment before the tag is visible, so AccessDenied is retried briefly.
"""
import os
import time

import boto3
from botocore.exceptions import ClientError

from common import store
from common.log import log

DOCS_BUCKET = os.environ["DOCUMENTS_BUCKET"]
KMS_KEY_ARN = os.environ["KMS_KEY_ARN"]
_s3 = boto3.client("s3")


def handler(event, _ctx):
    lease_id, src_bucket, src_key = event["leaseId"], event["bucket"], event["key"]
    dest_key = f"documents/{lease_id}.pdf"
    for attempt in range(6):
        try:
            _s3.copy_object(
                CopySource={"Bucket": src_bucket, "Key": src_key},
                Bucket=DOCS_BUCKET, Key=dest_key,
                ServerSideEncryption="aws:kms", SSEKMSKeyId=KMS_KEY_ARN,
                TaggingDirective="REPLACE", MetadataDirective="REPLACE",
                ContentType="application/pdf",
            )
            break
        except ClientError as e:
            if e.response["Error"]["Code"] in ("AccessDenied", "403") and attempt < 5:
                log("copy_retry_tag_not_visible", leaseId=lease_id, attempt=attempt)
                time.sleep(2 * (attempt + 1))
                continue
            raise
    store.update(lease_id, status="PROCESSING", documentKey=dest_key)
    log("copied_to_documents", leaseId=lease_id, key=dest_key)
    return {**event, "documentBucket": DOCS_BUCKET, "documentKey": dest_key}
