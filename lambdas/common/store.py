"""DynamoDB helpers for the Leases table. Floats are stored as Decimal."""
import os
import time
from decimal import Decimal

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "Leases")
_table = None


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def to_ddb(obj):
    if isinstance(obj, float):
        return Decimal(str(round(obj, 4)))
    if isinstance(obj, dict):
        return {k: to_ddb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_ddb(v) for v in obj]
    return obj


def from_ddb(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: from_ddb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_ddb(v) for v in obj]
    return obj


def update(lease_id: str, **attrs) -> None:
    """Set attributes (and updatedAt) on a lease record, creating it if missing."""
    attrs["updatedAt"] = now_iso()
    names = {f"#{k}": k for k in attrs}
    values = {f":{k}": to_ddb(v) for k, v in attrs.items()}
    expr = "SET " + ", ".join(f"#{k} = :{k}" for k in attrs)
    table().update_item(Key={"leaseId": lease_id}, UpdateExpression=expr,
                        ExpressionAttributeNames=names, ExpressionAttributeValues=values)


def get(lease_id: str) -> dict | None:
    item = table().get_item(Key={"leaseId": lease_id}, ConsistentRead=True).get("Item")
    return from_ddb(item) if item else None
