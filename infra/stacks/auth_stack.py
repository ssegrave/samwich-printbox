"""SamwichAuth stack (docs/CLOUD.md stage 6): sign-in for samwichshop.com.

- Cognito user pool `samwich-users`: accounts are created only by Samuel (no self sign-up), sign-in
  with email + password, MFA optional (authenticator app; admins turn it on, and the stage 7 API will
  refuse admin actions from an account without it). Groups: admins, uploaders.
- App client `samwich-site`: the website (a public client: no secret, authorization code + PKCE).
- Managed login (Cognito's hosted sign-in pages) at https://auth.samwichshop.com.
The user pool keeps everyone's accounts, so it has deletion protection and is RETAINed.
"""
from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cognito as cognito
import jsii
from aws_cdk import aws_route53 as route53
from constructs import Construct

from stacks.site_stack import DOMAIN, HOSTED_ZONE_ID

AUTH_DOMAIN = f"auth.{DOMAIN}"
SITE_URLS = [f"https://{DOMAIN}", "http://localhost:4321"]  # live site + `npm run dev`
CLOUDFRONT_ZONE_ID = "Z2FDTNDATAQYW2"  # fixed Route 53 zone id for every CloudFront alias


@jsii.implements(route53.IAliasRecordTarget)
class CognitoDomainTarget:
    """DNS alias to the CloudFront endpoint Cognito runs for a custom domain.

    CDK's own UserPoolDomainTarget still uses a deprecated lookup (an extra Lambda custom
    resource); the endpoint is available directly from CloudFormation, so use that.
    """

    def __init__(self, domain: cognito.UserPoolDomain) -> None:
        self._domain = domain

    def bind(self, _record, _zone=None) -> route53.AliasRecordTargetConfig:
        return route53.AliasRecordTargetConfig(
            dns_name=self._domain.cloud_front_endpoint, hosted_zone_id=CLOUDFRONT_ZONE_ID)


class AuthStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        zone = route53.HostedZone.from_hosted_zone_attributes(
            self, "Zone", hosted_zone_id=HOSTED_ZONE_ID, zone_name=DOMAIN)

        pool = cognito.UserPool(
            self, "Users",
            user_pool_name="samwich-users",
            feature_plan=cognito.FeaturePlan.ESSENTIALS,  # managed login; free up to 10k users/month
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            sign_in_case_sensitive=False,
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            standard_attributes=cognito.StandardAttributes(
                email=cognito.StandardAttribute(required=True, mutable=True),
                given_name=cognito.StandardAttribute(required=False, mutable=True),
            ),
            mfa=cognito.Mfa.OPTIONAL,
            mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            password_policy=cognito.PasswordPolicy(
                min_length=12, require_lowercase=True, require_uppercase=True,
                require_digits=True, require_symbols=False,
                temp_password_validity=Duration.days(7),
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            user_invitation=cognito.UserInvitationConfig(
                email_subject="Your account for The Samwich Shop",
                email_body=(
                    "Hi! An account has been made for you at The Samwich Shop.<br><br>"
                    "Sign in at https://samwichshop.com with:<br>"
                    "Email: {username}<br>Temporary password: {####}<br><br>"
                    "You'll pick your own password the first time you sign in. "
                    "The temporary password works for 7 days."
                ),
            ),
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        cognito.UserPoolGroup(
            self, "Admins", user_pool=pool, group_name="admins", precedence=0,
            description="Run the print queue: approve/reject jobs, open files in the slicer.")
        cognito.UserPoolGroup(
            self, "Uploaders", user_pool=pool, group_name="uploaders", precedence=10,
            description="May upload print files on the website.")
        cognito.UserPoolGroup(
            self, "Senders", user_pool=pool, group_name="senders", precedence=20,
            description="May allow their home network to reach the P1S and send from the slicer (stage 9.2).")

        client = pool.add_client(
            "SiteClient",
            user_pool_client_name="samwich-site",
            generate_secret=False,  # runs in the browser, so it can't keep a secret (PKCE instead)
            auth_flows=cognito.AuthFlow(user_srp=True),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[
                    cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE,
                    # Lets the signed-in user manage their own account (e.g. set up MFA) - stage 6.3.
                    cognito.OAuthScope.COGNITO_ADMIN,
                ],
                callback_urls=[f"{u}/auth/callback/" for u in SITE_URLS],
                logout_urls=[f"{u}/" for u in SITE_URLS],
            ),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
            id_token_validity=Duration.hours(1),
            access_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(7),
            prevent_user_existence_errors=True,
            enable_token_revocation=True,
        )

        # Sign-in pages at auth.samwichshop.com (needs its own certificate; Cognito serves it through
        # a CloudFront distribution it manages, which the DNS alias points to).
        auth_cert = acm.Certificate(
            self, "AuthCert",
            domain_name=AUTH_DOMAIN,
            validation=acm.CertificateValidation.from_dns(zone),
        )
        domain = pool.add_domain(
            "Domain",
            custom_domain=cognito.CustomDomainOptions(domain_name=AUTH_DOMAIN, certificate=auth_cert),
            managed_login_version=cognito.ManagedLoginVersion.NEWER_MANAGED_LOGIN,
        )
        route53.ARecord(
            self, "AuthA", zone=zone, record_name=AUTH_DOMAIN,
            target=route53.RecordTarget.from_alias(CognitoDomainTarget(domain)))

        # The newer managed login needs a style for the app client; start with Cognito's defaults
        # (logo and Deli counter colours can be added later).
        cognito.CfnManagedLoginBranding(
            self, "LoginBranding",
            user_pool_id=pool.user_pool_id,
            client_id=client.user_pool_client_id,
            use_cognito_provided_values=True,
        )

        CfnOutput(self, "UserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "SiteClientId", value=client.user_pool_client_id)
        CfnOutput(self, "AuthUrl", value=f"https://{AUTH_DOMAIN}")
