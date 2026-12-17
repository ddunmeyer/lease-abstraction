"""Start asynchronous Textract text detection (handles multi-page and scanned PDFs)."""
import boto3

from common.log import log

_textract = boto3.client("textract")


def handler(event, _ctx):
    resp = _textract.start_document_text_detection(
        DocumentLocation={"S3Object": {"Bucket": event["documentBucket"], "Name": event["documentKey"]}},
        ClientRequestToken=event["leaseId"][:64],
        JobTag="lease",
    )
    log("textract_started", leaseId=event["leaseId"])
    return {**event, "textractJobId": resp["JobId"], "textractPolls": 0}
