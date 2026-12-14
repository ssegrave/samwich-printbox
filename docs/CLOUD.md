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
| Budget alert | `samwich-monthly` $25/month (plus legacy `Big Monthly Budget` $50) |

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
   - [x] 1.3 Budget alert. (Dec 13 audit: `samwich-monthly` didn't actually exist; created then at $25 - see 2.3b.)
   - [x] 1.4 AWS CLI v2 + `aws configure sso` -> profile `samwich` (SSO session `samwich`); get-caller-identity
     returns 084828595191 as `AWSReservedSSO_AdministratorAccess_.../samuel`. Renew: `aws sso login --profile samwich`.
     Skipped `aws configure agent-toolkit` (it signs with the DEFAULT profile + installs globally); revisit later pinned to `samwich`.
2. EC2 instance (`samwich-bambuddy`)
   - [x] 2.1 Account plan: pre-existing account, outside the free window -> on-demand pricing (~$17.50/mo for stage 2;
     $20 budget is tight - consider $25)
   - [x] 2.2 IAM role `samwich-bambuddy-ec2` (EC2 trust; AmazonSSMManagedInstanceCore only for now)
   - [x] 2.3 Launched Dec 11 2026: `i-07577598f5d257a36` (`samwich-bambuddy`), t4g.small, Ubuntu Server 26.04 LTS
     arm64 (ami-0fbc1db1a5dcfb112), 20 GiB gp3 encrypted (aws/ebs), default VPC + public IPv4 (outbound only),
     SG `samwich-bambuddy-sg` with NO inbound rules, no key pair, IMDSv2 required (hop limit 2),
     credits Standard, termination protection on, role `samwich-bambuddy-ec2`. S3 Files: none (stage 4 uploads
     instead; a mount would break the put-only design). ~$17.50/mo on-demand
   - [x] 2.3b Dec 13 2026 leftover audit (us-east-1 + us-east-2). No other instances/volumes/EIPs/snapshots/AMIs/
     NAT/ELB/Beanstalk/RDS. Created budget `samwich-monthly` $25 (emails at 85% + 100% actual, 100% forecast);
     deleted legacy $10 + $1 (zero-spend) budgets, kept `Big Monthly Budget` $50 as backstop. Deleted unused SGs
     launch-wizard-1/2 (use1), launch-wizard-1 (use2), demo-sg-load-balancer, demo-database-rds, rds-postgresql,
     app-dev-server; instance profiles + roles aws-elasticbeakstalk-ec2-role (sic) and DemoRoleForEC2; key pairs
     dev-app-server, EC2 Tutorial. Left alone (other projects): Amplify/CDK/Lambda/StepFunctions/TickTick roles,
     secret TickTickToken (in use). Open: active long-lived access keys on IAM users `amplify-dev`, `heyhey-admin`
     (and `samuel`, = 1.2b); ~$0.34/mo RDS ChargedBackupUsage with no snapshots in use1/use2 (another region?).
     The laptop (SAMTOP) now also has AWS CLI v2 + profile `samwich`.
   - [x] 2.4 Dec 13 2026: Session Manager works from the console and the CLI
     (`aws ssm start-session --target i-07577598f5d257a36 --profile samwich`); SSM agent 3.3.4793.0 Online, no
     inbound ports. CLI needs the Session Manager plugin (`winget install Amazon.SessionManagerPlugin`, admin);
     open a new terminal afterwards (VS Code terminals keep the old PATH until VS Code restarts).
   - [x] 2.5 Dec 13 2026 (via SSM send-command): OS already current (0 upgradable, no reboot needed, kernel
     7.0.0-1021-aws); unattended-upgrades installed, `20auto-upgrades` = daily lists + daily unattended upgrade,
     apt-daily timers enabled. Tailscale moved to 3.0 (nothing uses it until Bambuddy runs).
3. Bambuddy on EC2
   - [ ] 3.0 Tailscale first: join the instance via `tailscale up` login link (no auth key in SSM history), tag
     `tag:samwich` (add to tagOwners), Tailscale SSH off, key expiry n/a for tagged node; install Tailscale on each
     slicing PC. Why: slicers reach the virtual printers at the 100.x address from anywhere, SG keeps 0 inbound rules.
   - Then: Bambuddy (Docker, host networking); virtual P1S bound to the Tailscale IP;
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

## What runs where (end state)
| Piece | Where | Why |
|---|---|---|
| Bambuddy virtual printers (intake) | EC2 | Always on; keeps the exposed service off the home network |
| Processor (validate + Notion row) | Lambda (stage 4) | Replaces the samdesk watcher; no server to keep on |
| Opener (`localhost:8765`) | Each PC Samuel slices on | Launches the local slicer; only needed while that PC is in use (stage 5: pulls from S3) |
| Printer status monitor | Always-on home device | Needs the printers' LAN MQTT. Only piece that needs a home server (open: check whether Bambu cloud status could replace it) |
| Claude Code Remote Control | samdesk for now | Convenience; moves to the home device if one is bought |

Open: if Google Drive exports (`PrintBox` folder) stay as a second intake path, something must still watch Drive (keep the
samdesk watcher, or rclone/Drive -> S3 on EC2). Decide before retiring samdesk (stage 7).

Not moving: printer status monitor (needs the home LAN) - stays at home until an
always-on home device exists.
