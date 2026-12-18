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
- **Public inbound = virtual-printer ports only** (decided Dec 13 2026: people send jobs without installing
  Tailscale; EC2 is what isolates them from the home network). Allowed: TCP 3000, 3002 (bind), 8883 (MQTT),
  990 (FTPS), the VP's FTP passive range (50000-50009). Opened to 0.0.0.0/0 only at stage 9 (go public), with Samuel's yes;
  before that, only Samuel's home IP /32 for testing. **Never public:** Bambuddy web UI, SSH, anything else.
  Admin via SSM Session Manager (web UI via SSM port forwarding). Tailscale is optional, Samuel only.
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
   - [x] 2.3c Dec 15 2026 hey-hey / TickTick cleanup (Samuel's yes; hey-hey project dropped). Deleted: buckets
     `heyhey-public`, `elasticbeanstalk-us-east-1-...` (had a Deny-DeleteBucket policy), SAM bucket; stacks
     `amplify-heyhey-sjnse-sandbox-c2f71bdd3f` (AppSync, Cognito, Todo table, 2 buckets), `second-stack`,
     `aws-sam-cli-managed-default`; Lambdas HeyHeyAPI-* (3), Callback, TickTick-* (3), SendTickTickContact;
     schedule `TickTick-DailySend` (was still running daily), state machine `HeyHey-TickTick`; secret
     `TickTickToken` (7-day recovery window, gone Dec 22); TickTick IAM roles (5) + their 5 auto-created policies;
     IAM user `heyhey-admin` (access key, group membership). Round 2 (same day): DynamoDB `Contact`,
     `HeyHeyContacts`, `HeyHeyUserData`, `Workouts`; REST API `HeyHeyAPI`; hey-hey/TickTick log groups; roles
     HeyHeyLambda, Callback-role, HeyHeySecretManager + old tutorial roles (Chat-Lambda-Data, demo-lambda,
     HelloWorld, StepFunctions-HelloWorld, EventBridge-Scheduler-LAMBDA, aws-elasticbeanstalk-service-role,
     rds-monitoring-role, s3crr_role_for_s3-segrave-bucket-origin) + 8 orphaned policies. Remaining roles: CDK
     bootstrap (5) + `samwich-bambuddy-ec2`. Round 3: all remaining log groups (old tutorials) and IAM user
     `amplify-dev` (access key + AdministratorAccess-Amplify). Remaining IAM users: `samuel` (1.2b) and `daniel`
     (not reviewed yet). Kept: `heyhey.me` domain, CDK bootstrap
     (`CDKToolkit` + `cdk-hnb659fds-assets-...` bucket, needed for later CDK stacks).
   - [x] 2.4 Dec 13 2026: Session Manager works from the console and the CLI
     (`aws ssm start-session --target i-07577598f5d257a36 --profile samwich`); SSM agent 3.3.4793.0 Online, no
     inbound ports. CLI needs the Session Manager plugin (`winget install Amazon.SessionManagerPlugin`, admin);
     open a new terminal afterwards (VS Code terminals keep the old PATH until VS Code restarts).
   - [x] 2.5 Dec 13 2026 (via SSM send-command): OS already current (0 upgradable, no reboot needed, kernel
     7.0.0-1021-aws); unattended-upgrades installed, `20auto-upgrades` = daily lists + daily unattended upgrade,
     apt-daily timers enabled. (Tailscale dropped Dec 13: public virtual printer instead, see guardrails.)

Design (Dec 13 2026, from the Bambuddy wiki `wiki.bambuddy.cool/features/virtual-printer`): one public virtual
printer with Bambuddy user authentication on (each person gets a personal 8-digit slicer code, revocable),
**File Manager mode** (uploads saved to the VP folder for the stage 4 bridge; never forwarded to a printer; review = Lambda + Samuel in the slicer, not a Bambuddy click; changed from Review Dec 14), no real printers in Bambuddy. Each VP
needs its own IP, so one shared VP keeps it to one public IP. Senders must still add Bambuddy's CA cert to their
slicer's `printer.cer` (again after slicer updates) and add the printer by IP + code (no discovery over the
internet). FTP data is unencrypted on the slicer side (acceptable for print files). Access-code lockout: 5 wrong
codes/min per address. Web upload form (INTAKE_SPEC Phase 5) later for people who don't want the cert step.

3. Bambuddy on EC2, not public yet
   - [x] 3.1 Dec 14 2026: Elastic IP `3.230.59.163` (`eipalloc-0a4f09e20d8e427bc`, tag Name=samwich-bambuddy)
     -> i-07577598f5d257a36, private IP 172.31.8.238; reassociation not allowed. Same ~$3.65/mo as the auto IP it
     replaced (all public IPv4 is billed). **If the instance is ever deleted, release the EIP** (unattached = still billed).
   - Domain: DECIDED Dec 15 - bought `samwichshop.com` (see Plan change). Earlier notes: account already has `ssegrave.com` + `heyhey.me` in Route 53 (auto-renew). Options:
     buy a Samwich Shop domain in Route 53, or use e.g. `print.ssegrave.com` for now. A record -> the EIP; slicers'
     Add Printer takes an IP only, so the name is for people/instructions. Website + web upload form use it later.
   - [x] 3.2 Dec 14 2026 (via SSM send-command): Docker 29.10.2 + Compose v5.8.1 from Docker's apt repo
     (Ubuntu `resolute`); Bambuddy `ghcr.io/maziggy/bambuddy:1.4.0` (arm64) from `/opt/bambuddy/docker-compose.yml`
     (copy in `cloud/bambuddy/`), host networking, NET_BIND_SERVICE, volumes bambuddy_data/_logs, TZ America/New_York.
     Web UI (:8000, all interfaces; SG blocks it): **since Dec 18 http://172.31.8.238:8000 over Tailscale**
     (policy grant for Samuel's devices, tcp:8000 on that address only; checked: Tailscale yes, public no).
     Fallback if Tailscale is down, the SSM tunnel:
     `aws ssm start-session --target i-07577598f5d257a36 --document-name AWS-StartPortForwardingSession --parameters "portNumber=8000,localPortNumber=18000" --profile samwich`
     then http://localhost:18000. Update: bump tag, `docker compose pull && docker compose up -d` (no in-app updates in Docker).
   - [x] 3.3 Dec 14 2026: user auth on (admin user; personal slicer code under Settings -> Virtual Printer);
     CA `Virtual Printer CA 2EA32753` downloaded. VP `zz P1S Samwich Shop` (id 1, serial `01P00A391800001`,
     model C12 = P1S), File Manager mode, folder "Virtual Printer (shared)", target None, bind 172.31.8.238,
     Network Interface Override = default. Listens 3000/3002/8883/990 (+ SSDP 2021) on the private IP; passive
     range is set by VP id (id 1 = 50000-50009, id 2 = 50010-50019 ...). Advertise/PASV address are NOT UI
     fields: env vars `VIRTUAL_PRINTER_ADVERTISE_ADDRESS` / `VIRTUAL_PRINTER_PASV_ADDRESS` = 3.230.59.163 in the
     compose file (backup `docker-compose.yml.bak-20261214` on the instance). To check at 3.4: the VP's TLS cert
     names the private IP while slicers connect to the EIP (does the slicer care?).
   - [x] 3.4 Dec 14 2026: SG `sg-0e89fa853c085f934` inbound TCP 3000, 3002, 8883, 990, 50000-50009 from
     104.228.174.178/32 only (Samuel's home IP; rule descriptions say "stage 3.4 test"; update if the home IP
     changes). Checked from samdesk: 3000/3002/8883/990 open, 8000 closed.
     **Bambu Studio passed (Dec 14):** CA installed via the cert card's Windows script; printer added by IP
     3.230.59.163 + personal code; MQTT TLS auth OK (private-IP cert SAN not a problem); Send of
     `Cube02ProfileMini.gcode.3mf` OK over FTPS, EPSV data ports 50002/50009 (so PASV/advertise env works).
     Bambu Studio first uploads a 16-byte `verify_job` probe. On disk: lands in
     `/app/data/virtual_printer/uploads/1/<name>`, then moved to `/app/data/archive/library/files/<uuid>.3mf`
     (+ thumbnail in `archive/library/thumbnails/`); original name only in Bambuddy's DB -> stage 4 bridge
     should use Bambuddy's API (or its event), not a folder watch. File shows in the File Manager UI. OrcaSlicer connected (MQTT auth OK);
     its Send test skipped by Samuel (Dec 14; revisit if Orca users report problems). FTP listing: answered, see stage 4 research. Original plan for this step: Checkpoint: Samuel imports the CA cert, adds the
     printer by IP + personal code, sends a job from Bambu Studio and OrcaSlicer, it lands in the VP File Manager (note the on-disk path + whether FTP lists other files)
4. Bridge + validator: Bambuddy upload -> S3 -> Lambda -> job item (was: Notion row; changed Dec 15)
   - S3 bucket: prefixes `incoming/` -> `approved/` | `rejected/`; versioning on; public access blocked
   - EC2 instance role may only `s3:PutObject` to `incoming/` (no read/list/delete)
   - Lambda on `incoming/` uploads: validate (reuse `parse_3mf`; INTAKE_SPEC Phase 1 checks), move to
     approved/rejected, write the job (originally a Notion row; superseded by the Plan change below)
   - Move each upload out of the VP's FTP area right after handoff (other senders mustn't list it)
   - EC2 requires IMDSv2 (set at launch in stage 2)
   - **Research (Dec 14, from the Bambuddy 1.4.0 source in the running container):**
     - No outbound event for "VP file received": notifications cover print/AMS/queue/printer events only, and
       `/api/v1/webhook/*` is inbound (queue add, printer start/stop). The only push signal is an internal
       WebSocket `library_files_changed` broadcast (UI refresh, carries no file details).
     - File Manager REST API (prefix `/api/v1/library`): `GET /files?folder_id=N` (id, filename, file_size,
       `created_by_username`, created_at, print_name, sliced_for_model...), `GET /files/{id}/download`,
       `DELETE /files/{id}`, `POST /files/move`. API keys: header `X-API-Key` (or `Bearer bb_...`); reading needs
       `can_read_status`, delete/move needs `can_manage_library`.
     - VP uploads are de-duplicated by file hash: re-sending an identical file while it is still in the File
       Manager creates no new entry ("Same file as ..." in the log).
     - FTP (answers the 9.1 / INTAKE_SPEC question): the VP's FTP server has no RETR, LIST always returns empty,
       SIZE always 550, and the upload temp file is deleted once stored. Senders cannot list or download
       anyone's files over FTP.
   - **Proposed design:** a small bridge on the EC2 instance (second container in the compose file, Python +
     boto3) polls `GET /library/files?folder_id=<VP folder>` on localhost every ~30 s with a Bambuddy API key ->
     for each file: download -> `s3:PutObject incoming/<bambuddy id>-<filename>` with metadata (original name,
     uploader username, created_at) -> then delete it from Bambuddy (decided Dec 15: delete; S3 keeps the copies). Put-only
     role means it can't check S3, so the Lambda must be idempotent (same key re-sent if a delete fails). Rejected:
     reading Bambuddy's DB/files directly (breaks on upgrades); the WebSocket (no file details, more moving parts).
   - [x] 4.1 Dec 15 2026 (Samuel, console): bucket `samwich-printbox-jobs-084828595191` (us-east-1, general
     purpose, ACLs disabled, Block all public access, versioning on, SSE-S3 + Bucket Key, tag
     Project=samwich-printbox, no Object Lock). Inline policy `samwich-bambuddy-s3-put-incoming` on role
     `samwich-bambuddy-ec2`: `s3:PutObject` on `.../incoming/*` only. Tested from the instance (one-off
     `amazon/aws-cli` container, instance role): put incoming/ OK (SSE AES256 applied); put approved/, list,
     get, delete all AccessDenied. Test file deleted with the samwich profile. TODO later: lifecycle rule to
     expire noncurrent versions (~90 days).
   - [x] 4.2 Dec 15 2026: Bambuddy API key `printbox-bridge` (Read status + Manage library), stored on the
     instance at `/opt/bambuddy/bambuddy_api_key` (owner 10001, mode 400; Samuel pasted it via SSM, never in git).
   - [x] 4.3 Dec 15 2026: bridge container `printbox-bridge` (`cloud/bambuddy/bridge/`, built on the instance;
     compose backup `docker-compose.yml.bak-20261215`). First run handed off the Cube test file:
     `incoming/20261214214800-bb1-Cube02ProfileMini.gcode.3mf` (99550 bytes, metadata OK) and trashed it in
     Bambuddy. **No sender recorded**: Samuel's Bambu Studio signed in with the VP card's own access code, which
     is anonymous (only personal codes set the uploader). Checkpoint passed 09:59: printer re-added with the
     personal code -> FTP "as user 1" -> `incoming/20261215145836-bb2-...` with `uploaded-by: admin`, trashed in Bambuddy within 30 s.
     Logs: `docker logs -f printbox-bridge` (via SSM shell).
   - [x] 4.4 Dec 15 2026 (Samuel ran cdk diff/deploy; Node 26 + CDK CLI 2.1150, aws-cdk-lib 2.279, PowerShell
     ExecutionPolicy CurrentUser=RemoteSigned for npm/cdk). Stack `SamwichJobs` (infra/, termination protection):
     table `samwich-jobs` (on-demand, PITR, deletion protection, RETAIN, GSI `byStatus` status+createdAt), Lambda
     `samwich-validator` (py3.13 arm64 1 GB 2 min, services/validator + watcher/parse3mf.py), 30-day logs, S3
     notification incoming/ (via CDK BucketNotificationsHandler). Item status `new` (checks passed) or `invalid`.
     Was: CDK app + DynamoDB `jobs` table + validator Lambda on
     `incoming/` (reuse `parse_3mf`; INTAKE_SPEC checks; plate thumbnail to `thumbnails/`; move to
     approved/rejected; write the job item; idempotent per source file). No Notion, no Secrets Manager.
   - [x] 4.5 Dec 15 2026 checkpoint passed: Bambu Studio send 17:49:32Z -> bridge -> validator (0.3 s, 99 MB)
     -> `approved/20261215174932-bb3-Cube02ProfileMini.gcode.3mf`, `thumbnails/ba34c5eab6abf087e506/plate1.png`,
     job `ba34c5eab6abf087e506` status new, sender admin, P1S 21m 3.92 g. ~15 s from Send to job item.

## Plan change (Dec 15 2026): samwichshop.com replaces the Notion queue
Samuel bought **samwichshop.com** in Route 53 (Dec 15; hosted zone created with it). Notion is limiting, so the
queue moves into the business website. Decisions:
- Public site = info + portfolio "storefront" for the business (no product sales).
- Accounts are created by Samuel only (no public sign-up). Groups: **admins** (Samuel now, more later; MFA
  required) and **uploaders** (people allowed to upload files on the site). A smaller set also gets a Bambuddy
  personal code to send straight from their slicer (the VP).
- Admin-only queue page: thumbnail, sender, file, model, filaments/colors, time, validation result; statuses
  New -> Approved/Rejected -> Printing -> Done/Failed; buttons Approve, Reject, **Open in slicer** (option A:
  short-lived S3 download link -> local opener `localhost:8765` -> slicer; Samuel still presses Print there.
  The "never automate print start" rule stands).
- Stack (option 1, chosen to learn + control): all AWS, defined in **CDK** (in this repo). Static site on
  S3 + CloudFront (+ ACM cert, Route 53 records); **Cognito** user pool (admin-created users, groups);
  **API Gateway (HTTP API) + Lambda** (Python, reuses `parse_3mf`) with a Cognito JWT authorizer;
  **DynamoDB** jobs table. Web uploads = presigned S3 POST into `incoming/` (size + type limited), same
  validator as VP sends. Expected cost ~$1-3/mo on top of EC2.
- Decided: front end = **Astro** (in `site/`, same repo) for the content pages + small interactive pieces
  for admin/upload; CDK language = **Python** (in `infra/`), matching the rest of the repo.

Stages from here (replace the old 5-8):
5. Website foundation (site/ = Astro 7; NOTE: `site/package.json` pins Vite to 8.4.3 via `overrides`
   because Windows Smart App Control blocked the brand-new rolldown 1.5.0 binary that Vite 8.4.4 pulls in.
   TODO: remove the override after a week or two, reinstall, and check that `npm run dev` still works;
   also remove it before updating Astro if a new Astro needs a newer Vite). CDK stack for S3 + CloudFront + ACM cert + `samwichshop.com` / `www` records;
   placeholder page live. `print.samwichshop.com` A record -> EIP 3.230.59.163 (for sender instructions)
   **DONE Dec 15 2026.** 5.1 Astro coming-soon page in the Deli counter look (design-system artifact
   "The Samwich Shop": tokens in `site/src/layouts/BaseLayout.astro`, ink logo in `site/public/`) + 404 page.
   5.2 stack **SamwichSite** (`infra/stacks/site_stack.py`, termination protection): ACM cert (apex + www,
   DNS-validated, auto-renew), private S3 bucket `samwichsite-sitebucket397a1860-mjcq7nmc85ip` (RETAIN,
   SSL-only, read only by CloudFront via OAC), CloudFront `d16pu7dcb0iirr.cloudfront.net` (PriceClass 100,
   HTTP/2+3, TLS 1.2+, managed security headers, 403 -> /404.html), CloudFront Function `samwich-site-edge`
   (www -> apex 301; folder URLs -> index.html), Route 53 A/AAAA apex + www (alias) and A `print` -> EIP,
   BucketDeployment of `site/dist` with cache invalidation. Deploy took ~9 min.
   5.3 checkpoint passed: https 200 with valid Amazon cert (SANs apex + www), www and http -> 301 to
   https apex, unknown path -> 404 page, HSTS/nosniff/SAMEORIGIN headers, print.samwichshop.com ->
   3.230.59.163.
   **To update the site:** `cd site; npm run build`, then `cd ..\infra; cdk deploy SamwichSite --profile samwich`.
6. Sign-in: Cognito user pool, groups admins/uploaders, Samuel's admin account with MFA; `/admin` gated
   Decisions (Dec 15): mode "Samuel runs it, Claude writes code + guides"; managed login at
   **auth.samwichshop.com**; MFA **optional** pool-wide (Cognito can't require it per group), authenticator
   app only; Samuel turns it on for his admin account via a "Set up authenticator" page on the site (6.3,
   uses the COGNITO_ADMIN scope); stage 7 API refuses admin actions from admins without MFA. Email-code MFA
   later, once SES is set up for site emails (needs domain verification + sandbox exit).
   Steps: 6.1 stack **SamwichAuth** (`infra/stacks/auth_stack.py`): pool `samwich-users` (Essentials, no
   self sign-up, email sign-in, deletion protection, RETAIN), groups admins/uploaders, public client
   `samwich-site` (code + PKCE, callbacks samwichshop.com + localhost:4321 `/auth/callback/`), ACM cert +
   custom domain + A alias, default managed login branding. 6.2 Samuel creates his user in the console,
   adds to admins. 6.3 site: sign in/out, `/auth/callback/`, `/admin`, MFA setup page. 6.4 checkpoint.
   **6.1 DONE Dec 16** (deploy ~6 min): user pool **`us-east-1_DDFCXbIsA`** (samwich-users, ESSENTIALS,
   MFA OPTIONAL, admin-create-only, deletion protection ACTIVE), app client **`5dua9cdgqdasgr7gdpkm65u1ae`**
   (samwich-site), groups admins (0) / uploaders (10), https://auth.samwichshop.com resolves to Cognito's
   CloudFront and /oauth2/authorize redirects to /login. (Client id + pool id are public values: they go
   in the site's JS.)
   **6.2 DONE Dec 16:** Samuel created his user in the console (invite email, email marked verified),
   added to admins, set his password via managed login. **6.3 DONE:** `site/src/lib/auth.ts` (hand-written
   code + PKCE flow, tokens in localStorage, refresh 7 days, sign-out revokes the refresh token + Cognito
   /logout), pages `/auth/callback/`, `/admin/` (shows user/group, warns admins without MFA), `/account/`
   (authenticator setup: AssociateSoftwareToken -> QR via `qrcode` 1.5.4 -> VerifySoftwareToken ->
   SetUserMFAPreference). Sign-in pages are noindex. **6.4 checkpoint passed:** tested on localhost then
   live; Samuel's account has SOFTWARE_TOKEN_MFA (preferred); sign-in asks for password + code.
   To add someone later: console -> samwich-users -> Create user (email invite) -> add to `uploaders`
   (or `admins`; admins should set up the authenticator at /account/ on first sign-in).
   Note: `npm audit` reports moderate issues in Astro's build-time svgo (css-what); not shipped to the site,
   fix needs a newer Astro - recheck when updating Astro.
7. Admin queue: jobs API + queue page; Open in slicer (opener accepts a presigned URL, only from our bucket);
   printer monitor (`printers.py`, home) reports Printing/Done/Failed to the API
   **7.1 DONE Dec 16:** stack **SamwichApi** (`infra/stacks/api_stack.py`, code `services/api/app.py`, 15
   tests): HTTP API at https://api.samwichshop.com (execute-api endpoint disabled, CORS samwichshop.com +
   localhost:4321, throttle 20 rps / burst 40), Cognito JWT authorizer (pool + site client), Lambda
   `samwich-api` (admins group + MFA via AdminGetUser, cached 5 min). Routes GET /me, GET /jobs?status=,
   GET /jobs/{id}, POST /jobs/{id}/status (MOVES table, conditional update, statusHistory with who/when),
   POST /jobs/{id}/download (5-min presigned GET, approved/ only). Role: Get/UpdateItem, Query byStatus,
   GetObject approved/* + thumbnails/*, AdminGetUser. Checked: no/fake token 401; CORS only for our origins.
   **7.2 DONE:** `/admin/` queue (`site/src/lib/api.ts`): tabs per status, job cards (thumbnail, printer,
   time/weight, sender, filament swatches, invalid reasons), move buttons, Download. Tested live:
   approve -> back to new -> approve recorded in statusHistory.
   **7.3 DONE Dec 16 (checkpoint passed: live queue -> Open in slicer -> Bambu Studio opened the cube on
   samdesk after `windows\install.bat -Watcher`; laptop still needs `git pull` + `windows\install.bat`):**
   "Open in slicer" button -> API download link -> new tab
   `http://localhost:8765/web-open?url=...` -> `watcher/opener.py` downloads (only https, jobs bucket,
   `approved/`, <=200 MB) to `%LOCALAPPDATA%\PrintBox\web-jobs\` and launches the slicer (H3C -> Bambu Studio).
   Needs the opener restarted on each PC (`git pull` + `windows\install.bat`).
   **7.4 (later):** printer monitor -> API needs a machine identity without long-lived keys (decide).
   Until then use the Mark printing / Done / Failed buttons.
8. Web upload for uploaders (presigned POST -> `incoming/` -> validator)
   **DONE Dec 16 (checkpoint passed: Samuel uploaded a sliced P1S cube at /upload/; validator approved it,
   job shows source `web`, sender = his email, and appears under "Your uploads").**
   - 8.1 Jobs bucket CORS (set by Claude with the CLI; the bucket is hand-made, NOT in CDK, so this lives
     only in S3): AllowedOrigins https://samwichshop.com + http://localhost:4321, methods POST, headers *,
     max age 3000. Bucket stays private; uploads still need the API's signed form.
   - 8.2 API `POST /uploads` (admins + uploaders; `.3mf`, 1 B-200 MB) returns a 15-min presigned POST for
     `incoming/web/<time>-<random>-<name>` with signed metadata (source=web, uploaded-by, uploader-id,
     original-filename) so senders can't fake them; `GET /uploads` lists the caller's own jobs via new GSI
     **byUploader** (uploaderId + createdAt). Validator stores `uploaderId`. Lambda role: PutObject
     `incoming/web/*` only, Query byStatus + byUploader. Site: `/upload/` page (drag and drop, progress,
     "Your uploads" with status chips); Upload link on `/admin/`; non-admins are pointed to `/upload/`.
   - Later: per-user upload limits if needed.
9. Go public with the VP (Samuel's yes required)
   - [x] 9.1 (done Dec 17, see 9.1a-d) Hardening first: VP card access code = long random value never shared (it's an anonymous master
     code; senders get personal codes only), Bambuddy trash retention short, Bambuddy pinned + update routine, disk-usage alarm, EC2 role still put-only,
     ~~answer INTAKE_SPEC open question "does the VP expose FTP listing/download?"~~ (no: see stage 4 research)
   - [x] 9.1a Dec 17 (Samuel, Bambuddy UI): card access codes of all three VPs (P1S, H3C Mordecai, A1 Remy)
     set to random 8-digit values, not recorded anywhere. Everyone sends with personal codes only (Connect
     slicer page). Test send after the change skipped (Samuel).
   - [x] 9.1b Dec 17 (Samuel): Bambuddy File Manager trash retention = 1 day (bridge trashes each file after
     handing it to S3; S3 keeps the copy).
   - [x] 9.1c Dec 17: update routine written - see "Update routine" below.
   - [x] 9.1d Dec 17 (Claude, Samuel's yes): disk + health alarms, ~$0.50/mo.
     - Role `samwich-bambuddy-ec2` + AWS managed `CloudWatchAgentServerPolicy` (metrics/logs write only).
     - CloudWatch agent 1.300075.0 (arm64 .deb from `amazoncloudwatch-agent.s3.amazonaws.com/ubuntu/arm64/latest/`,
       not in apt -> part of the update routine), enabled at boot. Config in git:
       `cloud/cloudwatch/amazon-cloudwatch-agent.json` (on the server under
       `/opt/aws/amazon-cloudwatch-agent/etc/`): `CWAgent/disk_used_percent` for `/` every 60 s, dims
       path=/, InstanceId, fstype=ext4. Reload after editing: `amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s -c file:<json>`.
     - SNS topic `samwich-alerts` -> email (Samuel's Gmail; confirmed Dec 17).
     - Alarms (alarm + OK actions -> samwich-alerts): `samwich-bambuddy-disk-80` (max > 80% for 2 x 5 min,
       missing = missing) and `samwich-bambuddy-status-check` (StatusCheckFailed >= 1 for 5 x 1 min, missing =
       breaching, so a stopped instance alarms too).
     - Undo: delete alarms + topic, `systemctl disable --now amazon-cloudwatch-agent` + `dpkg -r
       amazon-cloudwatch-agent`, detach the policy.
   - **Decided Dec 17 (risk review): don't open the P1S to 0.0.0.0/0.** Risks of opening: pre-auth bugs in
     Bambuddy's FTPS/MQTT/bind code reachable by any scanner; code guessing from many IPs (8 digits, 5
     tries/min/IP); one Bambuddy serves all three VPs, so a crash takes Samuel's own printers down too.
     Without a code nobody can send, list or download, and the web UI/SSH stay closed, but the services
     themselves are reachable. **Tiers:** *uploaders* (Cognito group, web upload only, zero open ports) and
     a smaller, stricter *senders* tier (new Cognito group `senders` + Bambuddy user in an upload-only
     group + personal code) for direct slicer sends. Until 9.2 is built, everyone else uses /upload/.
     Also noted: senders' G-code runs on Samuel's printers (validator checks printer/nozzle, not G-code) -
     only accept files from trusted people; G-code checks = possible later validator work.
   - [x] 9.2 BUILT Dec 18 (Claude, Samuel's yes), see below; still open: Bambuddy sender users (9.2d) and the
     checkpoint with a second person on another network (9.2e).
     - 9.2a Code 6f6812a: Cognito group `senders` (SamwichAuth); prefix list **`samwich-sender-networks`
       = `pl-08cc15f7056b768dd`** (IPv4, max 10, SamwichApi output SenderNetworksPrefixList); API
       `GET/POST /network` (senders + admins; address from API Gateway sourceIp only, public IPv4 only; one
       entry per person, a new network replaces the old; description `u=<cognito username>;exp=<UTC>`;
       entries without that format are never touched); Lambda may only Get/Modify that list (+ Describe *);
       EventBridge rule `SenderNetworkCleanup` 09:00 UTC daily removes expired entries. Site: "Send from
       your slicer" panel on /upload/ (senders + admins). Deployed Dec 18 (SamwichAuth, SamwichApi, SamwichSite).
     - 9.2b Security group `sg-0e89fa853c085f934` inbound is now ONLY 5 rules from the prefix list: tcp 8883,
       990, 3000, 3002, 50000-50009 ("Senders - ... (CLOUD.md 9.2)"). The five stage 3.4 home-IP rules
       were removed Dec 18. Samuel reaches the P1S via the list (allowed his home network from the site,
       expires Jan 17 2027) or over Tailscale (172.31.8.238). Checked from samdesk: 8883/990/3000/3002 open.
       Undo: `aws ec2 revoke-security-group-ingress --group-id sg-0e89fa853c085f934 --security-group-rule-ids
       <the 5 sgr-...>` (closes the P1S to the internet entirely).
     - 9.2c To make someone a sender: add their Cognito user to `uploaders` + `senders`; create their
       Bambuddy user (9.2d); give them their personal code privately + the cert setup file (9.3).
     - [x] 9.2d Dec 18 (Samuel, Bambuddy UI): custom group **Senders** with only `library:upload` (enough for
       File Manager mode per the Bambuddy wiki "Connecting a slicer as a user"), no printer/filament access.
       Per sender: Settings -> Users -> Add User, group Senders only, random password; Samuel signs in as
       them in a private window to read their personal code (Connect slicer page; admins can't see other
       users' codes per the docs) and sends it privately. Revoke: New code, or disable the user.
     - [ ] 9.2e Checkpoint: a sender on another network allows it, sends from the slicer with their personal
       code -> job in /admin/ with their name; a network that isn't allowed can't connect.
   - Original 9.2 plan: "Allow my network" for the senders tier: signed-in `senders` click a button on the
     site -> API adds their current IPv4 /32 (from the request) to a managed prefix list with who/when ->
     the P1S SG rules allow only that prefix list (instead of 0.0.0.0/0) -> entries expire after ~30 days
     (scheduled cleanup), clicking again renews. Lambda may modify only that prefix list. Limits: ~10
     networks at once (60 SG rules / 5 port rules; quota can be raised); shared CGNAT IPs (5G home,
     Starlink, phones) let others behind that IP reach the ports (still need a code). Checkpoint: a sender
     on another network allows it, sends from the slicer with their personal code -> job in /admin/ with
     their name; a non-allowed network can't connect.
   - [ ] ~~9.2 SG: VP ports (3000, 3002, 8883, 990, 50000-50009) from 0.0.0.0/0. Checkpoint: from a phone
     hotspot, a second person's slicer sends a job that shows up in the admin queue~~ (replaced above)
   - [x] 9.3 Dec 18: sender how-to in the "Send from your slicer" panel on /upload/ (allow network, cert,
     add by IP 3.230.59.163 as P1S + personal code, Send). Cert files served from the site:
     `/senders/bambuddy-slicer-cert.cmd` + `/senders/bambuddy-virtual-printer-ca.crt` (in git under
     `site/public/senders/`, `-text` so they stay byte-identical). Downloaded by Samuel from Bambuddy
     Settings -> Virtual Printer; reviewed by Claude (no network access; backs up + appends to the slicers'
     printer.cer, skips links; SYSTEM scheduled task from Program Files re-adds after updates; `/uninstall`).
     CA `CN=Virtual Printer CA 2EA32753`, SHA-256 0A:EF:27:56:...:1C:0B, valid to 2046; verified it signs
     the cert the P1S VP presents on 8883. **If Bambuddy's CA ever changes (data volume lost/reinstalled),
     re-download both files and redeploy the site; every sender must rerun the setup.**
     Revoke a sender = New code / disable their Bambuddy user, remove them from `senders`; their network
     entry expires within 30 days (or delete it from the prefix list).
10. Virtual H3C + A1 - **changed Dec 16: private, over Tailscale ($0 extra)**. Samuel's use: H3C + A1 are his
   own printers (reached over Tailscale only); the P1S is shared (public EIP later for others, private address
   for Samuel). Each VP still needs its own IP (slicers use fixed ports 3000/3002/8883/990 by IP only), but the
   extra ones are free secondary private IPs, not Elastic IPs. The server keeps exactly one public IPv4 (the
   EIP) for outbound (Tailscale, S3, SSM, apt, ghcr.io - which has no IPv6).
   - [x] 10.2 Dec 16 (Claude, Samuel's yes): secondary private IPs on `eni-043a3e4f24deb3654`:
     **172.31.7.218 = H3C**, **172.31.9.132 = A1** (P1S stays 172.31.8.238, primary, has the EIP). Ubuntu:
     `/etc/netplan/60-printbox-vps.yaml` (static addresses on ens5; cloud-init file untouched). Outbound still
     leaves from 172.31.8.238 (default route src), public IP still 3.230.59.163. Undo: delete the file,
     `netplan apply`, `aws ec2 unassign-private-ip-addresses`.
   - [x] 10.3 Dec 16: Tailscale 1.106.6 on the server (official apt repo via tailscale.com/install.sh; NOT
     covered by unattended-upgrades -> part of the update routine), node `samwich-bambuddy` (100.77.18.69),
     subnet router for 172.31.8.238/32, 172.31.7.218/32, 172.31.9.132/32 only; routes approved and key
     expiry disabled in the Tailscale admin console. No inbound SG rules needed. samdesk joined (shows as
     `samdesk-1`; old offline `samdesk` entry to remove); Windows accepts the routes automatically.
     Laptop: install Tailscale + sign in.
   - [x] 10.4 Dec 16 (Samuel, Bambuddy UI): VPs `zz H3C Mordecai` (bind 172.31.7.218) and `zz A1 Remy`
     (bind 172.31.9.132), File Manager mode, same folder as the P1S (bridge watches "Virtual Printer"),
     target None, Bambuddy "Tailscale integration" OFF (it would use the node's single 100.x address).
   - 10.5 Not needed: `VIRTUAL_PRINTER_ADVERTISE_ADDRESS` only applies when a VP mirrors a target printer
     (MQTT bridge, net.info rewrite) - ours have none; `VIRTUAL_PRINTER_PASV_ADDRESS` is ignored by
     Bambu Studio (uses EPSV). Both stay set (keeps the public P1S path right for PASV clients).
   - [x] 10.6 Checkpoint passed Dec 17: from samdesk over Tailscale, Bambu Studio sent to `zz A1 Remy`
     (05:25Z) and `zz H3C Mordecai` (05:26Z) with Samuel's personal code ("FTP login ... as user 1") ->
     bridge -> validator -> jobs status new, sender admin, models A1 / H3C. (First sends at 04:44Z used the
     VP cards' own codes -> no sender; those two test jobs can be rejected.)
   - [x] H3C/A1 card access codes randomized Dec 17 (with 9.1a).
   - [x] 10.7 Dec 17 Tailscale lock-down (Samuel pasted the policy + converted the node; Claude checked).
     Policy in git: `cloud/tailscale/policy.hujson` (replaced the default allow-all). Server node converted
     to a tagged machine `tag:printbox` (no longer owned by Samuel, never expires). Rules: Samuel's devices
     <-> each other (autogroup:self, all ports); Samuel's devices -> the 3 VP addresses on tcp 3000, 3002,
     8883, 990, 50000-50099 only; nothing with tag:printbox as source (server can only answer). Routes
     auto-approved for tag:printbox. Policy test: tag:printbox denied samdesk 445/3389/22. Checked:
     samdesk reaches 8883/990 on all three VPs; Bambuddy UI (8000) not reachable over Tailscale (changed Dec 18: now allowed, see
     stage 3); server -> samdesk 445/3389/22 blocked; routes still primary. New devices of Samuel's
     (laptop) work without changes.
   - VPs are per printer **model**, not per physical printer (slicers only send to a matching model; Samuel picks
     the real printer at print time). Name them by model: `zz Samwich P1S`, `zz Samwich H3C`, `zz Samwich A1`.
   - Printers (Dec 14): Telemachus = P1S, Mordecai = H3C, Remy = A1 -> three models, three VPs.
11. Portfolio/info content for the public site
12. Retire samdesk Bambuddy + watcher + Notion Print Jobs (`notion.py`); update docs

Related: `docs/INTAKE_SPEC.md` (customer intake design from the Bambuddy vs SimplyPrint
chat; S3 incoming/approved/rejected + Lambda validator ideas for stage 4).

## Update routine (server `samwich-bambuddy`)
Once a month (and whenever a Bambuddy release fixes something you need). Shell on the server:
`aws ssm start-session --target i-07577598f5d257a36 --profile samwich`, then `sudo -i`.
Updating stops the virtual printers for about a minute: don't do it while someone is sending.

**What updates itself and what doesn't**

| Piece | Updates | How |
|---|---|---|
| Ubuntu packages | Automatically (security, daily) | unattended-upgrades; reboots are NOT automatic |
| Bambuddy | **Manual**, pinned tag | steps 2-3 below |
| printbox-bridge | **Manual** | step 4 |
| Tailscale | **Manual** (own apt repo, not covered by unattended-upgrades) | step 5 |
| CloudWatch agent | **Manual** (installed from a .deb) | step 6, every few months is fine |

**1. Check the server**
```bash
df -h /                                  # disk (alarm fires at 80%)
ls /var/run/reboot-required 2>/dev/null && cat /var/run/reboot-required.pkgs   # reboot pending?
docker ps --format '{{.Names}} {{.Status}}'
```
If a reboot is pending: `reboot` (back in ~1 min; Bambuddy, the bridge, Tailscale and the agent all start by
themselves). The status-check alarm will not fire for a short reboot.

**2. Bambuddy: decide**
Read the release notes at https://github.com/maziggy/bambuddy/releases since the pinned version
(`grep image: /opt/bambuddy/docker-compose.yml`). Look for: virtual printer / FTP / user auth changes,
database migrations, "breaking". Skip a release you don't need; don't jump many versions blind.

**3. Bambuddy: back up, update, check**
```bash
cd /opt/bambuddy
mkdir -p backups
cp docker-compose.yml docker-compose.yml.bak-$(date +%Y%m%d)
docker compose stop bambuddy
tar czf backups/bambuddy_data-$(date +%Y%m%d).tgz -C /var/lib/docker/volumes/bambuddy_bambuddy_data/_data .
sed -i 's#ghcr.io/maziggy/bambuddy:OLD#ghcr.io/maziggy/bambuddy:NEW#' docker-compose.yml   # e.g. 1.4.0 -> 1.5.0
docker compose pull bambuddy && docker compose up -d
docker image prune -f                    # old image is ~2 GB
ss -ltn | grep -E ':(8883|990) '         # 3 VPs x 2 lines: 172.31.8.238, .7.218, .9.132
docker logs --since 5m bambuddy 2>&1 | grep -i -E 'error|virtual printer' | tail
```
Then from Bambu Studio send a small job to one VP -> it appears in /admin/ within ~30 s with your sender.
Update the tag in `cloud/bambuddy/docker-compose.yml` in git too, and keep only the last 2-3 backups.
**Roll back:** put the old tag back, `docker compose stop bambuddy`, restore the volume from the tgz
(empty `_data`, `tar xzf ... -C .../_data`), `docker compose up -d`.

**4. Bridge** (only when `cloud/bambuddy/bridge/` changed in git, or every few months for Python/boto3
security fixes): copy the changed files to `/opt/bambuddy/bridge/`, then
`cd /opt/bambuddy && docker compose build --pull printbox-bridge && docker compose up -d printbox-bridge && docker image prune -f`;
check `docker logs --since 5m printbox-bridge`.

**5. Tailscale**
```bash
tailscale version
apt-get update && apt-get install --only-upgrade -y tailscale
tailscale status | head -3               # samwich-bambuddy online; routes unchanged
```

**6. CloudWatch agent** (every few months)
```bash
cd /tmp && curl -fsSLO https://amazoncloudwatch-agent.s3.amazonaws.com/ubuntu/arm64/latest/amazon-cloudwatch-agent.deb
dpkg -i -E ./amazon-cloudwatch-agent.deb && rm amazon-cloudwatch-agent.deb
/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a status    # running, configured
```

**Not on the server, but same monthly look:**
- **Laptop/samdesk slicers:** after a Bambu Studio / OrcaSlicer update, re-add Bambuddy's CA to `printer.cer` if
  sends start failing with a certificate error (stage 3.4).
- **Website/CDK:** `cd site; npm outdated; npm audit`; Vite pin (stage 5 TODO); `cd infra; pip list --outdated`
  (aws-cdk-lib). Deploy with the usual diff -> deploy.

## What runs where (end state)
| Piece | Where | Why |
|---|---|---|
| Bambuddy virtual printer (intake, public) | EC2 | Always on; anyone with a code can send; isolated from the home network |
| Processor (validate + job item) | Lambda (stage 4) | Replaces the samdesk watcher; no server to keep on |
| Website + admin queue + web upload | S3/CloudFront + Cognito + API Gateway/Lambda + DynamoDB | samwichshop.com; admin pages need sign-in |
| Opener (`localhost:8765`) | Each PC Samuel slices on | Launches the local slicer from the queue's Open in slicer (presigned S3 link) |
| Printer status monitor | Always-on home device | Needs the printers' LAN MQTT. Only piece that needs a home server (open: check whether Bambu cloud status could replace it) |
| Claude Code Remote Control | samdesk for now | Convenience; moves to the home device if one is bought |

Open: if Google Drive exports (`PrintBox` folder) stay as a second intake path, something must still watch Drive (keep the
samdesk watcher, or rclone/Drive -> S3 on EC2). Decide before retiring samdesk (stage 12).

Not moving: printer status monitor (needs the home LAN) - stays at home until an
always-on home device exists.
