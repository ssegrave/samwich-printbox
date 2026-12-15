"""PrintBox bridge: Bambuddy virtual-printer uploads -> S3 incoming/ (docs/CLOUD.md stage 4.3).

Runs on the EC2 instance next to Bambuddy. Every POLL_SECONDS it lists the files in the
virtual printer's File Manager folder (Bambuddy REST API on localhost, API key auth) and for
each .3mf file:
  1. downloads it to /tmp (checks the size matches Bambuddy's listing),
  2. puts it to s3://S3_BUCKET/incoming/<created>-bb<id>-<name> with metadata
     (original filename, sender username, Bambuddy id, created time, model),
  3. deletes it in Bambuddy (moves it to Bambuddy's trash).

The instance role may only s3:PutObject under incoming/ (no read/list/delete), so the bridge
can't check S3. Keys are deterministic per Bambuddy file: if step 3 fails, the next poll puts
the same key again (a new S3 version) and the Lambda must treat that as the same job.
"""

import json
import logging
import os
import re
import signal
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

API = os.environ.get("BAMBUDDY_URL", "http://127.0.0.1:8000").rstrip("/") + "/api/v1"
KEY_FILE = os.environ.get("BAMBUDDY_API_KEY_FILE", "/run/secrets/bambuddy_api_key")
BUCKET = os.environ["S3_BUCKET"]
PREFIX = os.environ.get("S3_PREFIX", "incoming/")
REGION = os.environ.get("AWS_REGION", "us-east-1")
FOLDER_NAME = os.environ.get("VP_FOLDER_NAME", "Virtual Printer")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "30"))
MAX_BYTES = int(os.environ.get("MAX_FILE_MB", "400")) * 1024 * 1024

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bridge")

stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
signal.signal(signal.SIGINT, lambda *_: stop.set())

with open(KEY_FILE, encoding="utf-8") as fh:
    API_KEY = fh.read().strip()

s3 = boto3.client("s3", region_name=REGION, config=Config(retries={"max_attempts": 5, "mode": "standard"}))
# One PutObject per file: multipart would also need s3:AbortMultipartUpload to clean up failures.
SINGLE_PUT = TransferConfig(multipart_threshold=MAX_BYTES + 1, use_threads=False)


def api(method, path, timeout=60):
    req = urllib.request.Request(API + path, method=method, headers={"X-API-Key": API_KEY})
    return urllib.request.urlopen(req, timeout=timeout)


def api_json(path):
    with api("GET", path) as resp:
        return json.load(resp)


def find_folder_id():
    """Id of the top-level, non-external folder named FOLDER_NAME (the VP's upload folder)."""
    def walk(items):
        for item in items:
            yield item
            yield from walk(item.get("children") or [])

    folders = list(walk(api_json("/library/folders")))
    matches = [f for f in folders if f["name"] == FOLDER_NAME and not f.get("is_external")]
    matches.sort(key=lambda f: f.get("parent_id") is not None)  # prefer top level
    if not matches:
        raise RuntimeError(f"no folder named {FOLDER_NAME!r}; have: {sorted({f['name'] for f in folders})}")
    return matches[0]["id"]


def s3_key(f):
    created = re.sub(r"\D", "", str(f.get("created_at") or ""))[:14] or "unknown"
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", f["filename"]).strip("._") or "file.3mf"
    return f"{PREFIX}{created}-bb{f['id']}-{name}"


def metadata(f):
    # S3 user metadata must be ASCII: percent-encode the values.
    raw = {
        "source": "bambuddy-vp",
        "original-filename": f["filename"],
        "uploaded-by": f.get("created_by_username") or "",
        "bambuddy-file-id": str(f["id"]),
        "bambuddy-created-at": str(f.get("created_at") or ""),
        "sliced-for-model": f.get("sliced_for_model") or "",
        "print-name": f.get("print_name") or "",
    }
    return {k: urllib.parse.quote(v, safe=" ._-:@") for k, v in raw.items() if v}


def hand_off(f, skipped):
    fid = f["id"]
    if f.get("file_size", 0) > MAX_BYTES:
        if fid not in skipped:
            log.warning("file %s %r is %s bytes, over MAX_FILE_MB; leaving it in Bambuddy", fid, f["filename"], f["file_size"])
            skipped.add(fid)
        return
    key = s3_key(f)
    with tempfile.NamedTemporaryFile(dir="/tmp") as tmp:
        with api("GET", f"/library/files/{fid}/download", timeout=300) as resp:
            while chunk := resp.read(1024 * 1024):
                tmp.write(chunk)
        tmp.flush()
        size = os.path.getsize(tmp.name)
        if f.get("file_size") and size != f["file_size"]:
            raise RuntimeError(f"downloaded {size} bytes, Bambuddy says {f['file_size']}")
        s3.upload_file(tmp.name, BUCKET, key, Config=SINGLE_PUT,
                       ExtraArgs={"Metadata": metadata(f), "ContentType": "model/3mf"})
    log.info("put s3://%s/%s (%s bytes, from %s)", BUCKET, key, size, f.get("created_by_username") or "?")
    try:
        with api("DELETE", f"/library/files/{fid}"):
            pass
    except urllib.error.HTTPError as e:
        if e.code != 404:  # already gone is fine
            raise
    log.info("deleted Bambuddy file %s %r", fid, f["filename"])


def main():
    log.info("bridge starting: %s -> s3://%s/%s every %ss", API, BUCKET, PREFIX, POLL_SECONDS)
    folder_id = None
    skipped = set()
    while not stop.is_set():
        try:
            if folder_id is None:
                folder_id = find_folder_id()
                log.info("watching Bambuddy folder %r (id %s)", FOLDER_NAME, folder_id)
            files = api_json(f"/library/files?folder_id={folder_id}")
            for f in files:
                if stop.is_set():
                    break
                if not f["filename"].lower().endswith(".3mf"):
                    continue
                try:
                    hand_off(f, skipped)
                except Exception as e:  # one bad file must not block the others
                    log.error("file %s %r: %s", f["id"], f["filename"], e)
        except urllib.error.HTTPError as e:
            log.error("Bambuddy API %s: %s", e.code, e.read()[:300])
            if e.code == 404:
                folder_id = None  # folder renamed/recreated: look it up again
        except Exception as e:
            log.error("poll failed: %s", e)
            folder_id = None
        stop.wait(POLL_SECONDS)
    log.info("bridge stopped")


if __name__ == "__main__":
    main()
