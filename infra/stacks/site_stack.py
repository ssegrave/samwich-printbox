"""SamwichSite stack (docs/CLOUD.md stage 5): the public website samwichshop.com.

Visitor -> Route 53 (DNS) -> CloudFront (CDN, HTTPS with the ACM certificate) -> private S3 bucket.
- The bucket is private: only this CloudFront distribution may read it (Origin Access Control).
- A small CloudFront Function runs on every request: www.samwichshop.com -> 301 to samwichshop.com,
  and "/about/" -> "/about/index.html" (S3 has no folder index pages on its own).
- BucketDeployment uploads site/dist (the `npm run build` output) and clears CloudFront's cache.
- print.samwichshop.com -> the Bambuddy EC2 Elastic IP, so slicer senders get a name, not an IP.
The hosted zone came with the domain purchase (Dec 15 2026); it is referenced here, not managed.
"""
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as targets
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from constructs import Construct

REPO = Path(__file__).resolve().parents[2]
SITE_DIST = REPO / "site" / "dist"

DOMAIN = "samwichshop.com"
WWW = f"www.{DOMAIN}"
HOSTED_ZONE_ID = "Z0987295IO4IM1EVTG50"
BAMBUDDY_EIP = "3.230.59.163"

# Runs at the CloudFront edge on each viewer request (cloudfront-js-2.0 runtime).
EDGE_FUNCTION = f"""
function handler(event) {{
  var req = event.request;
  var host = req.headers.host ? req.headers.host.value : '';
  if (host === '{WWW}') {{
    return {{
      statusCode: 301,
      statusDescription: 'Moved Permanently',
      headers: {{ location: {{ value: 'https://{DOMAIN}' + req.uri }} }}
    }};
  }}
  var uri = req.uri;
  if (uri.endsWith('/')) {{
    req.uri = uri + 'index.html';
  }} else if (uri.lastIndexOf('.') < uri.lastIndexOf('/')) {{
    req.uri = uri + '/index.html';
  }}
  return req;
}}
"""


class SiteStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        if not (SITE_DIST / "index.html").exists():
            raise SystemExit(f"{SITE_DIST} has no index.html - run `npm run build` in site/ first.")

        zone = route53.HostedZone.from_hosted_zone_attributes(
            self, "Zone", hosted_zone_id=HOSTED_ZONE_ID, zone_name=DOMAIN)

        # TLS certificate for the apex and www. DNS validation: CDK adds the proof records to the
        # zone and ACM renews it automatically. CloudFront requires the cert in us-east-1 (we are).
        cert = acm.Certificate(
            self, "SiteCert",
            domain_name=DOMAIN,
            subject_alternative_names=[WWW],
            validation=acm.CertificateValidation.from_dns(zone),
        )

        # Private bucket for the built site. Its contents are rebuilt from site/ on every deploy,
        # but RETAIN keeps it if the stack is ever deleted (nothing is lost by accident).
        bucket = s3.Bucket(
            self, "SiteBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
            removal_policy=RemovalPolicy.RETAIN,
        )

        edge_fn = cloudfront.Function(
            self, "EdgeFn",
            function_name="samwich-site-edge",
            comment="www -> apex redirect; folder URLs -> index.html",
            code=cloudfront.FunctionCode.from_inline(EDGE_FUNCTION),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
        )

        distribution = cloudfront.Distribution(
            self, "SiteCdn",
            comment="samwichshop.com",
            domain_names=[DOMAIN, WWW],
            certificate=cert,
            default_root_object="index.html",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,  # US/Canada/Europe edges: cheapest
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
                compress=True,
                function_associations=[cloudfront.FunctionAssociation(
                    function=edge_fn, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST)],
            ),
            # A missing page: S3 says 403 (CloudFront may not list the bucket) -> our 404 page.
            error_responses=[cloudfront.ErrorResponse(
                http_status=403, response_http_status=404, response_page_path="/404.html",
                ttl=Duration.minutes(5))],
        )

        # DNS: apex + www -> CloudFront (alias records, IPv4 and IPv6).
        cdn_target = route53.RecordTarget.from_alias(targets.CloudFrontTarget(distribution))
        for name, rec in ((DOMAIN, "Apex"), (WWW, "Www")):
            route53.ARecord(self, f"{rec}A", zone=zone, record_name=name, target=cdn_target)
            route53.AaaaRecord(self, f"{rec}Aaaa", zone=zone, record_name=name, target=cdn_target)

        # print.samwichshop.com -> Bambuddy virtual printer host (EC2 Elastic IP).
        route53.ARecord(
            self, "PrintA", zone=zone, record_name=f"print.{DOMAIN}",
            target=route53.RecordTarget.from_ip_addresses(BAMBUDDY_EIP),
            ttl=Duration.minutes(5),
        )

        # Upload site/dist and clear CloudFront's cache so the new pages show right away.
        s3deploy.BucketDeployment(
            self, "DeploySite",
            sources=[s3deploy.Source.asset(str(SITE_DIST))],
            destination_bucket=bucket,
            distribution=distribution,
            distribution_paths=["/*"],
            prune=True,  # remove files that are no longer in dist/
            memory_limit=512,
        )

        CfnOutput(self, "SiteUrl", value=f"https://{DOMAIN}")
        CfnOutput(self, "CloudFrontDomain", value=distribution.distribution_domain_name)
        CfnOutput(self, "SiteBucketName", value=bucket.bucket_name)
