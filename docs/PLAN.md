# Plan & decisions

## Decisions (Nov 2026)
- **Local-first:** run on samdesk (Windows 11) now; move the watcher to a Raspberry Pi later.
  The old Ubuntu server laptop was overheating and is out of the loop.
- **Storage:** Google Drive for desktop, folder `My Drive\PrintBox` (available offline).
  Code lives in GitHub, files live in Drive.
- **One processor:** only one machine runs the watcher (creates Notion rows, moves files).
  Every PC can run the opener.
- **Queue lives in Notion** (Print Jobs database under the 3D Printing page). No SimplyPrint
  automation, so no Print Farm plan needed.
- **No Developer Mode:** printers stay in cloud mode so Bambu Handy keeps working.
  Bambu's Authorization Control means third-party software can't start prints in cloud mode,
  so the final step is always human: open in slicer -> confirm AMS mapping -> Print.
- **H3C** isn't supported in OrcaSlicer yet -> H3C jobs open in Bambu Studio.
- Bambu Studio's `bambustudio://open?file=` links only accept makerworld.com; OrcaSlicer's
  accept self-hosted URLs. With the opener running locally, the slicer is launched directly.

## Phases
- [x] **Phase 1 - parse:** watch inbox, read `Metadata/slice_info.config` +
      `project_settings.config`, write `processed/<stamp>_<name>.json` + plate PNGs;
      unsliced/corrupt files -> `failed/` with `.error.txt`.
- [x] **Checkpoint 3:** real exports (Bambu Studio P1S, Bambu Studio H3C, OrcaSlicer P1S,
      multi-plate) parsed correctly; record exact `printer_model` strings.
      - `printer_model`: P1S = `Bambu Lab P1S` (model id `C12`), H3C = `Bambu Lab H3C` (`N10`).
      - OrcaSlicer (2.5.1) writes `Application=BambuStudio-<ver>`; it's identified by
        `<metadata name="OrcaSlicer">` in `3dmodel.model` / `OrcaSlicer-Version` header.
      - Unsliced Bambu project files *do* have slice_info plates, just no `plate_N.gcode`.
- [ ] **Phase 2 - Notion + opener:** create Print Jobs row per file (name, printer, time,
      grams, materials, plates, slicer, preview, Open link); local page at
      `http://localhost:8765/open/PRINT-N` launches the right slicer with the synced file.
      - [x] Step 1: integration connected, schema read (API `2025-09-03`, rows go under
            the database's data source).
      - [x] Step 2: `watcher/notion.py` creates the row after the file is filed, then sets
            Open from the Job ID. Adds **Filaments** (text, per slot: `1: PLA Orange
            (#F99963) 4.16 g`) and **Colors** (multi-select, nearest color name from the
            slicer hex) if missing. Notion failures never fail the job; the `.json` gets
            `notion.synced=false`. Checkpoint passed (PRINT-2).
      - [x] Step 3: every plate PNG -> Preview (File Upload API: create `file_uploads`,
            multipart `send` with field `file`, attach as `{"type":"file_upload"}` in the
            create-page call). Upload failures are logged and the row is created without
            them. Checkpoint passed (PRINT-3, 2-plate `hacha`).
      - [ ] Step 4: retry unsynced jobs.
      - [x] Step 5 (done before Step 4, basics first): `watcher/opener.py` serves
            `localhost:8765/open/PRINT-N` (127.0.0.1 only), finds the job's .json in
            processed/ by Job ID and launches the slicer with the file: H3C -> Bambu Studio,
            else the slicer that made it; `?slicer=bambu|orca` overrides. Exe paths default
            to Program Files, override with BAMBU_STUDIO_EXE / ORCASLICER_EXE.
            `windows/run-opener.bat` runs it on every PC. Checkpoint passed: PRINT-3 opened
            in Bambu Studio 02.09 (new window, straight to sliced preview).
            OrcaSlicer launch tested on samdesk: opened as expected.
- [ ] **Phase 3 - background + install:** run hidden at login (Task Scheduler), one-command
      installer for new PCs.
      - [x] `windows/install.bat` (-> `install.ps1`): tasks "PrintBox Opener" (every PC) and
            "PrintBox Watcher" (`-Watcher`, processor only) run `pythonw` at logon, no admin;
            `-Uninstall` removes them. Re-running replaces and restarts the tasks (waits for
            the old process to exit so the opener's port is free).
      - [x] Watcher: per-PC lock (localhost port 8764) so a second copy exits; waits for the
            Drive folder at login. Opener: log at `%LOCALAPPDATA%\PrintBox\opener.log`,
            exclusive port bind (Windows SO_REUSEADDR allowed a second opener).
      - [x] Checkpoint A (partly): installed on samdesk, both tasks running hidden,
            PRINT-7 created by the background watcher.
      - [ ] Checkpoint A: click PRINT-7's Print link with only the background opener running.
      - [ ] Checkpoint B: sign out/in (or reboot), both start on their own; export -> row ->
            Print link works.
      - Notion **Print** column: formula showing the Job ID as a bold green link to Open
        (Button properties can't open per-row URLs and can't be created via the API).
- [ ] **Printer status -> queue** (`watcher/printers.py`, started by the watcher):
      local MQTT per printer (8883, `bblp` + LAN access code from `.env`, found by SSDP on
      UDP 2021), one `pushall` per connection (P1 only sends deltas otherwise), then acts on
      `gcode_state` changes. `subtask_name` `<stamp>_<name>.gcode_plate_N` -> processed
      `<stamp>_<name>.json`: active -> Printing, FINISH -> Done + Printed date once every
      plate has finished, FAILED -> Failed. Last action per printer in `<INBOX>/printers.json`
      so restarts don't repeat. Notion **Queue** view hides the Complete group.
      - [x] Connected to Telemachus (P1S, ...0948) and Mordecai (H3C, ...0482); PRINT-9 and
            PRINT-10 went to Printing.
      - [ ] Checkpoint: a print finishing moves its row to Done and out of Queue.
- [ ] **Phase 4 - Pi:** watcher on Pi with rclone-synced Drive folder; PCs run opener only.

## Later: The Samwich Shop website + AWS (decided Dec 2026, not started)
Build after the local pipeline is finished. The current Drive + samdesk setup stays in use
until this replaces it.
- **Website** for The Samwich Shop so people upload through the site, never directly into
  storage. Tentative host: **AWS Amplify** (everything in one AWS account); alternatives
  considered: Cloudflare Workers (free tier, Turnstile; Next.js via vinext/OpenNext, build
  in CI on Windows), Vercel (Hobby is non-commercial -> would need Pro).
- **Two upload areas:**
  - Public **Request a print**: models (`.stl`/`.3mf`/`.step`) + name, contact, color,
    quantity, notes. CAPTCHA (Turnstile works on any host), type/size limits, rate limit;
    files are untrusted -> review folder, never auto-opened.
  - Private **My uploads** (login, e.g. Cognito, just Samuel): sliced `.gcode.3mf` straight
    into the print inbox -> Print Jobs.
- **Storage moves from Google Drive to S3** (one bucket, e.g. `samwich-printbox`, prefixes
  `inbox/`, `requests/`, `processed/`, `archive/`). Browser uploads via presigned S3 URLs.
  PCs mount the bucket as a drive with **rclone mount** (needs WinFsp on Windows; verify
  flags/VFS cache mode in rclone docs before setup). AWS Mountpoint is Linux-only.
- **Processor moves to AWS Lambda** triggered by S3 events (no polling, no Google OAuth).
  Parsing logic reused; secrets in SSM Parameter Store / Secrets Manager.
- **Notion:** add a **Print Requests** database linked to Print Jobs
  (New -> Quoted -> Accepted -> Sliced -> Done), unless decided otherwise.
- **Open links:** S3 presigned URLs make `orcaslicer://open?file=` work without a helper;
  Bambu Studio still needs the local opener (its links only accept makerworld.com).
- Printer status monitor (local MQTT) can't move to the cloud; it stays on a home machine.
- **Open questions:** domain name; final hosting choice; separate Requests DB vs a
  status in Print Jobs; retention policy for finished files (suggested: archive on Done,
  trash after ~90 days).

## Notion
- Print Jobs database: https://app.notion.com/p/41eda0e940bf81bc85ebcff87fda6ecf
- Integration: internal "PrintBox" (Read/Update/Insert content), connected to Print Jobs.
