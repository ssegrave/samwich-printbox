"""Validator Lambda (docs/CLOUD.md stage 4.4).

Triggered by S3 ObjectCreated under incoming/. For each new file:
  1. download it to /tmp and run validate.check_file,
  2. save the plate preview(s) to thumbnails/<jobId>/plate<N>.png,
  3. write the job item to DynamoDB (only if it doesn't exist yet),
  4. move the file to approved/ (checks passed) or rejected/ (failed): copy, then delete from incoming/.

Idempotent: jobId is derived from the incoming key, and the bridge re-puts the same key if its
Bambuddy delete failed. A second event for the same key finds the item already there, leaves it
alone (Samuel may have changed its status) and just finishes the move.
"""
import hashlib
import json
import logging
import os
import tempfile
import urllib.parse
import zipfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

import validate

log = logging.getLogger()
log.setLevel(logging.INFO)

TABLE = os.environ["JOBS_TABLE"]
INCOMING = "incoming/"
TMP_DIR = os.environ.get("TMP_DIR", "/tmp")  # Lambda's writable scratch space

s3 = boto3.client("s3")
table = boto3.resource("dynamodb").Table(TABLE)


def job_id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:20]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def meta_value(meta: dict, name: str):
    v = meta.get(name)
    return urllib.parse.unquote(v) if v else None


def to_dynamo(obj):
    """Floats -> Decimal, drop None/empty values (DynamoDB rejects floats and empty sets)."""
    return json.loads(json.dumps(obj), parse_float=Decimal)


def build_item(jid, key, dest_key, head, info, checks, thumbs, digest, now):
    meta = head.get("Metadata", {})
    item = {
        "jobId": jid,
        "createdAt": now,
        "status": "new" if validate.passed(checks) else "invalid",
        "validation": "passed" if validate.passed(checks) else "failed",
        "reasons": validate.reasons(checks),
        "checks": checks,
        "source": meta_value(meta, "source") or "unknown",
        "sender": meta_value(meta, "uploaded-by"),
        "uploaderId": meta_value(meta, "uploader-id"),  # web uploads: Cognito user id (index byUploader)
        "originalFilename": meta_value(meta, "original-filename") or key[len(INCOMING):],
        "incomingKey": key,
        "s3Key": dest_key,
        "fileSize": head.get("ContentLength"),
        "sha256": digest,
        "bambuddyFileId": meta_value(meta, "bambuddy-file-id"),
        "receivedAt": meta_value(meta, "bambuddy-created-at"),
        "thumbnails": thumbs,
    }
    if info:
        item.update({
            "name": info.get("name"),
            "title": info.get("title"),
            "slicer": info.get("slicer"),
            "printerModel": info.get("printer_model"),
            "printerVariant": info.get("printer_variant"),
            "plateCount": info.get("plate_count"),
            "printTimeS": info.get("total_print_time_s"),
            "printTime": info.get("total_print_time"),
            "weightG": info.get("total_weight_g"),
            "materials": info.get("materials"),
            "plates": [
                {k: p.get(k) for k in ("index", "print_time_s", "weight_g", "nozzle_diameters", "filaments")}
                for p in info.get("plates", [])
            ],
        })
    return to_dynamo({k: v for k, v in item.items() if v not in (None, "", [])})


def save_thumbnails(bucket, jid, path, info) -> list:
    keys = []
    if not info:
        return keys
    with zipfile.ZipFile(path) as z:
        for p in info["plates"]:
            member = p.get("thumbnail_member")
            if member:
                tkey = f"thumbnails/{jid}/plate{p['index']}.png"
                s3.put_object(Bucket=bucket, Key=tkey, Body=z.read(member), ContentType="image/png")
                keys.append(tkey)
    return keys


def process(bucket: str, key: str) -> dict:
    jid = job_id(key)
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        # Without s3:ListBucket (deliberately not granted), S3 reports a missing key as 403, not 404.
        # The role can read every incoming/ key, so 403 here means the file is already gone.
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound", "403", "AccessDenied"):
            log.info("already moved: %s", key)  # duplicate event after a finished run
            return {"jobId": jid, "result": "gone"}
        raise

    with tempfile.TemporaryDirectory(dir=TMP_DIR) as tmp:
        path = Path(tmp) / "job.3mf"
        if head["ContentLength"] <= validate.MAX_FILE_BYTES:
            s3.download_file(bucket, key, str(path))
            info, checks = validate.check_file(path)
            digest = sha256_file(path)
        else:  # don't pull a huge file into the Lambda at all
            info, digest = None, None
            checks = [{"name": "size", "ok": False,
                       "detail": f"{head['ContentLength']} bytes (max {validate.MAX_FILE_BYTES})"}]
        ok = validate.passed(checks)
        dest_key = ("approved/" if ok else "rejected/") + key[len(INCOMING):]
        thumbs = save_thumbnails(bucket, jid, path, info) if ok else []

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    item = build_item(jid, key, dest_key, head, info, checks, thumbs, digest, now)
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(jobId)")
        result = "created"
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        result = "exists"

    s3.copy_object(Bucket=bucket, Key=dest_key, CopySource={"Bucket": bucket, "Key": key},
                   MetadataDirective="COPY")
    s3.delete_object(Bucket=bucket, Key=key)
    log.info(json.dumps({"jobId": jid, "result": result, "status": item["status"], "key": key,
                         "dest": dest_key, "sender": item.get("sender"), "reasons": item.get("reasons", [])}))
    return {"jobId": jid, "result": result, "status": item["status"], "dest": dest_key}


def lambda_handler(event, context):
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        if not key.startswith(INCOMING) or key.endswith("/"):
            continue
        results.append(process(bucket, key))
    return {"results": results}
