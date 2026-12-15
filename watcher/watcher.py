#!/usr/bin/env python3
"""
PrintBox watcher - Phase 2 (parse + Notion).

Watches a drop folder (default: ~/Documents/PrintBox, or INBOX_DIR) for sliced Bambu Studio / OrcaSlicer files (.gcode.3mf),
waits until each file has finished copying, reads the slicer metadata inside it,
and files it:

  processed/<timestamp>_<name>.gcode.3mf   the original file
  processed/<timestamp>_<name>.json        everything parsed from it (+ "notion" sync result)
  processed/<timestamp>_<name>.plateN.png  plate preview image(s)
  failed/<timestamp>_<name>...             + .error.txt explaining why

Each processed job then gets a row in the Notion Print Jobs database (see notion.py) when
NOTION_TOKEN is set. Settings come from the environment, then the repo's .env.
Standard library only.
"""
import json
import logging
import os
import shutil
import socket
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """KEY=VALUE lines from .env; real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import notion  # noqa: E402  (after .env is loaded)
import printers  # noqa: E402
from parse3mf import extract_thumbnails, fmt_duration, job_name, parse_3mf  # noqa: E402,F401

INBOX =Path(os.environ.get("INBOX_DIR") or (Path.home() / "Documents" / "PrintBox")).expanduser()
PROCESSED = INBOX / "processed"
FAILED = INBOX / "failed"
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "3"))
STABLE_CHECKS = int(os.environ.get("STABLE_CHECKS", "2"))   # unchanged polls before processing
BAD_ZIP_GRACE = float(os.environ.get("BAD_ZIP_GRACE_SECONDS", "120"))

log = logging.getLogger("printbox")


# ------------------------------------------------------------- pipeline -----

def handle_job(path: Path, info: dict) -> None:
    """Log what was parsed. Notion sync happens after filing (sync_notion)."""
    plates = ", ".join(
        f"plate {p['index']}: {p['print_time']} / {p['weight_g']} g" for p in info["plates"]
    )
    log.info(
        "PARSED %s | %s | printer=%r (%s) | %s | materials=%s",
        info["name"], info["slicer"] or info["slicer_version"],
        info["printer_model"], info["printer_variant"], plates, ",".join(info["materials"]),
    )


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def file_success(path: Path, info: dict) -> Path:
    """Move the job into processed/ and return the path of its .json."""
    PROCESSED.mkdir(exist_ok=True)
    dest_stem = PROCESSED / f"{stamp()}_{info['name']}"
    info["thumbnails"] = extract_thumbnails(path, info, dest_stem)
    info["processed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    dest = dest_stem.with_name(dest_stem.name + _suffixes(path))
    info["processed_file"] = f"processed/{dest.name}"
    json_path = dest_stem.with_name(dest_stem.name + ".json")
    json_path.write_text(json.dumps(info, indent=2))
    shutil.move(str(path), str(dest))
    log.info("-> processed/%s", dest_stem.name)
    return json_path


def sync_notion(info: dict, json_path: Path) -> None:
    """Create the Print Jobs row. Failures are logged and recorded in the .json, never fatal."""
    if not notion.configured():
        log.warning("Notion: NOTION_TOKEN / NOTION_DATABASE_ID not set, skipping")
        return
    try:
        images = [PROCESSED / name for name in info.get("thumbnails", [])]
        result = notion.create_job(info, info["processed_file"], images)
        info["notion"] = {"synced": True, **result}
        log.info("Notion: %s created %s (%d preview%s)", result["job_id"] or "row", result["url"],
                 result["previews"], "" if result["previews"] == 1 else "s")
    except Exception as e:  # noqa: BLE001
        info["notion"] = {"synced": False, "error": f"{type(e).__name__}: {e}"}
        log.error("Notion: sync failed for %s: %s", info["name"], e)
    json_path.write_text(json.dumps(info, indent=2))


def file_failure(path: Path, reason: str) -> None:
    FAILED.mkdir(exist_ok=True)
    dest = FAILED / f"{stamp()}_{path.name}"
    shutil.move(str(path), str(dest))
    dest.with_name(dest.name + ".error.txt").write_text(reason + "\n")
    log.error("FAILED %s: %s -> failed/%s", path.name, reason, dest.name)


def _suffixes(path: Path) -> str:
    return ".gcode.3mf" if path.name.lower().endswith(".gcode.3mf") else path.suffix


def is_candidate(p: Path) -> bool:
    n = p.name
    return (
        p.is_file()
        and n.lower().endswith(".3mf")
        and not n.startswith((".", "~$"))
    )


def single_instance(port: int) -> socket.socket | None:
    """Hold a localhost port as a per-PC lock so a second watcher can't start (keep the socket)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", port))
        return s
    except OSError:
        s.close()
        return None


def wait_for_drive() -> None:
    """At login Google Drive may not be mounted yet; wait for the folder that holds the inbox."""
    if INBOX.parent.exists():
        return
    if sys.stdout:  # None under pythonw
        print(f"Waiting for {INBOX.parent} (is Google Drive running?) ...")
    while not INBOX.parent.exists():
        time.sleep(10)


def main() -> None:
    lock = single_instance(int(os.environ.get("WATCHER_LOCK_PORT", "8764")))
    if lock is None:
        if sys.stdout:
            print("Another PrintBox watcher is already running on this PC; exiting.")
        sys.exit(0)
    wait_for_drive()
    for d in (INBOX, PROCESSED, FAILED):
        d.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(INBOX / "printbox.log", encoding="utf-8")]
    if sys.stdout:  # None under pythonw (background mode)
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )
    log.info("Watching %s (poll %ss, %s stable checks)", INBOX, POLL_SECONDS, STABLE_CHECKS)
    printers.start(PROCESSED, INBOX / "printers.json")  # Printing/Done/Failed from printer status

    seen: dict[Path, tuple[int, float, int, float]] = {}  # path -> (size, mtime, stable_count, first_seen)
    while True:
        try:
            current = {p for p in INBOX.iterdir() if is_candidate(p)}
            for gone in set(seen) - current:
                seen.pop(gone, None)

            for p in sorted(current):
                try:
                    st = p.stat()
                except FileNotFoundError:
                    continue
                size, mtime = st.st_size, st.st_mtime
                prev = seen.get(p)
                if prev and prev[0] == size and prev[1] == mtime:
                    stable, first = prev[2] + 1, prev[3]
                else:
                    stable, first = 0, prev[3] if prev else time.time()
                seen[p] = (size, mtime, stable, first)
                if size == 0 or stable < STABLE_CHECKS:
                    continue

                try:
                    info = parse_3mf(p)
                except PermissionError:
                    continue  # Windows: slicer still has the file open; retry next poll
                except zipfile.BadZipFile:
                    if time.time() - first < BAD_ZIP_GRACE:
                        continue  # probably still copying; check again next poll
                    file_failure(p, "Not a valid 3MF/zip archive.")
                    seen.pop(p, None)
                    continue
                except Exception as e:  # noqa: BLE001
                    file_failure(p, f"{type(e).__name__}: {e}")
                    seen.pop(p, None)
                    continue

                try:
                    handle_job(p, info)
                    json_path = file_success(p, info)
                except PermissionError:
                    continue  # file locked mid-move; retry next poll
                except Exception as e:  # noqa: BLE001
                    log.exception("Pipeline error")
                    try:
                        file_failure(p, f"{type(e).__name__}: {e}")
                    except OSError:
                        log.exception("Could not move %s to failed/", p.name)
                else:
                    sync_notion(info, json_path)
                seen.pop(p, None)
        except Exception:  # noqa: BLE001
            log.exception("Watcher loop error")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
