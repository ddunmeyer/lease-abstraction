"""Every 15 minutes: publish the review backlog and the count of uploads stuck in SCANNING > 1 hour."""
import time

from boto3.dynamodb.conditions import Key

from common import store
from common.log import log, metric

INDEX = "status-index"


def _count(status: str, before: str | None = None) -> int:
    cond = Key("status").eq(status)
    if before:
        cond = cond & Key("updatedAt").lt(before)
    total, kwargs = 0, {"IndexName": INDEX, "KeyConditionExpression": cond, "Select": "COUNT"}
    while True:
        resp = store.table().query(**kwargs)
        total += resp["Count"]
        if "LastEvaluatedKey" not in resp:
            return total
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def handler(_event, _ctx):
    hour_ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
    backlog = _count("PENDING_REVIEW")
    stuck = _count("SCANNING", before=hour_ago) + _count("PROCESSING", before=hour_ago)
    metric("ReviewBacklog", backlog)
    metric("StuckInPipeline", stuck)
    log("backlog_metrics", reviewBacklog=backlog, stuck=stuck)
    return {"reviewBacklog": backlog, "stuck": stuck}
