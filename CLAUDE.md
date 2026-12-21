# CLAUDE.md - samwich-printbox

Print-job inbox for The Samwich Shop (Samuel's maker operation). Read `docs/PLAN.md` for
the full decision log and phase checklist before changing anything.

## What it does
Slice in Bambu Studio / OrcaSlicer -> export plate sliced file (`.gcode.3mf`) into Google
Drive `My Drive\PrintBox` (Windows: `G:\My Drive\PrintBox`) -> `watcher/watcher.py`
parses it -> (Phase 2) creates a row in the Notion **Print Jobs** database -> an Open link
launches the right slicer locally, where Samuel confirms AMS mapping and prints.

## Hard constraints
- Printers stay in **cloud mode** (no LAN-only / Developer Mode) so Bambu Handy keeps
  working. Never automate print start; the human always hits Print in the slicer.
- **Only one machine runs the watcher** (the "processor"). Others just sync via Drive.
- H3C ("Mordecai") isn't supported in OrcaSlicer -> H3C jobs open in Bambu Studio.
- Bambu Studio's `bambustudio://open?file=` only accepts makerworld.com URLs.
- `watcher.py` is standard-library only and must run unchanged on Windows and Linux/Pi.
- Secrets (Notion token) live in `.env`, never committed. See `.env.example`.
- Keep the repo outside OneDrive/Google Drive folders (Windows: `$HOME\repos`).

## AWS (cloud move in progress)
Before ANY AWS command, read `docs/CLOUD.md` and follow its guardrails: always
`--profile samwich`, never the default profile (may be Higher Logic work creds), and
`aws sts get-caller-identity --profile samwich` must show account `084828595191`
(us-east-1) before anything that creates/changes/deletes.
**For every cloud step, first ask Samuel: "do it yourself (I'll guide) or have me do it?"**
Either way, explain what the step does and why; get a yes before creating, changing or
deleting resources. How Claude acts on AWS: Claude Code with the `samwich` CLI profile
(preferred), or the AWS console in Samuel's Chrome via Claude in Chrome.

## Machines
- samdesk (Windows 11) and Samuel's laptop (Windows): Python 3.10+ via `py`, Git for Windows.
- Future: Raspberry Pi as processor (rclone-synced Drive folder, `docker/`).

## Working style (Samuel's preferences)
- Step-by-step, with an explicit checkpoint after each step; build incrementally from a
  working baseline.
- Check official docs (Bambu wiki, Notion API, Google Drive help) rather than guessing.
- Commit in small, descriptive commits; push to `origin main`.

## Status
- Phase 1 (parse) done; Checkpoint 3 passed (all four real exports + unsliced -> failed/).
  `printer_model`: `Bambu Lab P1S`, `Bambu Lab H3C`. Slicer strings:
  `BambuStudio-02.09.01.70`, `OrcaSlicer-2.5.1` (see PLAN.md for Orca detection quirk).
- Phase 2 in progress: Notion rows (incl. Filaments/Colors) and plate previews working.
  Opener (`watcher/opener.py`, `localhost:8765`) works with Bambu Studio and OrcaSlicer.
  Phase 3 in progress: `windows\install.bat -Watcher` installed on samdesk (both tasks
  running hidden). Next: finish Phase 3 checkpoints A/B (see PLAN.md), then retry
  unsynced jobs (Phase 2 Step 4).
- Printer monitor (`watcher/printers.py`) sets Printing/Done/Failed from the printers'
  local MQTT status (read-only + one `pushall` per connection; never send print commands).
  Access codes are in `.env` as `BAMBU_ACCESS_<serial>`.
- Code changes take effect when the tasks restart: re-run the installer (or sign out/in).
  Other PCs need `git pull` + re-run `windows\install.bat`.
- **Direction change (Dec 15 2026):** the Notion queue is being replaced by an admin-only queue on
  **samwichshop.com** (AWS: CDK, S3/CloudFront, Cognito, API Gateway/Lambda, DynamoDB). See docs/CLOUD.md
  "Plan change". Don't build new Notion features; the samdesk Notion pipeline keeps running until stage 12.
- **Where we left off (Dec 21 2026, Samuel travelling and working from the laptop SAMTOP for a week):**
  - Site: account page rebuilt (profile, access, orders, security); deploy the site if it isn't live yet.
  - 9.2e friend test (sender on another network) still open: see docs/CLOUD.md 9.2.
  - Laptop setup in progress: step 1 Tailscale (install, sign in with the same account,
    `tailscale status`, `Test-NetConnection 172.31.8.238 -Port 8000` and `172.31.9.132 -Port 8883`,
    open http://172.31.8.238:8000); step 2 slicer cert + the 3 VPs. Then optional exit node for
    hotel Wi-Fi: samdesk-1 as exit node (needs a `autogroup:internet` grant in
    cloud/tailscale/policy.hujson, Samuel pastes it) or Tailscale's Mullvad add-on.
  - samdesk stays at home running the watcher; the laptop doesn't run it.
- Notion Print Jobs DB: https://app.notion.com/p/41eda0e940bf81bc85ebcff87fda6ecf
  (needs internal integration "PrintBox" connected; token goes in `.env`).
