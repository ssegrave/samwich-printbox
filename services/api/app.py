"""samwich-api Lambda: the jobs API behind https://api.samwichshop.com (docs/CLOUD.md stage 7).

API Gateway (HTTP API) has already checked the Cognito access token's signature, expiry and client
before this runs. Here we add: caller must be in the `admins` group AND have an authenticator app
(MFA) turned on (the pool's MFA is optional, so this is where it becomes required for admins).

Routes (all JSON):
  GET  /me                     who am I (works for any signed-in user; tells the page if MFA is on)
  GET  /jobs?status=new        jobs with that status, newest first (+ first-plate thumbnail URL)
  GET  /jobs/{id}              one job (+ all thumbnail URLs)
  POST /jobs/{id}/status       {"status": "approved", "from": "new"} - one allowed step, see MOVES
  POST /jobs/{id}/download     short-lived S3 link to the .gcode.3mf, for "Open in slicer"
  POST /uploads                {"filename", "size"} -> one-time S3 upload form (uploaders + admins)
  GET  /uploads                the caller's own web uploads and their status
  GET  /network                is the caller's current network allowed to reach the P1S? (senders + admins)
  POST /network                allow the caller's current network for NETWORK_DAYS (senders + admins)
Also invoked daily by an EventBridge schedule (no routeKey): removes expired networks.

"Allow my network" (stage 9.2): the P1S ports on the server are open only to the addresses in one EC2
managed prefix list. Each entry is one sender's home IPv4 /32 with "u=<username>;exp=<UTC time>" as its
description. The address always comes from the connection (API Gateway sourceIp), never from the request.
Never starts a print: printing stays a person pressing Print in the slicer.
"""
import ipaddress
import json
import logging
import os
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

log = logging.getLogger()
log.setLevel(logging.INFO)

TABLE = os.environ.get("JOBS_TABLE", "samwich-jobs")
BUCKET = os.environ.get("JOBS_BUCKET", "samwich-printbox-jobs-084828595191")
USER_POOL_ID = os.environ.get("USER_POOL_ID", "")
ADMIN_GROUP = "admins"
UPLOAD_GROUPS = {"admins", "uploaders"}
SEND_GROUPS = {"admins", "senders"}
PREFIX_LIST_ID = os.environ.get("PREFIX_LIST_ID", "")
NETWORK_DAYS = 30
MAX_UPLOAD = 200 * 1024 * 1024  # same limit as the validator (validate.MAX_FILE_MB)
UPLOAD_SECONDS = 15 * 60
THUMB_SECONDS = 15 * 60
DOWNLOAD_SECONDS = 5 * 60
LIST_LIMIT = 100

STATUSES = ("new", "approved", "printing", "done", "failed", "rejected", "invalid")
# Allowed status changes. "invalid" (failed validation) is final.
MOVES = {
    "new": {"approved", "rejected"},
    "approved": {"printing", "rejected", "new"},
    "printing": {"done", "failed"},
    "failed": {"approved", "rejected"},
    "rejected": {"new"},
    "done": set(),
    "invalid": set(),
}
JOB_ID = re.compile(r"^[0-9a-f]{20}$")
LIST_FIELDS = ("jobId", "status", "createdAt", "updatedAt", "name", "title", "originalFilename",
               "sender", "source", "printerModel", "printerVariant", "slicer", "plateCount",
               "printTime", "printTimeS", "weightG", "materials", "plates", "reasons", "thumbnails")

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE)
# Virtual-host style + SigV4 so links look like https://<bucket>.s3.us-east-1.amazonaws.com/...
s3 = boto3.client("s3", region_name="us-east-1",
                  config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
cognito = boto3.client("cognito-idp")
ec2 = boto3.client("ec2")

_user_cache: dict[str, tuple[float, dict]] = {}


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# ---------- helpers ----------

def _json_default(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(type(o).__name__)


def respond(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
            "body": json.dumps(body, default=_json_default)}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def claims_of(event) -> dict:
    return ((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt", {}).get("claims") or {}


def groups_of(claims: dict) -> list[str]:
    """API Gateway passes list claims as a string like "[admins uploaders]"."""
    raw = claims.get("cognito:groups") or ""
    if isinstance(raw, list):
        return raw
    return [g for g in re.split(r"[\s,]+", raw.strip("[]")) if g]


def user_info(username: str) -> dict:
    """MFA on? + email/name. The access token doesn't carry these, so ask Cognito (cached 5 min)."""
    cached = _user_cache.get(username)
    if cached and time.time() - cached[0] < 300:
        return cached[1]
    user = cognito.admin_get_user(UserPoolId=USER_POOL_ID, Username=username)
    attrs = {a["Name"]: a["Value"] for a in user.get("UserAttributes") or []}
    info = {"mfa": "SOFTWARE_TOKEN_MFA" in (user.get("UserMFASettingList") or []),
            "email": attrs.get("email", ""), "name": attrs.get("given_name", "")}
    _user_cache[username] = (time.time(), info)
    return info


def has_mfa(username: str) -> bool:
    return user_info(username)["mfa"]


def require_admin(claims: dict) -> str:
    username = claims.get("username") or claims.get("sub") or ""
    if ADMIN_GROUP not in groups_of(claims):
        raise HttpError(403, "Admins only.")
    if not has_mfa(username):
        raise HttpError(403, "Turn on your authenticator app (Account & security) to use admin actions.")
    return username


def presign(key: str, seconds: int, filename: str | None = None) -> str:
    params = {"Bucket": BUCKET, "Key": key}
    if filename:
        safe = re.sub(r'[^A-Za-z0-9._ -]', "_", filename)
        params["ResponseContentDisposition"] = f'attachment; filename="{safe}"'
    return s3.generate_presigned_url("get_object", Params=params, ExpiresIn=seconds)


def get_job(job_id: str) -> dict:
    if not JOB_ID.match(job_id or ""):
        raise HttpError(404, "No such job.")
    item = table.get_item(Key={"jobId": job_id}).get("Item")
    if not item:
        raise HttpError(404, "No such job.")
    return item


def safe_filename(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", name.replace("\\", "/").split("/")[-1]).strip(" .")
    return base[-120:] or "upload.gcode.3mf"


# ---------- routes ----------

def route_me(claims: dict, _event) -> dict:
    username = claims.get("username") or ""
    groups = groups_of(claims)
    return {"username": username, "groups": groups, "isAdmin": ADMIN_GROUP in groups,
            "mfa": has_mfa(username) if username else False}


def route_list(claims: dict, event) -> dict:
    require_admin(claims)
    status = ((event.get("queryStringParameters") or {}).get("status") or "new").lower()
    if status not in STATUSES:
        raise HttpError(400, f"status must be one of: {', '.join(STATUSES)}")
    res = table.query(IndexName="byStatus", KeyConditionExpression="#s = :s",
                      ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":s": status},
                      ScanIndexForward=False, Limit=LIST_LIMIT)
    jobs = []
    for item in res.get("Items", []):
        job = {k: item[k] for k in LIST_FIELDS if k in item}
        thumbs = item.get("thumbnails") or []
        job["thumbnailUrl"] = presign(thumbs[0], THUMB_SECONDS) if thumbs else None
        job.pop("thumbnails", None)
        jobs.append(job)
    return {"status": status, "jobs": jobs, "more": "LastEvaluatedKey" in res}


def route_get(claims: dict, event) -> dict:
    require_admin(claims)
    item = get_job((event.get("pathParameters") or {}).get("id", ""))
    item["thumbnailUrls"] = [presign(k, THUMB_SECONDS) for k in item.get("thumbnails") or []]
    item["moves"] = sorted(MOVES.get(item.get("status"), set()))
    return item


def route_status(claims: dict, event) -> dict:
    username = require_admin(claims)
    job_id = (event.get("pathParameters") or {}).get("id", "")
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        raise HttpError(400, "Body must be JSON.")
    new, old = str(body.get("status", "")).lower(), str(body.get("from", "")).lower()
    item = get_job(job_id)
    current = item.get("status")
    if old and old != current:
        raise HttpError(409, f"This job is now '{current}' (someone changed it). Reload and try again.")
    if new not in MOVES.get(current, set()):
        raise HttpError(400, f"Can't move a '{current}' job to '{new}'.")
    at = now_iso()
    try:
        res = table.update_item(
            Key={"jobId": job_id},
            UpdateExpression="SET #s = :new, updatedAt = :at, "
                             "statusHistory = list_append(if_not_exists(statusHistory, :empty), :entry)",
            ConditionExpression="#s = :old",  # nobody changed it since we looked
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":new": new, ":old": current, ":at": at, ":empty": [],
                                       ":entry": [{"from": current, "to": new, "at": at, "by": username}]},
            ReturnValues="ALL_NEW")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise HttpError(409, "Someone changed this job at the same moment. Reload and try again.")
        raise
    log.info(json.dumps({"event": "status", "jobId": job_id, "from": current, "to": new, "by": username}))
    attrs = res["Attributes"]
    return {"jobId": job_id, "status": attrs["status"], "updatedAt": attrs["updatedAt"]}


def route_download(claims: dict, event) -> dict:
    username = require_admin(claims)
    item = get_job((event.get("pathParameters") or {}).get("id", ""))
    if item.get("status") == "invalid" or not str(item.get("s3Key", "")).startswith("approved/"):
        raise HttpError(400, "This file didn't pass validation, so it can't be opened in a slicer.")
    log.info(json.dumps({"event": "download", "jobId": item["jobId"], "by": username}))
    return {"jobId": item["jobId"], "url": presign(item["s3Key"], DOWNLOAD_SECONDS, item.get("originalFilename")),
            "expiresIn": DOWNLOAD_SECONDS, "filename": item.get("originalFilename"),
            "printerModel": item.get("printerModel"), "slicer": item.get("slicer"), "name": item.get("name")}


def route_upload_create(claims: dict, event) -> dict:
    if not UPLOAD_GROUPS & set(groups_of(claims)):
        raise HttpError(403, "Your account can't upload files. Ask Samuel for upload access.")
    username = claims.get("username") or ""
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        raise HttpError(400, "Body must be JSON.")
    filename = str(body.get("filename") or "")
    size = body.get("size")
    if not filename.lower().endswith(".3mf"):
        raise HttpError(400, "Upload a sliced .gcode.3mf file (File > Export > Export plate sliced file).")
    if not isinstance(size, int) or not 0 < size <= MAX_UPLOAD:
        raise HttpError(400, f"Files can be up to {MAX_UPLOAD // (1024 * 1024)} MB.")
    who = user_info(username)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    key = f"incoming/web/{stamp}-{secrets.token_hex(4)}-{safe_filename(filename)}"
    # Metadata goes into the signed policy, so the browser can't change who/what it says.
    meta = {"x-amz-meta-source": "web", "x-amz-meta-uploaded-by": urllib.parse.quote(who["email"] or username),
            "x-amz-meta-uploader-id": username, "x-amz-meta-original-filename": urllib.parse.quote(filename[-200:])}
    post = s3.generate_presigned_post(
        Bucket=BUCKET, Key=key, Fields=meta,
        Conditions=[{k: v} for k, v in meta.items()] + [["content-length-range", 1, MAX_UPLOAD]],
        ExpiresIn=UPLOAD_SECONDS)
    log.info(json.dumps({"event": "upload-form", "key": key, "by": username, "size": size}))
    return {"url": post["url"], "fields": post["fields"], "key": key, "maxBytes": MAX_UPLOAD}


def route_upload_list(claims: dict, _event) -> dict:
    if not UPLOAD_GROUPS & set(groups_of(claims)):
        raise HttpError(403, "Your account can't upload files.")
    res = table.query(IndexName="byUploader", KeyConditionExpression="uploaderId = :u",
                      ExpressionAttributeValues={":u": claims.get("username") or "-"},
                      ScanIndexForward=False, Limit=50)
    jobs = []
    for item in res.get("Items", []):
        job = {k: item[k] for k in LIST_FIELDS if k in item}
        thumbs = item.get("thumbnails") or []
        job["thumbnailUrl"] = presign(thumbs[0], THUMB_SECONDS) if thumbs else None
        job.pop("thumbnails", None)
        jobs.append(job)
    return {"jobs": jobs}


# ---------- "Allow my network" (stage 9.2) ----------

def require_sender(claims: dict) -> str:
    if not SEND_GROUPS & set(groups_of(claims)):
        raise HttpError(403, "Sending from your slicer isn't turned on for your account. Ask Samuel.")
    return claims.get("username") or ""


def source_ip(event) -> str:
    return ((event.get("requestContext") or {}).get("http") or {}).get("sourceIp") or ""


def public_ipv4(ip: str) -> str:
    """The caller's address if it is a public IPv4 address (the P1S is only reachable over IPv4)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        raise HttpError(400, "Couldn't tell your network's address.")
    if addr.version != 4 or not addr.is_global:
        raise HttpError(400, f"Your network's address ({ip}) can't be allowed: it needs to be a public IPv4 address.")
    return str(addr)


def describe_entry(username: str, expires: datetime) -> str:
    return f"u={username};exp={expires.strftime('%Y-%m-%dT%H:%M:%SZ')}"


def parse_entry(entry: dict) -> dict:
    """{"cidr", "user", "expires"} from a prefix list entry (unknown descriptions: no user, no expiry)."""
    fields = dict(part.split("=", 1) for part in (entry.get("Description") or "").split(";") if "=" in part)
    try:
        expires = datetime.strptime(fields.get("exp", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        expires = None
    return {"cidr": entry["Cidr"], "user": fields.get("u"), "expires": expires}


def network_entries() -> list[dict]:
    entries, token = [], None
    while True:
        kw = {"PrefixListId": PREFIX_LIST_ID, **({"NextToken": token} if token else {})}
        res = ec2.get_managed_prefix_list_entries(**kw)
        entries += [parse_entry(e) for e in res.get("Entries", [])]
        token = res.get("NextToken")
        if not token:
            return entries


def prefix_list() -> dict:
    return ec2.describe_managed_prefix_lists(PrefixListIds=[PREFIX_LIST_ID])["PrefixLists"][0]


def modify_networks(add: list[dict], remove: list[str]) -> None:
    """Change the prefix list, waiting out an earlier change that is still being applied."""
    if not add and not remove:
        return
    for attempt in range(8):
        pl = prefix_list()
        if pl["State"].endswith("in-progress"):
            time.sleep(1)
            continue
        kw = {"PrefixListId": PREFIX_LIST_ID, "CurrentVersion": pl["Version"]}
        if add:
            kw["AddEntries"] = add
        if remove:
            kw["RemoveEntries"] = [{"Cidr": c} for c in remove]
        try:
            ec2.modify_managed_prefix_list(**kw)
            return
        except ClientError as e:
            # Someone else changed it between our read and write: read again and retry.
            if e.response["Error"]["Code"] not in ("IncorrectState", "PrefixListVersionMismatch"):
                raise
            time.sleep(1)
    raise HttpError(503, "The network list is busy. Try again in a minute.")


def wait_settled() -> None:
    for _ in range(8):
        if not prefix_list()["State"].endswith("in-progress"):
            return
        time.sleep(1)


def network_view(username: str, ip: str, entries: list[dict]) -> dict:
    now = datetime.now(timezone.utc)
    here = next((e for e in entries if e["cidr"] == f"{ip}/32"), None)
    mine = next((e for e in entries if e["user"] == username), None)
    iso = lambda d: d.isoformat(timespec="seconds") if d else None  # noqa: E731
    return {
        "ip": ip,
        "allowed": bool(here and (here["expires"] is None or here["expires"] > now)),
        "allowedUntil": iso(here["expires"]) if here else None,
        "mine": {"ip": mine["cidr"].split("/")[0], "expires": iso(mine["expires"])} if mine else None,
        "days": NETWORK_DAYS,
        "host": "3.230.59.163",
    }


def route_network_get(claims: dict, event) -> dict:
    username = require_sender(claims)
    return network_view(username, source_ip(event), network_entries())


def route_network_allow(claims: dict, event) -> dict:
    username = require_sender(claims)
    ip = public_ipv4(source_ip(event))
    cidr = f"{ip}/32"
    now = datetime.now(timezone.utc)
    entries = network_entries()
    expired = {e["cidr"] for e in entries if e["expires"] and e["expires"] <= now}
    # One network per person: allowing a new one drops their old one.
    old_mine = {e["cidr"] for e in entries if e["user"] == username and e["cidr"] != cidr}
    remove = (expired | old_mine) - {cidr}
    entry = {"Cidr": cidr, "Description": describe_entry(username, now + timedelta(days=NETWORK_DAYS))}
    if cidr in {e["cidr"] for e in entries}:
        # Renewing (or a shared address): replace the entry so its expiry moves on.
        modify_networks([], sorted(remove | {cidr}))
        wait_settled()
    else:
        if remove:
            modify_networks([], sorted(remove))
            wait_settled()
        if len(entries) - len(remove) >= prefix_list()["MaxEntries"]:
            raise HttpError(409, "The sender list is full right now. Ask Samuel.")
    modify_networks([entry], [])
    log.info(json.dumps({"event": "network-allow", "by": username, "ip": ip, "dropped": sorted(remove)}))
    return network_view(username, ip, [parse_entry(entry)])


def cleanup_networks() -> dict:
    now = datetime.now(timezone.utc)
    expired = sorted(e["cidr"] for e in network_entries() if e["expires"] and e["expires"] <= now)
    modify_networks([], expired)
    log.info(json.dumps({"event": "network-cleanup", "removed": expired}))
    return {"removed": expired}


ROUTES = {
    "GET /me": route_me,
    "GET /jobs": route_list,
    "GET /jobs/{id}": route_get,
    "POST /jobs/{id}/status": route_status,
    "POST /jobs/{id}/download": route_download,
    "POST /uploads": route_upload_create,
    "GET /uploads": route_upload_list,
    "GET /network": route_network_get,
    "POST /network": route_network_allow,
}


def lambda_handler(event, context):
    if event.get("source") == "aws.events":  # the daily EventBridge schedule (web requests never have this)
        return cleanup_networks()
    route = ROUTES.get(event.get("routeKey", ""))
    if not route:
        return respond(404, {"message": "Not found."})
    try:
        return respond(200, route(claims_of(event), event))
    except HttpError as e:
        return respond(e.status, {"message": str(e)})
    except Exception:  # noqa: BLE001 - log it, don't leak details to the browser
        log.exception("unhandled error on %s", event.get("routeKey"))
        return respond(500, {"message": "Something went wrong on our side."})
