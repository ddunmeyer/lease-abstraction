"""Poll the Textract job. When it succeeds, collect LINE text per page into work/raw/<leaseId>.json.

The raw file is short-lived: the masking step deletes it as soon as the masked copy is saved
(and a 1-day lifecycle rule on raw/ is the safety net).
"""
import json
import os
from collections import defaultdict

import boto3

from common.log import log

WORK_BUCKET = os.environ["WORK_BUCKET"]
KMS_KEY_ARN = os.environ["KMS_KEY_ARN"]
MAX_POLLS = 90  # x 10 s wait = 15 minutes
_textract = boto3.client("textract")
_s3 = boto3.client("s3")


def handler(event, _ctx):
    job_id = event["textractJobId"]
    polls = event.get("textractPolls", 0) + 1
    resp = _textract.get_document_text_detection(JobId=job_id, MaxResults=1000)
    status = resp["JobStatus"]
    if status == "IN_PROGRESS":
        if polls >= MAX_POLLS:
            raise TimeoutError("Textract job did not finish in time")
        return {**event, "textractStatus": status, "textractPolls": polls}
    if status != "SUCCEEDED":  # FAILED / PARTIAL_SUCCESS
        log("textract_not_succeeded", level="ERROR", leaseId=event["leaseId"], jobStatus=status)
        raise RuntimeError(f"Textract job status {status}")

    pages = defaultdict(list)
    page_count = resp.get("DocumentMetadata", {}).get("Pages", 0)
    while True:
        for b in resp.get("Blocks", []):
            if b["BlockType"] == "LINE":
                pages[b.get("Page", 1)].append(b.get("Text", ""))
        token = resp.get("NextToken")
        if not token:
            break
        resp = _textract.get_document_text_detection(JobId=job_id, MaxResults=1000, NextToken=token)

    doc = {"pageCount": page_count,
           "pages": [{"page": p, "text": "\n".join(lines)} for p, lines in sorted(pages.items())]}
    raw_key = f"raw/{event['leaseId']}.json"
    _s3.put_object(Bucket=WORK_BUCKET, Key=raw_key, Body=json.dumps(doc).encode("utf-8"),
                   ServerSideEncryption="aws:kms", SSEKMSKeyId=KMS_KEY_ARN, ContentType="application/json")
    log("textract_collected", leaseId=event["leaseId"], pages=page_count,
        chars=sum(len(p["text"]) for p in doc["pages"]))
    return {**event, "textractStatus": status, "textractPolls": polls, "rawKey": raw_key, "pageCount": page_count}
