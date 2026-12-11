# Cloud setup (AWS) - log and guardrails

Moving the always-on parts (Bambuddy virtual printers + PrintBox processor) off samdesk
onto AWS, step by step so Samuel learns each piece. **Each step: Claude asks "do it
yourself (guided) or have me do it?"** (decided Dec 11 2026). Claude acts through Claude
Code + `--profile samwich`, or the console in Samuel's Chrome (Claude in Chrome).

## Account
| Item | Value |
|---|---|
| Account name | ssegrave |
| Account ID | `084828595191` |
| Region | `us-east-1` (N. Virginia) |
| CLI profile | `samwich` (IAM Identity Center / SSO, short-lived credentials) |
| Budget alert | $20/month |

## Guardrails (Claude Code: follow every time)
- **Never use the default AWS profile.** Samuel's PCs may hold Higher Logic (work)
  credentials. Every AWS command uses `--profile samwich` (or `AWS_PROFILE=samwich`).
- **Check the account before any command that creates, changes or deletes anything:**
  `aws sts get-caller-identity --profile samwich` must return Account `084828595191`.
  If it doesn't, stop and tell Samuel.
- **Ask before creating resources** and say what will be created, in which account/region.
- No long-lived access keys (no IAM user keys, never root keys). Use `aws sso login --profile samwich`.
- No public inbound ports on EC2: admin via SSM Session Manager, slicers reach Bambuddy over Tailscale.
- CDK stacks (later) pin `env: { account: "084828595191", region: "us-east-1" }`.

## Stages
1. AWS basics
   - [x] 1.1 Account created; root user MFA on (no root access keys)
   - [x] 1.2 IAM Identity Center enabled (with AWS Organizations); user `samuel` assigned
     AdministratorAccess on the account; signs in via the access portal (IPv4 `awsapps.com/start` URL)
   - [ ] 1.2b Retire the old classic IAM user `samuel` (delete access keys + console password, then the user)
   - [x] 1.3 $20/month budget alert (`samwich-monthly`; emails at 85% + 100% actual, 100% forecast)
   - [x] 1.4 AWS CLI v2 + `aws configure sso` -> profile `samwich` (SSO session `samwich`); get-caller-identity
     returns 084828595191 as `AWSReservedSSO_AdministratorAccess_.../samuel`. Renew: `aws sso login --profile samwich`.
     Skipped `aws configure agent-toolkit` (it signs with the DEFAULT profile + installs globally); revisit later pinned to `samwich`.
2. EC2 instance (`samwich-bambuddy`)
   - [x] 2.1 Account plan: pre-existing account, outside the free window -> on-demand pricing (~$17.50/mo for stage 2;
     $20 budget is tight - consider $25)
   - [x] 2.2 IAM role `samwich-bambuddy-ec2` (EC2 trust; AmazonSSMManagedInstanceCore only for now)
   - [ ] 2.3 Launch: t4g.small (arm64, 2 GiB; Bambuddy publishes arm64 images), Ubuntu Server 24.04 LTS arm64,
     20 GiB gp3, default VPC + public IPv4 (outbound only), security group with NO inbound rules,
     no key pair, IMDSv2 required, instance role from 2.2. Est. ~$17.50/mo (instance ~$12.26 +
     public IPv4 ~$3.65 + gp3 ~$1.60)
   - [ ] 2.4 Connect with Session Manager (console + `aws ssm start-session --profile samwich`)
   - [ ] 2.5 Tailscale joined (tag the node; Tailscale SSH off), OS updates + unattended-upgrades
3. Bambuddy on EC2 (Docker, host networking); virtual P1S bound to the Tailscale IP;
   new CA cert into slicers' printer.cer; names start with `zz` (sort last in Bambu Studio)
4. Bridge + processor: Bambuddy archive -> S3 -> Lambda -> Notion row
   - S3 bucket: prefixes `incoming/` -> `approved/` | `rejected/`; versioning on; public access blocked
   - EC2 instance role may only `s3:PutObject` to `incoming/` (no read/list/delete)
   - Lambda on `incoming/` uploads: validate (reuse `parse_3mf`), move to approved/rejected,
     write the Notion row. Notion token lives with the Lambda (Secrets Manager), never on EC2
   - EC2 requires IMDSv2 (set at launch in stage 2)
5. Opener update: download job file from S3 on click
6. Virtual H3C (second IP reachable over Tailscale)
7. Retire samdesk Bambuddy + watcher; update docs

Related: `docs/INTAKE_SPEC.md` (customer intake design from the Bambuddy vs SimplyPrint
chat; S3 incoming/approved/rejected + Lambda validator ideas for stage 4).

Not moving: printer status monitor (needs the home LAN) - stays at home until an
always-on home device exists.
