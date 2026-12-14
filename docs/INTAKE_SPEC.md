# Customer print intake - build spec (from the "Bambuddy vs SimplyPrint" chat, Dec 8 2026)

Saved here as a reference. It was written in a separate claude.ai chat before the
`docs/CLOUD.md` plan existed, so **where the two disagree, CLOUD.md wins** until Samuel
decides otherwise. See "How this fits with CLOUD.md" at the bottom.

Background from that chat (short version):
- **SimplyPrint vs Bambuddy:** SimplyPrint can't start prints on Bambu printers without
  LAN-only + Developer Mode, and its Pro plan API is read-only (queue writes need Print
  Farm; an approval step needs Education/Enterprise). Bambuddy needs Developer Mode to
  *control* printers, but works fine as an **intake-only inbox** (virtual printers, no real
  printers added), so Handy keeps working.
- **Customers shouldn't slice in the browser**; no embeddable SimplyPrint slicer exists.
- **Ways for others to send jobs:** Bambuddy virtual printer over Tailscale (trusted
  friends), port-forwarding (not recommended: many ports, IP-only, access code is the only
  protection), OrcaSlicer + SimplyPrint org (Print Farm plan, Orca only, no approval),
  or a **website upload form** (works for anyone, nothing exposed).
- **Public EC2 risk:** worst case with a leaked IP + access code is nuisance (spam uploads,
  a bad-but-valid job caught at review, possibly listing other customers' files). Worst
  realistic case with a Bambuddy bug is losing the EC2 box (crypto mining, AWS bill), not
  the home network or printers, provided the design below is followed.
- **Notion vs a helper app:** Notion is a fine view but a weak source of truth once
  customers, orders and payments arrive; suggested Supabase + an admin page later.

---

## Goal
Let trusted customers send sliced print jobs to The Samwich Shop from Bambu Studio or
OrcaSlicer using the normal "Send/Print" button. Jobs land in a reviewed queue. They never
reach a real printer automatically, and they never touch the home network directly.

## Constraints (non-negotiable)
- **No Developer Mode on any printer.** Printers stay bound to Bambu Cloud so Bambu Handy keeps working.
- **Bambuddy is intake only.** No real printers are added to it.
- **The internet-facing box is untrusted.** All validation happens outside it.
- **Home pulls; nothing pushes into home.** No VPN or tunnel from EC2 to the home network.
- **A human is the final gate.** Every job is opened in Bambu Studio or OrcaSlicer (filament mapping confirmed) before printing.
- No long-lived AWS keys. GitHub Actions deploys through an OIDC role.
- Build incrementally. Each phase ends with a checkpoint that must pass before starting the next.

## Architecture
```
Customer slicer --(FTPS/MQTT, access code)--> EC2: Bambuddy virtual printer (Queue mode)
                                                  | webhook or folder watcher
                                                  v
                                   S3  incoming/   (EC2 role: PutObject on incoming/ ONLY)
                                                  | S3 event
                                                  v
                                   Lambda: validator
                                    |- pass -> S3 approved/  + job row (status=approved)
                                    '- fail -> S3 rejected/  + job row (status=rejected, reason)
                                                  v
                       Admin page (Samwich Shop site)
                        '- "Open in slicer" -> presigned S3 URL -> OrcaSlicer / Bambu Studio
```

## Phases and checkpoints

### Phase 0: Skeleton
- CDK app, GitHub Actions deploy through an OIDC role scoped to this project's stacks.
- AWS Budget alarm (email) set before any other resource exists.
- Checkpoint: an empty stack deploys from a push to main, and the budget alarm exists.

### Phase 1: Validator (no internet exposure yet)
- S3 bucket with `incoming/`, `approved/`, `rejected/`, versioning on, public access blocked.
- Lambda triggered on `incoming/`.
- Checks:
  1. **Container:** a real ZIP/3MF (magic bytes); size cap (e.g. 200 MB); total uncompressed size cap; entry count cap; reject entries containing `..` or absolute paths.
  2. **Structure:** has `Metadata/plate_N.gcode` and `Metadata/slice_info.config` (already confirmed by `watcher.py` on real Bambu Studio + OrcaSlicer exports).
  3. **Printer match:** printer model and nozzle in the slice metadata are on an allowlist (P1S, H3C, A1; allowed nozzle sizes).
  4. **Start/end G-code:** matches the Samwich Shop profile's machine start/end blocks (normalize whitespace, then compare hashes).
  5. **Whole-file scan:** every `M104/M109/M140/M190` (and the H3C multi-tool equivalents) stays within per-material limits; all moves stay inside the target printer's build volume; filament types are on the stocked list.
  6. **Report:** write a JSON validation report alongside the job.
- Unit tests with fixtures: real good files, plus crafted bad ones (zip bomb, path traversal, wrong printer, a mid-file `M104 S350`, out-of-bounds move, altered start G-code).
- Checkpoint: all fixtures classify correctly locally and in AWS (manual upload to `incoming/`).

### Phase 2: Jobs table
- `customers`: id, name, email, virtual_printer_id, active, created_at
- `jobs`: id, created_at, source (`bambuddy_vp` | `web_upload`), customer_id, original_filename, s3_key, status (`incoming` -> `approved` | `rejected` -> `queued` -> `printing` -> `done` | `cancelled`), rejection_reason, printer_model, nozzle_mm, filament_types, est_seconds, est_grams, validation_report (json), notes
- Lambda writes with a secret from Secrets Manager, never stored on EC2.
- Checkpoint: Phase 1 uploads create the correct rows.

### Phase 3: Intake box (EC2)
- Small instance; Elastic IP; **IMDSv2 required**; SSM access only (no SSH port).
- Security group: only the virtual-printer ports (MQTT 8883, FTPS 990, bind 3000/3002, FTP passive range per virtual printer, plus 6000/322 if needed). Confirm against the Bambuddy wiki.
- Bambuddy in Docker. **One virtual printer per customer**, each with its own access code, in Queue mode. No real printers.
- Handoff to S3: prefer Bambuddy's webhook if it fires on upload; otherwise a watcher. Move each file **out of** the virtual printer's FTP area right after upload so other customers can't list it.
- Small EBS volume; disk-usage alarm.
- **Verify early:** passive FTP must advertise the Elastic IP, not the private IP. If Bambuddy can't be configured to do that, stop and reassess.
- Checkpoint: from a phone hotspot, add the virtual printer by IP + access code in both slicers (after importing Bambuddy's CA cert), send a file, and see it arrive as an approved or rejected job.

### Phase 4: Admin page
- Protected admin route on the Samwich Shop site (Samuel only).
- Queue list; approve/reject/cancel; reorder; status updates.
- "Open in OrcaSlicer" / "Open in Bambu Studio" with a short-lived presigned URL. **Test both schemes first** (Bambu Studio's `bambustudio://open?file=` only accepts makerworld.com URLs; see CLAUDE.md). Fallback: the existing local opener.
- Checkpoint: a job flows from a customer's Send button to being opened in the slicer with no manual file handling.

### Phase 5 (later / optional)
- Web upload form (customers export the sliced plate file and upload it; no Tailscale or virtual printer needed).
- Quoting and payments.
- Notion as a read-only mirror of `jobs` (or retire the Notion queue).
- After a SimplyPrint Print Farm upgrade: push approved jobs into a SimplyPrint queue group via the API.

## Out of scope
- Any automatic start on a physical printer.
- Customer-facing slicing in the browser.
- Putting printers in LAN-only or Developer Mode.

## Open questions
- Whether the Bambuddy virtual printer exposes FTP listing/download to clients.
- Bambuddy webhook payload and whether it fires on virtual-printer uploads.
- H3C multi-tool temperature commands to include in the scan.
- Passive FTP advertising a public (Elastic) IP on EC2. (Bambuddy has `VIRTUAL_PRINTER_PASV_ADDRESS` /
  `VIRTUAL_PRINTER_ADVERTISE_ADDRESS`; verify they work with host networking at CLOUD.md 3.3.)

---

## How this fits with CLOUD.md (decided Dec 9 2026 unless noted)

| Topic | This spec said | Current plan |
|---|---|---|
| Repo | New repo `samwich-print-intake` | Cloud move stays in `samwich-printbox`; the Samwich Shop website gets its own repo later |
| Who sends jobs | Customers, over the public internet | **Customers over the public internet, no Tailscale** (changed Dec 13 2026; was "Samuel over Tailscale"). Public VP ports open only at CLOUD.md stage 5, after the validator (stage 4) |
| Virtual printers | One per customer, each with its own access code, Queue mode | **One shared VP with Bambuddy user auth** (personal 8-digit code per person, revocable), **File Manager mode** (was Review until Dec 14). Each VP needs its own IP, so per-customer VPs would mean one Elastic IP each (Dec 13 2026) |
| Deploys | GitHub Actions + OIDC from day one | Manual console + CLI with the `samwich` SSO profile while learning; OIDC deploys later |
| Queue source of truth | Supabase | Notion for now. **Open:** Supabase vs an AWS-native store (fits Amplify Gen 2) when the website starts |
| Validator language | TypeScript Lambda | **Open:** a Python Lambda could reuse `watcher.py`'s `parse_3mf` |

Ideas from this spec folded into CLOUD.md stage 4 (adopted Dec 9 2026):

- S3 prefixes `incoming/` -> `approved/` | `rejected/`, versioning on, public access blocked.
- EC2 instance role can only `PutObject` to `incoming/`; validation and the Notion write
  happen in a Lambda, so the Notion token never lives on the EC2 box.
- IMDSv2 required on the instance.
