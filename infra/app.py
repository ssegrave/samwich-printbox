#!/usr/bin/env python3
"""CDK app for samwichshop.com / PrintBox cloud (docs/CLOUD.md).

Every stack is pinned to the samwich account + region (CLOUD.md guardrail), so a deploy with
the wrong credentials fails instead of creating things in another account.
Run from infra/ with the venv active:  cdk diff --profile samwich  /  cdk deploy --profile samwich
"""
import aws_cdk as cdk

from stacks.api_stack import ApiStack
from stacks.auth_stack import AuthStack
from stacks.jobs_stack import JobsStack
from stacks.site_stack import SiteStack

ENV = cdk.Environment(account="084828595191", region="us-east-1")

app = cdk.App()
cdk.Tags.of(app).add("Project", "samwich-printbox")

JobsStack(app, "SamwichJobs", env=ENV, termination_protection=True,
          description="PrintBox jobs: validator Lambda on S3 incoming/ + DynamoDB jobs table (CLOUD.md 4.4)")
SiteStack(app, "SamwichSite", env=ENV, termination_protection=True,
          description="samwichshop.com: S3 + CloudFront + ACM cert + Route 53 records (CLOUD.md 5)")
AuthStack(app, "SamwichAuth", env=ENV, termination_protection=True,
          description="samwichshop.com sign-in: Cognito user pool, groups, managed login (CLOUD.md 6)")
ApiStack(app, "SamwichApi", env=ENV, termination_protection=True,
         description="samwichshop.com jobs API: HTTP API + Lambda at api.samwichshop.com (CLOUD.md 7.1)")

app.synth()
