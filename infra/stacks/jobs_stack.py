"""SamwichJobs stack (docs/CLOUD.md stage 4.4).

- DynamoDB table `samwich-jobs`: one item per job (jobId), plus an index by status + createdAt
  for the admin queue page (stage 7).
- Lambda `samwich-validator` (services/validator + watcher/parse3mf.py): runs on every new
  object under incoming/ in the jobs bucket.
The jobs bucket itself was made by hand in stage 4.1 and is only referenced here, not managed.
"""
import shutil
from pathlib import Path

from aws_cdk import Duration, RemovalPolicy, Size, Stack
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_notifications as s3n
from constructs import Construct

REPO = Path(__file__).resolve().parents[2]
JOBS_BUCKET = "samwich-printbox-jobs-084828595191"


def stage_validator_code() -> str:
    """Copy the Lambda's files into one folder (the handler + the shared parser from watcher/)."""
    out = REPO / "infra" / ".build" / "validator"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    for src in ("services/validator/handler.py", "services/validator/validate.py", "watcher/parse3mf.py"):
        shutil.copy2(REPO / src, out)
    return str(out)


class JobsStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        table = dynamodb.Table(
            self, "JobsTable",
            table_name="samwich-jobs",
            partition_key=dynamodb.Attribute(name="jobId", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,  # keep the data even if the stack is deleted
        )
        table.add_global_secondary_index(
            index_name="byStatus",
            partition_key=dynamodb.Attribute(name="status", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="createdAt", type=dynamodb.AttributeType.STRING),
        )
        # Stage 8: "Your uploads" on the website. Only web uploads have uploaderId, so only they are indexed.
        table.add_global_secondary_index(
            index_name="byUploader",
            partition_key=dynamodb.Attribute(name="uploaderId", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="createdAt", type=dynamodb.AttributeType.STRING),
        )

        log_group = logs.LogGroup(
            self, "ValidatorLogs",
            log_group_name="/aws/lambda/samwich-validator",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        validator = lambda_.Function(
            self, "Validator",
            function_name="samwich-validator",
            description="Validates sliced 3MF uploads in incoming/ and records the job",
            runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64,
            handler="handler.lambda_handler",
            code=lambda_.Code.from_asset(stage_validator_code()),
            memory_size=1024,
            timeout=Duration.minutes(2),
            ephemeral_storage_size=Size.mebibytes(1024),  # /tmp holds the file being checked
            environment={"JOBS_TABLE": table.table_name},
            log_group=log_group,
        )

        bucket = s3.Bucket.from_bucket_name(self, "JobsBucket", JOBS_BUCKET)
        objects = f"arn:aws:s3:::{JOBS_BUCKET}"
        # Read + remove what arrives in incoming/; write only the three output prefixes.
        validator.add_to_role_policy(iam.PolicyStatement(
            actions=["s3:GetObject", "s3:DeleteObject"], resources=[f"{objects}/incoming/*"]))
        validator.add_to_role_policy(iam.PolicyStatement(
            actions=["s3:PutObject"],
            resources=[f"{objects}/approved/*", f"{objects}/rejected/*", f"{objects}/thumbnails/*"]))
        table.grant(validator, "dynamodb:PutItem")

        bucket.add_event_notification(
            s3.EventType.OBJECT_CREATED,
            s3n.LambdaDestination(validator),
            s3.NotificationKeyFilter(prefix="incoming/"),
        )
