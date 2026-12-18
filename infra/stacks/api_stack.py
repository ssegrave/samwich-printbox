"""SamwichApi stack (docs/CLOUD.md stage 7.1): the jobs API at https://api.samwichshop.com.

Browser (signed in) -> API Gateway HTTP API (checks the Cognito access token) -> Lambda samwich-api
-> DynamoDB samwich-jobs + short-lived S3 links. The Lambda also requires group `admins` + MFA.
The table, bucket and user pool belong to other stacks / were made by hand; referenced by name here.
"""
import shutil
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_authorizers as authorizers
from aws_cdk import aws_apigatewayv2_integrations as integrations
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as events_targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as targets
from constructs import Construct

from stacks.jobs_stack import JOBS_BUCKET
from stacks.site_stack import DOMAIN, HOSTED_ZONE_ID

REPO = Path(__file__).resolve().parents[2]
API_DOMAIN = f"api.{DOMAIN}"
USER_POOL_ID = "us-east-1_DDFCXbIsA"  # SamwichAuth outputs (stage 6.1)
SITE_CLIENT_ID = "5dua9cdgqdasgr7gdpkm65u1ae"
JOBS_TABLE = "samwich-jobs"
ALLOWED_ORIGINS = [f"https://{DOMAIN}", "http://localhost:4321"]
# Stage 9.2: senders' home networks. Each security-group rule that uses the list counts as MAX_SENDER_NETWORKS
# rules against the group's limit (60), and the P1S needs 5 port rules: 5 x 10 = 50.
MAX_SENDER_NETWORKS = 10


def stage_api_code() -> str:
    out = REPO / "infra" / ".build" / "api"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    shutil.copy2(REPO / "services" / "api" / "app.py", out)
    return str(out)


class ApiStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        account, region = Stack.of(self).account, Stack.of(self).region
        zone = route53.HostedZone.from_hosted_zone_attributes(
            self, "Zone", hosted_zone_id=HOSTED_ZONE_ID, zone_name=DOMAIN)

        log_group = logs.LogGroup(
            self, "ApiLogs",
            log_group_name="/aws/lambda/samwich-api",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )
        # Stage 9.2: the only addresses (besides Tailscale) that may reach the P1S's ports. The security group
        # on samwich-bambuddy (made by hand, not in CDK) references this list; the API Lambda fills it.
        senders = ec2.CfnPrefixList(
            self, "SenderNetworks",
            prefix_list_name="samwich-sender-networks",
            address_family="IPv4",
            max_entries=MAX_SENDER_NETWORKS,
        )
        senders_arn = f"arn:aws:ec2:{region}:{account}:prefix-list/{senders.attr_prefix_list_id}"

        fn = lambda_.Function(
            self, "ApiFn",
            function_name="samwich-api",
            description="Jobs API for the samwichshop.com admin queue",
            runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64,
            handler="app.lambda_handler",
            code=lambda_.Code.from_asset(stage_api_code()),
            memory_size=256,
            timeout=Duration.seconds(25),  # "Allow my network" waits for prefix-list changes (API limit is 30 s)
            environment={"JOBS_TABLE": JOBS_TABLE, "JOBS_BUCKET": JOBS_BUCKET, "USER_POOL_ID": USER_POOL_ID,
                         "PREFIX_LIST_ID": senders.attr_prefix_list_id},
            log_group=log_group,
        )

        # Least privilege: read/update jobs (no delete), read files for links, look up MFA + email.
        table_arn = f"arn:aws:dynamodb:{region}:{account}:table/{JOBS_TABLE}"
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:UpdateItem"], resources=[table_arn]))
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:Query"],
            resources=[f"{table_arn}/index/byStatus", f"{table_arn}/index/byUploader"]))
        # Stage 8: sign one-time upload forms. Only into incoming/web/ (the validator takes it from there).
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["s3:PutObject"], resources=[f"arn:aws:s3:::{JOBS_BUCKET}/incoming/web/*"]))
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["s3:GetObject"],
            resources=[f"arn:aws:s3:::{JOBS_BUCKET}/approved/*", f"arn:aws:s3:::{JOBS_BUCKET}/thumbnails/*"]))
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["cognito-idp:AdminGetUser"],
            resources=[f"arn:aws:cognito-idp:{region}:{account}:userpool/{USER_POOL_ID}"]))

        # Stage 9.2: change only the senders' list. (Describe can't be limited to one list; it's read-only.)
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["ec2:GetManagedPrefixListEntries", "ec2:ModifyManagedPrefixList"], resources=[senders_arn]))
        fn.add_to_role_policy(iam.PolicyStatement(actions=["ec2:DescribeManagedPrefixLists"], resources=["*"]))
        # Daily: drop expired networks (the Lambda sees source "aws.events" and runs only the cleanup).
        events.Rule(
            self, "SenderNetworkCleanup",
            description="Remove expired sender networks from samwich-sender-networks (CLOUD.md 9.2)",
            schedule=events.Schedule.cron(minute="0", hour="9"),  # 09:00 UTC = 4-5 am US Eastern
            targets=[events_targets.LambdaFunction(fn, retry_attempts=2)],
        )

        # api.samwichshop.com (own certificate, like auth.).
        cert = acm.Certificate(
            self, "ApiCert", domain_name=API_DOMAIN, validation=acm.CertificateValidation.from_dns(zone))
        domain = apigw.DomainName(self, "ApiDomain", domain_name=API_DOMAIN, certificate=cert)

        # Only tokens issued by our user pool to the website's app client get through.
        jwt = authorizers.HttpJwtAuthorizer(
            "CognitoJwt",
            f"https://cognito-idp.{region}.amazonaws.com/{USER_POOL_ID}",
            jwt_audience=[SITE_CLIENT_ID],
        )
        api = apigw.HttpApi(
            self, "Api",
            api_name="samwich-api",
            description="samwichshop.com jobs API",
            create_default_stage=False,
            disable_execute_api_endpoint=True,  # only reachable at api.samwichshop.com
            default_authorizer=jwt,
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=ALLOWED_ORIGINS,
                allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST],
                allow_headers=["authorization", "content-type"],
                max_age=Duration.days(1),
            ),
        )
        stage = apigw.HttpStage(
            self, "DefaultStage", http_api=api, stage_name="$default", auto_deploy=True,
            throttle=apigw.ThrottleSettings(rate_limit=20, burst_limit=40),  # caps abuse/cost
        )
        apigw.ApiMapping(self, "ApiMapping", api=api, domain_name=domain, stage=stage)

        integration = integrations.HttpLambdaIntegration("ApiFnIntegration", fn)
        for method, path in (("GET", "/me"), ("GET", "/jobs"), ("GET", "/jobs/{id}"),
                             ("POST", "/jobs/{id}/status"), ("POST", "/jobs/{id}/download"),
                             ("POST", "/uploads"), ("GET", "/uploads"),
                             ("GET", "/network"), ("POST", "/network")):
            api.add_routes(path=path, methods=[apigw.HttpMethod(method)], integration=integration)

        route53.ARecord(
            self, "ApiA", zone=zone, record_name=API_DOMAIN,
            target=route53.RecordTarget.from_alias(
                targets.ApiGatewayv2DomainProperties(domain.regional_domain_name, domain.regional_hosted_zone_id)))

        CfnOutput(self, "ApiUrl", value=f"https://{API_DOMAIN}")
        CfnOutput(self, "SenderNetworksPrefixList", value=senders.attr_prefix_list_id)
