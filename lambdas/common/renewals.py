"""One-time EventBridge Scheduler schedules 90 and 30 days before the renewal NOTICE DEADLINE."""
import os
from datetime import date, datetime, timedelta, timezone

import boto3
from botocore.exceptions import ClientError

from common.log import log

GROUP = os.environ.get("SCHEDULE_GROUP", "lease-dev-renewals")
TOPIC_ARN = os.environ.get("RENEWAL_TOPIC_ARN", "")
ROLE_ARN = os.environ.get("SCHEDULER_ROLE_ARN", "")
SEND_HOUR_UTC = 14  # 9am US Eastern (standard time)
OFFSETS = (90, 30)

_client = None


def _scheduler():
    global _client
    if _client is None:
        _client = boto3.client("scheduler")
    return _client


def alert_dates(deadline: date) -> dict[int, date]:
    return {d: deadline - timedelta(days=d) for d in OFFSETS}


def message(tenant: str, address: str, deadline: date) -> str:
    return f"Lease {tenant} at {address} renewal notice due {deadline.isoformat()}."


def _name(lease_id: str, days: int) -> str:
    return f"{lease_id}-{days}d"


def _delete(name: str) -> None:
    try:
        _scheduler().delete_schedule(Name=name, GroupName=GROUP)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise


def upsert(lease_id: str, tenant: str, address: str, deadline: date | None, today: date | None = None) -> dict:
    """Create or update both schedules. Returns {'alert90At','alert30At','alertsSkipped'} for the lease record.

    Dates already in the past are skipped (and any old schedule for them deleted).
    """
    today = today or datetime.now(timezone.utc).date()
    result = {"alert90At": None, "alert30At": None, "alertsSkipped": []}
    if deadline is None:
        for d in OFFSETS:
            _delete(_name(lease_id, d))
        result["alertsSkipped"] = [f"{d}d:no_deadline" for d in OFFSETS]
        return result

    body = message(tenant or "(unknown tenant)", address or "(unknown address)", deadline)
    for days, when in alert_dates(deadline).items():
        name = _name(lease_id, days)
        if when <= today:
            _delete(name)
            result["alertsSkipped"].append(f"{days}d:past")
            continue
        params = dict(
            Name=name,
            GroupName=GROUP,
            ScheduleExpression=f"at({when.isoformat()}T{SEND_HOUR_UTC:02d}:00:00)",
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            ActionAfterCompletion="DELETE",
            Description=f"Renewal notice alert {days} days before deadline",
            Target={
                "Arn": TOPIC_ARN,
                "RoleArn": ROLE_ARN,
                "Input": body,  # SNS templated target: Input becomes the message body
                "RetryPolicy": {"MaximumRetryAttempts": 10, "MaximumEventAgeInSeconds": 86400},
            },
        )
        try:
            _scheduler().create_schedule(**params)
            action = "created"
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConflictException":
                raise
            _scheduler().update_schedule(**params)
            action = "updated"
        log("renewal_schedule", leaseId=lease_id, days=days, at=when.isoformat(), action=action)
        result[f"alert{days}At"] = when.isoformat()
    return result
