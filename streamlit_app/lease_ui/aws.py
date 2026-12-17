"""AWS access for the demo app: stack outputs, DynamoDB reads, quarantine upload, signed approve calls.

Uses your local AWS credentials (set AWS_PROFILE to your profile name).
The app only ever reads masked data from DynamoDB; it never reads documents or raw text.
"""
import json
import os
import uuid
from decimal import Decimal

import boto3
import requests
import streamlit as st
from boto3.dynamodb.conditions import Key
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

STACK = os.environ.get("LEASE_STACK_NAME", "LeaseAbstractionStack")
REGION = "us-east-1"


@st.cache_resource
def session() -> boto3.Session:
    return boto3.Session(region_name=REGION)


@st.cache_data(ttl=3600, show_spinner=False)
def outputs() -> dict:
    cfn = session().client("cloudformation")
    stack = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


@st.cache_data(ttl=3600, show_spinner=False)
def whoami() -> str:
    arn = session().client("sts").get_caller_identity()["Arn"]
    return arn.rsplit("/", 1)[-1]


def _table():
    return session().resource("dynamodb").Table(outputs()["TableName"])


def _plain(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def get_lease(lease_id: str) -> dict | None:
    item = _table().get_item(Key={"leaseId": lease_id}, ConsistentRead=True).get("Item")
    return _plain(item) if item else None


def leases_by_status(status: str) -> list[dict]:
    items, kwargs = [], {"IndexName": "status-index", "KeyConditionExpression": Key("status").eq(status),
                         "ScanIndexForward": False}
    while True:
        resp = _table().query(**kwargs)
        items.extend(_plain(i) for i in resp["Items"])
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


ALL_STATUSES = ["SCANNING", "PROCESSING", "PENDING_REVIEW", "APPROVED", "INFECTED", "SCAN_FAILED",
                "BLOCKED_PII", "BLOCKED_INJECTION", "FAILED"]


@st.cache_data(ttl=10, show_spinner=False)
def status_counts() -> dict:
    counts = {}
    for status in ALL_STATUSES:
        total, kwargs = 0, {"IndexName": "status-index", "KeyConditionExpression": Key("status").eq(status),
                            "Select": "COUNT"}
        while True:
            resp = _table().query(**kwargs)
            total += resp["Count"]
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        counts[status] = total
    return counts


def upload_pdf(data: bytes) -> str:
    """Upload to quarantine under a random id. The original file name is never sent to AWS."""
    lease_id = str(uuid.uuid4())
    o = outputs()
    session().client("s3").put_object(
        Bucket=o["QuarantineBucket"], Key=f"uploads/{lease_id}.pdf", Body=data,
        ServerSideEncryption="aws:kms", SSEKMSKeyId=o["KmsKeyArn"], ContentType="application/pdf",
    )
    return lease_id


def approve(lease_id: str, corrections: dict) -> tuple[bool, dict]:
    """POST /leases/{id}/approve signed with SigV4 (API Gateway IAM auth)."""
    url = outputs()["ApproveApiUrl"].rstrip("/") + f"/leases/{lease_id}/approve"
    body = json.dumps({"fields": corrections})
    req = AWSRequest(method="POST", url=url, data=body, headers={"Content-Type": "application/json"})
    SigV4Auth(session().get_credentials().get_frozen_credentials(), "execute-api", REGION).add_auth(req)
    resp = requests.post(url, data=body, headers=dict(req.headers), timeout=30)
    try:
        payload = resp.json()
    except ValueError:
        payload = {"error": resp.text[:300]}
    return resp.ok, payload
