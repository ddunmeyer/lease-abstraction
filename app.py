#!/usr/bin/env python3
import json
import os
import pathlib

import aws_cdk as cdk

from infra.stack import LeaseAbstractionStack

app = cdk.App()
prefix = app.node.try_get_context("prefix") or "lease-dev"

# Alert emails: `cdk deploy -c securityEmail=... -c reviewerEmail=...`, or keep them in a git-ignored
# alerts.local.json ({"securityEmail": "...", "reviewerEmail": "..."}) so every deploy keeps the subscriptions.
_local = pathlib.Path(__file__).with_name("alerts.local.json")
_emails = json.loads(_local.read_text()) if _local.exists() else {}


def _email(key: str) -> str | None:
    return app.node.try_get_context(key) or _emails.get(key)


LeaseAbstractionStack(
    app,
    "LeaseAbstractionStack",
    prefix=prefix,
    security_email=_email("securityEmail"),
    reviewer_email=_email("reviewerEmail"),
    env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"),
    description="Lease abstraction pipeline: GuardDuty quarantine, Textract, Comprehend, Bedrock Nova Pro, review, renewals",
)

cdk.Tags.of(app).add("Project", "LeaseAbstraction")
app.synth()
