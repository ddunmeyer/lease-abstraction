"""Shared helpers for the eval and EICAR scripts (uses your AWS_PROFILE)."""
import time
import uuid
from decimal import Decimal

import boto3

STACK = "LeaseAbstractionStack"
REGION = "us-east-1"
TERMINAL = {"INFECTED", "SCAN_FAILED", "BLOCKED_PII", "BLOCKED_INJECTION", "FAILED", "PENDING_REVIEW", "APPROVED"}

session = boto3.Session(region_name=REGION)


def outputs() -> dict:
    stack = session.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}


def plain(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [plain(v) for v in obj]
    return obj


def upload(out: dict, data: bytes) -> str:
    lease_id = str(uuid.uuid4())
    session.client("s3").put_object(
        Bucket=out["QuarantineBucket"], Key=f"uploads/{lease_id}.pdf", Body=data,
        ServerSideEncryption="aws:kms", SSEKMSKeyId=out["KmsKeyArn"], ContentType="application/pdf")
    return lease_id


def wait_for(out: dict, lease_id: str, timeout: int = 900, quiet: bool = False) -> dict:
    table = session.resource("dynamodb").Table(out["TableName"])
    start, last = time.time(), None
    while time.time() - start < timeout:
        item = table.get_item(Key={"leaseId": lease_id}, ConsistentRead=True).get("Item")
        status = item.get("status") if item else "UPLOADED"
        if status != last and not quiet:
            print(f"    {int(time.time() - start):4d}s  {status}")
            last = status
        if status in TERMINAL:
            return plain(item)
        time.sleep(5)
    raise TimeoutError(f"lease {lease_id} still {last} after {timeout}s")
