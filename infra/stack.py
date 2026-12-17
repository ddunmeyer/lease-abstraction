"""Lease abstraction pipeline stack.

Flow: quarantine bucket -> GuardDuty Malware Protection -> EventBridge -> Step Functions
      -> documents bucket -> Textract -> Comprehend masking -> regex backstop
      -> Bedrock Nova Pro + Guardrail -> confidence gate -> DynamoDB (+ review API) -> Scheduler renewal alerts
"""
import hashlib
import json

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_apigateway as apigw,
    aws_bedrock as bedrock,
    aws_cloudwatch as cw,
    aws_cloudwatch_actions as cw_actions,
    aws_dynamodb as dynamodb,
    aws_events as events,
    aws_events_targets as targets,
    aws_guardduty as guardduty,
    aws_iam as iam,
    aws_kms as kms,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_scheduler as scheduler,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
)
from constructs import Construct

NOVA_PRO = "amazon.nova-pro-v1:0"
SCAN_TAG = "GuardDutyMalwareScanStatus"
RISKY_PII = [
    "US_SOCIAL_SECURITY_NUMBER",
    "US_BANK_ACCOUNT_NUMBER",
    "US_BANK_ROUTING_NUMBER",
    "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER",
    "DRIVER_ID",
    "US_PASSPORT_NUMBER",
    "CREDIT_DEBIT_CARD_NUMBER",
]


class LeaseAbstractionStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, prefix: str,
                 security_email: str | None = None, reviewer_email: str | None = None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.prefix = prefix
        p = prefix

        # ------------------------------------------------------------------ KMS
        self.key = kms.Key(
            self, "Key",
            alias=f"alias/{p}-key",
            description=f"{p}: buckets, DynamoDB and SNS for the lease pipeline",
            enable_key_rotation=True,
            pending_window=Duration.days(30),  # longest AWS allows; deletion only ever follows a stack destroy
            removal_policy=RemovalPolicy.DESTROY,
        )
        # CloudWatch alarms publish to the encrypted SNS topics
        self.key.add_to_resource_policy(iam.PolicyStatement(
            sid="AllowCloudWatchAlarmsToUseKey",
            principals=[iam.ServicePrincipal("cloudwatch.amazonaws.com")],
            actions=["kms:Decrypt", "kms:GenerateDataKey*"],
            resources=["*"],
            conditions={"StringEquals": {"aws:SourceAccount": self.account}},
        ))

        # ------------------------------------------------------------------ GuardDuty role (needed by bucket policy)
        quarantine_name = f"{p}-quarantine"
        self.gd_role = iam.Role(
            self, "GuardDutyMalwareRole",
            role_name=f"{p}-guardduty-malware",
            assumed_by=iam.ServicePrincipal("malware-protection-plan.guardduty.amazonaws.com"),
            description="Assumed by GuardDuty Malware Protection for S3 to scan and tag quarantine uploads",
        )

        # ------------------------------------------------------------------ Buckets
        self.quarantine = self._bucket(
            "QuarantineBucket", quarantine_name, event_bridge=True,
            lifecycle=[s3.LifecycleRule(id="expire-after-30-days", expiration=Duration.days(30),
                                        abort_incomplete_multipart_upload_after=Duration.days(1))],
            write_exempt_principal=self.gd_role.role_arn,
        )
        self.documents = self._bucket("DocumentsBucket", f"{p}-documents", versioned=True)
        self.work = self._bucket(
            "WorkBucket", f"{p}-work", versioned=False,
            lifecycle=[s3.LifecycleRule(id="raw-text-safety-net", prefix="raw/", expiration=Duration.days(1))],
        )
        self._lock_quarantine()

        gd_policy = iam.Policy(self, "GuardDutyMalwarePolicy", statements=[
            iam.PolicyStatement(
                sid="ManagedRule",
                actions=["events:PutRule", "events:DeleteRule", "events:PutTargets", "events:RemoveTargets"],
                resources=[f"arn:aws:events:{self.region}:{self.account}:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"],
                conditions={"StringLike": {"events:ManagedBy": "malware-protection-plan.guardduty.amazonaws.com"}},
            ),
            iam.PolicyStatement(
                sid="DescribeRule",
                actions=["events:DescribeRule", "events:ListTargetsByRule"],
                resources=[f"arn:aws:events:{self.region}:{self.account}:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"],
            ),
            iam.PolicyStatement(
                sid="Bucket",
                actions=["s3:PutBucketNotification", "s3:GetBucketNotification", "s3:GetBucketLocation", "s3:ListBucket"],
                resources=[self.quarantine.bucket_arn],
            ),
            iam.PolicyStatement(
                sid="Objects",
                actions=["s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectTagging", "s3:GetObjectVersionTagging",
                         "s3:PutObjectTagging", "s3:PutObjectVersionTagging"],
                resources=[self.quarantine.arn_for_objects("*")],
            ),
            iam.PolicyStatement(
                sid="ValidationObject",
                actions=["s3:PutObject"],
                resources=[self.quarantine.arn_for_objects("malware-protection-resource-validation-object")],
            ),
            iam.PolicyStatement(
                sid="Kms",
                actions=["kms:GenerateDataKey", "kms:Decrypt"],
                resources=[self.key.key_arn],
                conditions={"StringLike": {"kms:ViaService": f"s3.{self.region}.amazonaws.com"}},
            ),
        ])
        gd_policy.attach_to_role(self.gd_role)

        plan = guardduty.CfnMalwareProtectionPlan(
            self, "MalwareProtectionPlan",
            role=self.gd_role.role_arn,
            protected_resource=guardduty.CfnMalwareProtectionPlan.CFNProtectedResourceProperty(
                s3_bucket=guardduty.CfnMalwareProtectionPlan.S3BucketProperty(bucket_name=self.quarantine.bucket_name)),
            actions=guardduty.CfnMalwareProtectionPlan.CFNActionsProperty(
                tagging=guardduty.CfnMalwareProtectionPlan.CFNTaggingProperty(status="ENABLED")),
        )
        plan.node.add_dependency(gd_policy)
        plan.node.add_dependency(self.quarantine)

        # ------------------------------------------------------------------ DynamoDB
        self.table = dynamodb.Table(
            self, "LeasesTable",
            table_name="Leases",
            partition_key=dynamodb.Attribute(name="leaseId", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            encryption=dynamodb.TableEncryption.CUSTOMER_MANAGED,
            encryption_key=self.key,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.DESTROY,
        )
        self.table.add_global_secondary_index(
            index_name="status-index",
            partition_key=dynamodb.Attribute(name="status", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="updatedAt", type=dynamodb.AttributeType.STRING),
            projection_type=dynamodb.ProjectionType.ALL,
        )

        # ------------------------------------------------------------------ SNS
        self.security_topic = self._topic("SecurityTopic", f"{p}-security-alerts", "Lease pipeline security alerts")
        self.reviewer_topic = self._topic("ReviewerTopic", f"{p}-review-requests", "Lease review requests")
        self.renewal_topic = self._topic("RenewalTopic", f"{p}-renewal-alerts", "Lease renewal notice alerts")
        if security_email:
            self.security_topic.add_subscription(subs.EmailSubscription(security_email))
        if reviewer_email:
            self.reviewer_topic.add_subscription(subs.EmailSubscription(reviewer_email))
            self.renewal_topic.add_subscription(subs.EmailSubscription(reviewer_email))

        # ------------------------------------------------------------------ Bedrock Guardrail
        guardrail_cfg = dict(
            content_policy_config=bedrock.CfnGuardrail.ContentPolicyConfigProperty(filters_config=[
                bedrock.CfnGuardrail.ContentFilterConfigProperty(
                    type="PROMPT_ATTACK", input_strength="HIGH", output_strength="NONE"),
            ]),
            sensitive_information_policy_config=bedrock.CfnGuardrail.SensitiveInformationPolicyConfigProperty(
                pii_entities_config=[bedrock.CfnGuardrail.PiiEntityConfigProperty(type=t, action="BLOCK")
                                     for t in RISKY_PII]),
        )
        guardrail = bedrock.CfnGuardrail(
            self, "Guardrail",
            name=f"{p}-lease-guardrail",
            description="Blocks prompt injection; second net for risky PII (names/addresses allowed)",
            blocked_input_messaging="Blocked by the lease guardrail.",
            blocked_outputs_messaging="Blocked by the lease guardrail.",
            **guardrail_cfg,
        )
        cfg_hash = hashlib.sha256(json.dumps(RISKY_PII + ["PROMPT_ATTACK:HIGH"]).encode()).hexdigest()[:12]
        guardrail_version = bedrock.CfnGuardrailVersion(
            self, "GuardrailVersion",
            guardrail_identifier=guardrail.attr_guardrail_id,
            description=f"config {cfg_hash}",
        )

        # ------------------------------------------------------------------ Scheduler (renewal alerts)
        schedule_group = scheduler.CfnScheduleGroup(self, "RenewalScheduleGroup", name=f"{p}-renewals")
        scheduler_role = iam.Role(
            self, "SchedulerRole",
            role_name=f"{p}-scheduler-sns",
            assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com", conditions={
                "StringEquals": {"aws:SourceAccount": self.account}}),
        )
        self.renewal_topic.grant_publish(scheduler_role)
        self.key.grant(scheduler_role, "kms:GenerateDataKey*", "kms:Decrypt")

        # ------------------------------------------------------------------ Lambda functions
        self.code = lambda_.Code.from_asset("lambdas", exclude=["**/__pycache__", "**/*.pyc", "*.dist-info"])
        work_env = {"WORK_BUCKET": self.work.bucket_name, "KMS_KEY_ARN": self.key.key_arn}
        renewal_env = {"SCHEDULE_GROUP": schedule_group.name, "RENEWAL_TOPIC_ARN": self.renewal_topic.topic_arn,
                       "SCHEDULER_ROLE_ARN": scheduler_role.role_arn}

        register_fn = self._fn("register-upload", "register_upload.handler")
        self._ddb(register_fn, "dynamodb:PutItem")

        prepare_fn = self._fn("prepare", "prepare.handler")

        status_fn = self._fn("set-status", "set_status.handler", env={
            "SECURITY_TOPIC_ARN": self.security_topic.topic_arn, "REVIEWER_TOPIC_ARN": self.reviewer_topic.topic_arn})
        self._ddb(status_fn, "dynamodb:UpdateItem")
        self.security_topic.grant_publish(status_fn)
        self.reviewer_topic.grant_publish(status_fn)

        copy_fn = self._fn("copy-to-documents", "copy_to_documents.handler", timeout=90, env={
            "DOCUMENTS_BUCKET": self.documents.bucket_name, "KMS_KEY_ARN": self.key.key_arn})
        self._s3(copy_fn, "s3:GetObject", self.quarantine.arn_for_objects("uploads/*"))
        self._s3(copy_fn, "s3:PutObject", self.documents.arn_for_objects("documents/*"))
        self._ddb(copy_fn, "dynamodb:UpdateItem")

        textract_start_fn = self._fn("textract-start", "textract_start.handler")
        textract_start_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["textract:StartDocumentTextDetection"], resources=["*"]))
        self._s3(textract_start_fn, "s3:GetObject", self.documents.arn_for_objects("documents/*"))
        self.key.grant(textract_start_fn, "kms:Decrypt")

        textract_check_fn = self._fn("textract-check", "textract_check.handler", timeout=120, memory=512, env=work_env)
        textract_check_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["textract:GetDocumentTextDetection"], resources=["*"]))
        self._s3(textract_check_fn, "s3:PutObject", self.work.arn_for_objects("raw/*"))

        mask_fn = self._fn("mask-pii", "mask_pii.handler", timeout=300, memory=512, env=work_env)
        mask_fn.add_to_role_policy(iam.PolicyStatement(actions=["comprehend:DetectPiiEntities"], resources=["*"]))
        self._s3(mask_fn, "s3:GetObject", self.work.arn_for_objects("raw/*"))
        self._s3(mask_fn, "s3:DeleteObject", self.work.arn_for_objects("raw/*"))
        self._s3(mask_fn, "s3:PutObject", self.work.arn_for_objects("masked/*"))
        self._ddb(mask_fn, "dynamodb:UpdateItem")

        pii_check_fn = self._fn("pii-regex-check", "pii_check.handler", timeout=60, memory=512, env=work_env)
        self._s3(pii_check_fn, "s3:GetObject", self.work.arn_for_objects("masked/*"))

        extract_fn = self._fn("extract-fields", "extract_fields.handler", timeout=300, memory=512, env={
            **work_env, "MODEL_ID": NOVA_PRO, "GUARDRAIL_ID": guardrail.attr_guardrail_id,
            "GUARDRAIL_VERSION": guardrail_version.attr_version})
        extract_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel"],
            resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{NOVA_PRO}"]))
        extract_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:ApplyGuardrail"], resources=[guardrail.attr_guardrail_arn]))
        self._s3(extract_fn, "s3:GetObject", self.work.arn_for_objects("masked/*"))
        self._ddb(extract_fn, "dynamodb:UpdateItem")

        finalize_fn = self._fn("auto-approve", "finalize.handler", env=renewal_env)
        approve_fn = self._fn("approve-api", "approve_api.handler", env=renewal_env)
        for fn in (finalize_fn, approve_fn):
            self._ddb(fn, "dynamodb:GetItem", "dynamodb:UpdateItem")
            fn.add_to_role_policy(iam.PolicyStatement(
                actions=["scheduler:CreateSchedule", "scheduler:UpdateSchedule", "scheduler:DeleteSchedule",
                         "scheduler:GetSchedule"],
                resources=[f"arn:aws:scheduler:{self.region}:{self.account}:schedule/{schedule_group.name}/*"]))
            scheduler_role.grant_pass_role(fn)

        backlog_fn = self._fn("backlog-metrics", "backlog_metrics.handler", timeout=60)
        self._ddb(backlog_fn, "dynamodb:Query")

        # ------------------------------------------------------------------ Step Functions
        self.state_machine = self._state_machine(
            prepare_fn, status_fn, copy_fn, textract_start_fn, textract_check_fn, mask_fn, pii_check_fn,
            extract_fn, finalize_fn)

        # ------------------------------------------------------------------ EventBridge
        events.Rule(
            self, "UploadCreatedRule",
            rule_name=f"{p}-upload-created",
            description="Register each quarantine upload as SCANNING",
            event_pattern=events.EventPattern(
                source=["aws.s3"], detail_type=["Object Created"],
                detail={"bucket": {"name": [self.quarantine.bucket_name]},
                        "object": {"key": [{"prefix": "uploads/"}]}}),
            targets=[targets.LambdaFunction(register_fn, retry_attempts=3)],
        )
        events.Rule(
            self, "ScanResultRule",
            rule_name=f"{p}-scan-result",
            description="GuardDuty malware scan result -> lease pipeline",
            event_pattern=events.EventPattern(
                source=["aws.guardduty"],
                detail_type=["GuardDuty Malware Protection Object Scan Result"],
                detail={"s3ObjectDetails": {"bucketName": [self.quarantine.bucket_name]}}),
            targets=[targets.SfnStateMachine(
                self.state_machine, retry_attempts=3,
                input=events.RuleTargetInput.from_object({"detail": events.EventField.from_path("$.detail")}))],
        )
        events.Rule(
            self, "BacklogMetricsRule",
            rule_name=f"{p}-backlog-metrics",
            schedule=events.Schedule.rate(Duration.minutes(15)),
            targets=[targets.LambdaFunction(backlog_fn)],
        )

        # ------------------------------------------------------------------ Review API (IAM auth)
        api = apigw.RestApi(
            self, "ReviewApi",
            rest_api_name=f"{p}-review-api",
            description="Approve / correct extracted lease fields (SigV4 / IAM auth)",
            endpoint_types=[apigw.EndpointType.REGIONAL],
            cloud_watch_role=False,
            deploy_options=apigw.StageOptions(stage_name="dev", throttling_rate_limit=10, throttling_burst_limit=20),
        )
        approve_res = api.root.add_resource("leases").add_resource("{leaseId}").add_resource("approve")
        approve_res.add_method("POST", apigw.LambdaIntegration(approve_fn),
                               authorization_type=apigw.AuthorizationType.IAM)

        # ------------------------------------------------------------------ Least-privilege policy for the Streamlit app
        app_policy = iam.ManagedPolicy(
            self, "StreamlitAppPolicy",
            managed_policy_name=f"{p}-streamlit-app",
            description="What the local Streamlit demo needs: upload, read lease status, call approve API",
            statements=[
                iam.PolicyStatement(actions=["s3:PutObject"], resources=[self.quarantine.arn_for_objects("uploads/*")]),
                iam.PolicyStatement(actions=["kms:GenerateDataKey", "kms:Decrypt"], resources=[self.key.key_arn]),
                iam.PolicyStatement(actions=["dynamodb:GetItem", "dynamodb:Query"],
                                    resources=[self.table.table_arn, f"{self.table.table_arn}/index/*"]),
                iam.PolicyStatement(actions=["execute-api:Invoke"],
                                    resources=[api.arn_for_execute_api("POST", "/leases/*/approve", "dev")]),
                iam.PolicyStatement(actions=["cloudformation:DescribeStacks"], resources=[self.stack_id]),
            ],
        )

        # ------------------------------------------------------------------ Monitoring
        self._monitoring(extract_fn)

        # ------------------------------------------------------------------ Outputs (read by the Streamlit app and scripts)
        outputs = {
            "QuarantineBucket": self.quarantine.bucket_name,
            "DocumentsBucket": self.documents.bucket_name,
            "WorkBucket": self.work.bucket_name,
            "TableName": self.table.table_name,
            "KmsKeyArn": self.key.key_arn,
            "ApproveApiUrl": api.url,
            "StateMachineArn": self.state_machine.state_machine_arn,
            "SecurityTopicArn": self.security_topic.topic_arn,
            "ReviewerTopicArn": self.reviewer_topic.topic_arn,
            "RenewalTopicArn": self.renewal_topic.topic_arn,
            "GuardrailId": guardrail.attr_guardrail_id,
            "StreamlitAppPolicyArn": app_policy.managed_policy_arn,
            "DashboardName": f"{p}-pipeline",
        }
        for k, v in outputs.items():
            CfnOutput(self, f"Out{k}", value=v, key=k)

    # ====================================================================== helpers
    def _bucket(self, cid: str, name: str, *, versioned: bool = False, lifecycle=None, event_bridge: bool = False,
                write_exempt_principal: str | None = None) -> s3.Bucket:
        b = s3.Bucket(
            self, cid,
            bucket_name=name,
            encryption=s3.BucketEncryption.KMS,
            encryption_key=self.key,
            bucket_key_enabled=True,
            enforce_ssl=True,
            minimum_tls_version=1.2,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
            versioned=versioned,
            lifecycle_rules=lifecycle or [],
            event_bridge_enabled=event_bridge,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        exempt = {}
        if write_exempt_principal:
            # GuardDuty writes one validation object relying on default bucket encryption (still KMS-encrypted)
            exempt = {"ArnNotEquals": {"aws:PrincipalArn": write_exempt_principal}}
        # 1) refuse writes that do not ask for encryption at all
        b.add_to_resource_policy(iam.PolicyStatement(
            sid="DenyUnencryptedWrites",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["s3:PutObject"],
            resources=[b.arn_for_objects("*")],
            conditions={"Null": {"s3:x-amz-server-side-encryption": "true"}, **exempt},
        ))
        # 2) refuse writes that ask for anything other than SSE-KMS with this project's key
        b.add_to_resource_policy(iam.PolicyStatement(
            sid="DenyWritesWithoutThisKmsKey",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["s3:PutObject"],
            resources=[b.arn_for_objects("*")],
            conditions={"StringNotEquals": {"s3:x-amz-server-side-encryption-aws-kms-key-id": self.key.key_arn},
                        "Null": {"s3:x-amz-server-side-encryption": "false"}, **exempt},
        ))
        return b

    def _lock_quarantine(self) -> None:
        q, gd = self.quarantine, self.gd_role.role_arn
        q.add_to_resource_policy(iam.PolicyStatement(
            sid="DenyReadUnlessScannedClean",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["s3:GetObject", "s3:GetObjectVersion"],
            resources=[q.arn_for_objects("*")],
            conditions={
                "StringNotEquals": {f"s3:ExistingObjectTag/{SCAN_TAG}": "NO_THREATS_FOUND"},
                "ArnNotEquals": {"aws:PrincipalArn": gd},
            },
        ))
        q.add_to_resource_policy(iam.PolicyStatement(
            sid="OnlyGuardDutyMaySetScanTag",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["s3:PutObject", "s3:PutObjectTagging", "s3:PutObjectVersionTagging"],
            resources=[q.arn_for_objects("*")],
            conditions={
                "ForAnyValue:StringEquals": {"s3:RequestObjectTagKeys": [SCAN_TAG]},
                "ArnNotEquals": {"aws:PrincipalArn": gd},
            },
        ))
        q.add_to_resource_policy(iam.PolicyStatement(
            sid="OnlyGuardDutyMayRemoveScanTag",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["s3:DeleteObjectTagging", "s3:DeleteObjectVersionTagging"],
            resources=[q.arn_for_objects("*")],
            conditions={"ArnNotEquals": {"aws:PrincipalArn": gd}},
        ))

    def _topic(self, cid: str, name: str, display: str) -> sns.Topic:
        return sns.Topic(self, cid, topic_name=name, display_name=display, master_key=self.key, enforce_ssl=True)

    def _fn(self, name: str, handler: str, *, timeout: int = 30, memory: int = 256, env: dict | None = None):
        fname = f"{self.prefix}-{name}"
        log_group = logs.LogGroup(self, f"{name}-logs", log_group_name=f"/aws/lambda/{fname}",
                                  retention=logs.RetentionDays.ONE_YEAR, removal_policy=RemovalPolicy.DESTROY)
        return lambda_.Function(
            self, f"{name}-fn",
            function_name=fname,
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler=handler,
            code=self.code,
            timeout=Duration.seconds(timeout),
            memory_size=memory,
            log_group=log_group,
            environment={"TABLE_NAME": self.table.table_name, "SERVICE_NAME": self.prefix, **(env or {})},
        )

    def _ddb(self, fn, *actions: str) -> None:
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=list(actions), resources=[self.table.table_arn, f"{self.table.table_arn}/index/*"]))
        self.key.grant(fn, "kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey*", "kms:DescribeKey")

    def _s3(self, fn, action: str, resource: str) -> None:
        fn.add_to_role_policy(iam.PolicyStatement(actions=[action], resources=[resource]))
        if action == "s3:GetObject":
            self.key.grant(fn, "kms:Decrypt")
        elif action == "s3:PutObject":
            self.key.grant(fn, "kms:GenerateDataKey", "kms:Decrypt")

    def _state_machine(self, prepare_fn, status_fn, copy_fn, textract_start_fn, textract_check_fn, mask_fn,
                       pii_check_fn, extract_fn, finalize_fn) -> sfn.StateMachine:
        def invoke(name: str, fn) -> tasks.LambdaInvoke:
            return tasks.LambdaInvoke(self, name, lambda_function=fn, payload_response_only=True,
                                      retry_on_service_exceptions=True)

        def set_status(name: str, status: str, notify: str | None, reason) -> tasks.LambdaInvoke:
            payload = {"leaseId": sfn.JsonPath.string_at("$.leaseId"), "status": status, "reason": reason}
            if notify:
                payload["notify"] = notify
            return tasks.LambdaInvoke(self, name, lambda_function=status_fn, payload_response_only=True,
                                      retry_on_service_exceptions=True, result_path=sfn.JsonPath.DISCARD,
                                      payload=sfn.TaskInput.from_object(payload))

        # failure path: any unexpected error -> FAILED + security alert -> execution Fail (alarm fires)
        failed = set_status("Set FAILED", "FAILED", "security", sfn.JsonPath.string_at("$.error.Error"))
        failed.next(sfn.Fail(self, "Pipeline failed", error="LeasePipelineError"))

        def guarded(task: tasks.LambdaInvoke) -> tasks.LambdaInvoke:
            task.add_catch(failed, errors=["States.ALL"], result_path="$.error")
            return task

        prepare = invoke("Prepare scan result", prepare_fn)
        prepare.add_catch(sfn.Fail(self, "Bad scan event", error="BadEvent"), errors=["States.ALL"])

        infected = set_status("Set INFECTED", "INFECTED", "security", "THREATS_FOUND").next(
            sfn.Succeed(self, "Stopped: infected (file stays locked)"))
        scan_failed = set_status("Set SCAN_FAILED", "SCAN_FAILED", "security",
                                 sfn.JsonPath.string_at("$.scanResult")).next(
            sfn.Succeed(self, "Stopped: scan failed (file stays locked)"))

        copy = guarded(invoke("Copy to documents bucket", copy_fn))
        copy.add_retry(errors=["ClientError"], interval=Duration.seconds(10), max_attempts=2, backoff_rate=2)
        start_textract = guarded(invoke("Start Textract", textract_start_fn))
        start_textract.add_retry(errors=["ProvisionedThroughputExceededException", "ThrottlingException",
                                         "LimitExceededException", "ClientError"],
                                 interval=Duration.seconds(15), max_attempts=4, backoff_rate=2)
        wait = sfn.Wait(self, "Wait for Textract", time=sfn.WaitTime.duration(Duration.seconds(10)))
        check = guarded(invoke("Check Textract", textract_check_fn))
        mask = guarded(invoke("Mask PII (Comprehend)", mask_fn))
        mask.add_retry(errors=["ClientError"], interval=Duration.seconds(10), max_attempts=3, backoff_rate=2)
        regex = guarded(invoke("Regex PII backstop", pii_check_fn))
        extract = guarded(invoke("Extract fields (Bedrock)", extract_fn))
        # Bedrock throttling / model timeouts surface as TaskFailed with the botocore exception name
        extract.add_retry(errors=["States.TaskFailed"], interval=Duration.seconds(20), max_attempts=3, backoff_rate=2)
        check.add_retry(errors=["ProvisionedThroughputExceededException", "ThrottlingException", "ClientError"],
                        interval=Duration.seconds(10), max_attempts=3, backoff_rate=2)
        auto_approve = guarded(invoke("Auto-approve", finalize_fn)).next(sfn.Succeed(self, "Approved"))

        blocked_regex = set_status("Set BLOCKED_PII (regex)", "BLOCKED_PII", "security",
                                   sfn.JsonPath.format("REGEX:{}", sfn.JsonPath.string_at("$.piiTypes"))).next(
            sfn.Succeed(self, "Stopped: PII found after masking"))
        blocked_gr_pii = set_status("Set BLOCKED_PII (guardrail)", "BLOCKED_PII", "security", "GUARDRAIL_PII").next(
            sfn.Succeed(self, "Stopped: guardrail PII"))
        blocked_injection = set_status("Set BLOCKED_INJECTION", "BLOCKED_INJECTION", "security",
                                       "GUARDRAIL_PROMPT_ATTACK").next(
            sfn.Succeed(self, "Stopped: prompt injection"))
        review = set_status("Set PENDING_REVIEW", "PENDING_REVIEW", "reviewer", "LOW_CONFIDENCE").next(
            sfn.Succeed(self, "Waiting for reviewer"))

        confidence_gate = (sfn.Choice(self, "All fields >= 0.85?")
                           .when(sfn.Condition.boolean_equals("$.allHigh", True), auto_approve)
                           .otherwise(review))
        after_extract = (sfn.Choice(self, "Guardrail outcome")
                         .when(sfn.Condition.string_equals("$.outcome", "GUARDRAIL_PII"), blocked_gr_pii)
                         .when(sfn.Condition.string_equals("$.outcome", "GUARDRAIL_INJECTION"), blocked_injection)
                         .otherwise(confidence_gate))
        pii_gate = (sfn.Choice(self, "PII left after masking?")
                    .when(sfn.Condition.boolean_equals("$.piiFound", True), blocked_regex)
                    .otherwise(extract.next(after_extract)))
        textract_done = (sfn.Choice(self, "Textract finished?")
                         .when(sfn.Condition.string_equals("$.textractStatus", "IN_PROGRESS"), wait)
                         .otherwise(mask.next(regex).next(pii_gate)))
        clean_path = copy.next(start_textract).next(wait).next(check).next(textract_done)

        scan_choice = (sfn.Choice(self, "Scan result?")
                       .when(sfn.Condition.string_equals("$.scanResult", "NO_THREATS_FOUND"), clean_path)
                       .when(sfn.Condition.string_equals("$.scanResult", "THREATS_FOUND"), infected)
                       .otherwise(scan_failed))  # UNSUPPORTED / ACCESS_DENIED / FAILED / anything else

        log_group = logs.LogGroup(self, "PipelineLogs", log_group_name=f"/aws/states/{self.prefix}-pipeline",
                                  retention=logs.RetentionDays.ONE_YEAR, removal_policy=RemovalPolicy.DESTROY)
        return sfn.StateMachine(
            self, "Pipeline",
            state_machine_name=f"{self.prefix}-pipeline",
            definition_body=sfn.DefinitionBody.from_chainable(prepare.next(scan_choice)),
            timeout=Duration.minutes(60),
            logs=sfn.LogOptions(destination=log_group, level=sfn.LogLevel.ERROR, include_execution_data=False),
        )

    def _monitoring(self, extract_fn) -> None:
        def m(name: str, stat: str = "Sum", minutes: int = 5) -> cw.Metric:
            return cw.Metric(namespace="LeaseAbstraction", metric_name=name, dimensions_map={"Service": self.prefix},
                             statistic=stat, period=Duration.minutes(minutes))

        action = cw_actions.SnsAction(self.security_topic)

        def alarm(cid: str, metric: cw.IMetric, threshold: float, desc: str, periods: int = 1):
            a = cw.Alarm(self, cid, alarm_name=f"{self.prefix}-{cid}", metric=metric, threshold=threshold,
                         evaluation_periods=periods, alarm_description=desc,
                         comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                         treat_missing_data=cw.TreatMissingData.NOT_BREACHING)
            a.add_alarm_action(action)
            return a

        sm = self.state_machine
        alarm("sfn-failures", sm.metric_failed(period=Duration.minutes(5)), 1, "Pipeline execution failed")
        alarm("sfn-timeouts", sm.metric_timed_out(period=Duration.minutes(5)), 1, "Pipeline execution timed out")
        alarm("infected", m("Infected"), 1, "Malware found in an upload (file locked in quarantine)")
        alarm("scan-failed", m("ScanFailed"), 1, "Malware scan failed/unsupported (file locked in quarantine)")
        alarm("blocked-pii", m("BlockedPII"), 1, "PII found after masking; lease blocked before Bedrock")
        alarm("bedrock-errors", m("BedrockErrors"), 3, "Bedrock errors or invalid model output")
        alarm("review-backlog", m("ReviewBacklog", "Maximum", 15), 5, "5+ leases waiting for review for an hour",
              periods=4)
        alarm("stuck-in-pipeline", m("StuckInPipeline", "Maximum", 15), 1,
              "Uploads stuck in SCANNING/PROCESSING for over an hour", periods=2)

        dash = cw.Dashboard(self, "Dashboard", dashboard_name=f"{self.prefix}-pipeline")
        dash.add_widgets(
            cw.TextWidget(markdown=f"# {self.prefix} lease abstraction pipeline\n"
                                   "Counts only. Logs contain ids, statuses and PII *types*, never document text.",
                          width=24, height=2),
        )
        dash.add_widgets(
            cw.GraphWidget(title="Step Functions executions", width=12, left=[
                sm.metric_started(period=Duration.minutes(5)), sm.metric_succeeded(period=Duration.minutes(5)),
                sm.metric_failed(period=Duration.minutes(5)), sm.metric_timed_out(period=Duration.minutes(5))]),
            cw.GraphWidget(title="Security outcomes", width=12, left=[
                m("Infected"), m("ScanFailed"), m("BlockedPII"), m("BlockedInjection"), m("GuardrailBlocked")]),
        )
        dash.add_widgets(
            cw.GraphWidget(title="Review & approvals", width=12, left=[
                m("SentToReview"), m("AutoApproved"), m("Approved"), m("Corrected")],
                right=[m("ReviewBacklog", "Maximum", 15), m("StuckInPipeline", "Maximum", 15)]),
            cw.GraphWidget(title="Bedrock", width=12, left=[
                m("BedrockErrors"), m("SchemaValidationFailed"),
                extract_fn.metric_errors(period=Duration.minutes(5))],
                right=[extract_fn.metric_duration(period=Duration.minutes(5), statistic="p90")]),
        )
        dash.add_widgets(
            cw.SingleValueWidget(title="Review backlog (now)", width=6,
                                 metrics=[m("ReviewBacklog", "Maximum", 15)]),
            cw.SingleValueWidget(title="Last 24h", width=18, period=Duration.hours(24), set_period_to_time_range=False,
                                 metrics=[m("Infected", minutes=1440), m("ScanFailed", minutes=1440),
                                          m("BlockedPII", minutes=1440), m("AutoApproved", minutes=1440),
                                          m("SentToReview", minutes=1440)]),
        )
