"""Jobs API tests. Run from the repo root:  py -m unittest discover -s services/api/tests -v

boto3/botocore are replaced by small fakes, so no AWS access is needed.
"""
import json
import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


class FakeClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


def stub_boto3():
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda *a, **k: None
    boto3.resource = lambda *a, **k: types.SimpleNamespace(Table=lambda name: None)
    botocore = types.ModuleType("botocore")
    exceptions = types.ModuleType("botocore.exceptions")
    exceptions.ClientError = FakeClientError
    config = types.ModuleType("botocore.config")
    config.Config = lambda **k: None
    sys.modules.update({"boto3": boto3, "botocore": botocore, "botocore.exceptions": exceptions,
                        "botocore.config": config})
    sys.modules.pop("app", None)
    import app
    return app


app = stub_boto3()


class FakeTable:
    def __init__(self, items):
        self.items = {i["jobId"]: dict(i) for i in items}
        self.updates = []

    def get_item(self, Key):
        item = self.items.get(Key["jobId"])
        return {"Item": dict(item)} if item else {}

    def query(self, IndexName, KeyConditionExpression, ExpressionAttributeValues, ScanIndexForward, Limit,
              ExpressionAttributeNames=None):
        field, value = ("status", ExpressionAttributeValues[":s"]) if IndexName == "byStatus" \
            else ("uploaderId", ExpressionAttributeValues[":u"])
        rows = sorted((i for i in self.items.values() if i.get(field) == value),
                      key=lambda i: i["createdAt"], reverse=not ScanIndexForward)
        return {"Items": [dict(r) for r in rows[:Limit]]}

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeNames,
                    ExpressionAttributeValues, ReturnValues):
        item = self.items[Key["jobId"]]
        v = ExpressionAttributeValues
        if item["status"] != v[":old"]:
            raise FakeClientError("ConditionalCheckFailedException")
        item["status"] = v[":new"]
        item["updatedAt"] = v[":at"]
        item["statusHistory"] = item.get("statusHistory", []) + v[":entry"]
        self.updates.append(v[":entry"][0])
        return {"Attributes": dict(item)}


class FakeS3:
    def __init__(self):
        self.posts = []

    def generate_presigned_post(self, Bucket, Key, Fields, Conditions, ExpiresIn):
        self.posts.append({"Key": Key, "Fields": Fields, "Conditions": Conditions, "ExpiresIn": ExpiresIn})
        return {"url": f"https://{Bucket}.s3.amazonaws.com/", "fields": dict(Fields, key=Key, policy="p")}

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://bucket.s3.us-east-1.amazonaws.com/{Params['Key']}?expires={ExpiresIn}"


class FakeCognito:
    def __init__(self, mfa_users):
        self.mfa_users = set(mfa_users)

    def admin_get_user(self, UserPoolId, Username):
        attrs = {"UserAttributes": [{"Name": "email", "Value": f"{Username}@example.com"}]}
        return dict(attrs, UserMFASettingList=["SOFTWARE_TOKEN_MFA"]) if Username in self.mfa_users else attrs


JOB = {"jobId": "a" * 20, "status": "new", "createdAt": "2026-12-16T10:00:00+00:00", "name": "Cube",
       "s3Key": "approved/x-Cube.gcode.3mf", "originalFilename": "Cube.gcode.3mf",
       "thumbnails": ["thumbnails/aaaa/plate1.png"], "printerModel": "Bambu Lab P1S"}
OLDER = dict(JOB, jobId="b" * 20, createdAt="2026-12-15T10:00:00+00:00", name="Older")
WEB = dict(JOB, jobId="d" * 20, uploaderId="up", sender="up@example.com", name="Web upload")
BAD = dict(JOB, jobId="c" * 20, status="invalid", s3Key="rejected/x-Bad.3mf", thumbnails=[])


class FakeEc2:
    """A managed prefix list: entries {Cidr: Description}, version, max entries."""
    def __init__(self, entries=None, max_entries=10):
        self.entries = dict(entries or {})
        self.version, self.max = 1, max_entries
        self.calls = []

    def get_managed_prefix_list_entries(self, PrefixListId):
        return {"Entries": [{"Cidr": c, "Description": d} for c, d in self.entries.items()]}

    def describe_managed_prefix_lists(self, PrefixListIds):
        return {"PrefixLists": [{"State": "modify-complete", "Version": self.version, "MaxEntries": self.max}]}

    def modify_managed_prefix_list(self, PrefixListId, CurrentVersion, AddEntries=(), RemoveEntries=()):
        assert CurrentVersion == self.version
        self.calls.append(([e["Cidr"] for e in AddEntries], [e["Cidr"] for e in RemoveEntries]))
        for e in RemoveEntries:
            del self.entries[e["Cidr"]]
        for e in AddEntries:
            assert e["Cidr"] not in self.entries, "AWS rejects adding an entry that exists"
            self.entries[e["Cidr"]] = e["Description"]
        self.version += 1


def event(route, claims=None, path_id=None, query=None, body=None, ip="93.184.216.34"):
    claims = claims if claims is not None else {"username": "sam", "cognito:groups": "[admins]"}
    return {"routeKey": route, "pathParameters": {"id": path_id} if path_id else None,
            "queryStringParameters": query, "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"jwt": {"claims": claims}}, "http": {"sourceIp": ip}}}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.table = FakeTable([JOB, OLDER, BAD, WEB])
        app.table = self.table
        app.s3 = FakeS3()
        app.cognito = FakeCognito({"sam"})
        app.ec2 = self.ec2 = FakeEc2({
            "198.51.100.1/32": "u=old;exp=2000-01-01T00:00:00Z",      # expired
            "198.51.100.2/32": "u=friend;exp=2999-01-01T00:00:00Z",   # someone else, still good
            "198.51.100.3/32": "Samuel added by hand",               # no expiry: never touched
        })
        app._user_cache.clear()

    def call(self, *a, **k):
        res = app.lambda_handler(event(*a, **k), None)
        return res["statusCode"], json.loads(res["body"])

    # --- who may call ---
    def test_non_admin_refused(self):
        code, body = self.call("GET /jobs", claims={"username": "up", "cognito:groups": "[uploaders]"})
        self.assertEqual(code, 403)

    def test_admin_without_mfa_refused(self):
        code, body = self.call("GET /jobs", claims={"username": "newadmin", "cognito:groups": "[admins]"})
        self.assertEqual(code, 403)
        self.assertIn("authenticator", body["message"])

    def test_me_works_for_anyone_signed_in(self):
        code, body = self.call("GET /me", claims={"username": "up", "cognito:groups": "[uploaders]"})
        self.assertEqual(code, 200)
        self.assertEqual((body["isAdmin"], body["mfa"]), (False, False))

    def test_groups_claim_with_several_groups(self):
        self.assertEqual(app.groups_of({"cognito:groups": "[admins uploaders]"}), ["admins", "uploaders"])

    # --- list / get ---
    def test_list_new_newest_first_with_thumbnail(self):
        code, body = self.call("GET /jobs", query={"status": "new"})
        self.assertEqual(code, 200)
        self.assertEqual([j["name"] for j in body["jobs"]], ["Cube", "Web upload", "Older"][:3])
        self.assertIn("thumbnails/aaaa/plate1.png", body["jobs"][0]["thumbnailUrl"])
        self.assertNotIn("s3Key", body["jobs"][0])

    def test_list_bad_status(self):
        self.assertEqual(self.call("GET /jobs", query={"status": "nope"})[0], 400)

    def test_get_job_and_moves(self):
        code, body = self.call("GET /jobs/{id}", path_id=JOB["jobId"])
        self.assertEqual(code, 200)
        self.assertEqual(body["moves"], ["approved", "rejected"])

    def test_get_bad_id(self):
        self.assertEqual(self.call("GET /jobs/{id}", path_id="../etc")[0], 404)

    # --- status changes ---
    def test_approve(self):
        code, body = self.call("POST /jobs/{id}/status", path_id=JOB["jobId"],
                               body={"status": "approved", "from": "new"})
        self.assertEqual((code, body["status"]), (200, "approved"))
        self.assertEqual(self.table.updates[0]["by"], "sam")

    def test_disallowed_move(self):
        code, _ = self.call("POST /jobs/{id}/status", path_id=JOB["jobId"], body={"status": "done"})
        self.assertEqual(code, 400)

    def test_stale_from_is_conflict(self):
        code, _ = self.call("POST /jobs/{id}/status", path_id=JOB["jobId"],
                            body={"status": "rejected", "from": "approved"})
        self.assertEqual(code, 409)

    def test_invalid_is_final(self):
        code, _ = self.call("POST /jobs/{id}/status", path_id=BAD["jobId"], body={"status": "new"})
        self.assertEqual(code, 400)

    # --- download ---
    def test_download_link(self):
        code, body = self.call("POST /jobs/{id}/download", path_id=JOB["jobId"])
        self.assertEqual(code, 200)
        self.assertIn("approved/x-Cube.gcode.3mf", body["url"])
        self.assertEqual(body["expiresIn"], 300)

    def test_no_download_for_invalid(self):
        self.assertEqual(self.call("POST /jobs/{id}/download", path_id=BAD["jobId"])[0], 400)

    # --- web uploads (stage 8) ---
    UPLOADER = {"username": "up", "cognito:groups": "[uploaders]"}

    def test_upload_form_for_uploader(self):
        code, body = self.call("POST /uploads", claims=self.UPLOADER,
                               body={"filename": "C:\\x\\My Part (v2).gcode.3mf", "size": 1234})
        self.assertEqual(code, 200)
        self.assertTrue(body["key"].startswith("incoming/web/"))
        self.assertTrue(body["key"].endswith("-My Part _v2_.gcode.3mf"))
        post = app.s3.posts[0]
        self.assertEqual(post["Fields"]["x-amz-meta-uploaded-by"], "up%40example.com")
        self.assertEqual(post["Fields"]["x-amz-meta-uploader-id"], "up")
        self.assertIn(["content-length-range", 1, app.MAX_UPLOAD], post["Conditions"])
        self.assertIn({"x-amz-meta-source": "web"}, post["Conditions"])

    def test_upload_refused_without_group(self):
        code, _ = self.call("POST /uploads", claims={"username": "x", "cognito:groups": ""},
                            body={"filename": "a.gcode.3mf", "size": 10})
        self.assertEqual(code, 403)

    def test_upload_wrong_type_or_size(self):
        self.assertEqual(self.call("POST /uploads", claims=self.UPLOADER,
                                   body={"filename": "a.stl", "size": 10})[0], 400)
        self.assertEqual(self.call("POST /uploads", claims=self.UPLOADER,
                                   body={"filename": "a.gcode.3mf", "size": app.MAX_UPLOAD + 1})[0], 400)

    def test_my_uploads_only_mine(self):
        code, body = self.call("GET /uploads", claims=self.UPLOADER)
        self.assertEqual(code, 200)
        self.assertEqual([j["name"] for j in body["jobs"]], ["Web upload"])

    # --- allow my network (stage 9.2) ---
    SENDER = {"username": "snd", "cognito:groups": "[uploaders senders]"}

    def test_network_needs_sender_group(self):
        self.assertEqual(self.call("GET /network", claims=self.UPLOADER)[0], 403)
        self.assertEqual(self.call("POST /network", claims=self.UPLOADER)[0], 403)
        self.assertEqual(self.ec2.calls, [])

    def test_allow_adds_my_ip_and_drops_expired(self):
        code, body = self.call("POST /network", claims=self.SENDER)
        self.assertEqual(code, 200)
        self.assertTrue(body["allowed"])
        self.assertTrue(self.ec2.entries["93.184.216.34/32"].startswith("u=snd;exp="))
        self.assertNotIn("198.51.100.1/32", self.ec2.entries)      # expired one cleaned up
        self.assertIn("198.51.100.2/32", self.ec2.entries)         # others kept
        self.assertIn("198.51.100.3/32", self.ec2.entries)
        code, body = self.call("GET /network", claims=self.SENDER)
        self.assertEqual((body["ip"], body["allowed"], body["mine"]["ip"]), ("93.184.216.34", True, "93.184.216.34"))

    def test_new_network_replaces_my_old_one(self):
        self.call("POST /network", claims=self.SENDER)
        self.call("POST /network", claims=self.SENDER, ip="93.184.216.99")
        self.assertIn("93.184.216.99/32", self.ec2.entries)
        self.assertNotIn("93.184.216.34/32", self.ec2.entries)

    def test_renew_moves_expiry(self):
        self.ec2.entries["93.184.216.34/32"] = "u=snd;exp=2000-02-01T00:00:00Z"
        code, body = self.call("POST /network", claims=self.SENDER)
        self.assertEqual(code, 200)
        self.assertNotIn("2000-02-01", self.ec2.entries["93.184.216.34/32"])

    def test_ip_comes_from_connection_not_body(self):
        self.call("POST /network", claims=self.SENDER, body={"ip": "8.8.8.8"})
        self.assertNotIn("8.8.8.8/32", self.ec2.entries)

    def test_private_or_ipv6_refused(self):
        for ip in ("10.0.0.5", "2001:db8::1", "100.72.254.75", ""):
            self.assertEqual(self.call("POST /network", claims=self.SENDER, ip=ip)[0], 400, ip)

    def test_list_full(self):
        self.ec2.max = 3
        del self.ec2.entries["198.51.100.1/32"]
        self.ec2.entries["198.51.100.4/32"] = "u=x;exp=2999-01-01T00:00:00Z"
        self.assertEqual(self.call("POST /network", claims=self.SENDER)[0], 409)

    def test_daily_cleanup(self):
        res = app.lambda_handler({"source": "aws.events", "detail-type": "Scheduled Event"}, None)
        self.assertEqual(res, {"removed": ["198.51.100.1/32"]})
        self.assertEqual(set(self.ec2.entries), {"198.51.100.2/32", "198.51.100.3/32"})

    def test_unknown_route(self):
        self.assertEqual(self.call("DELETE /jobs/{id}", path_id=JOB["jobId"])[0], 404)


if __name__ == "__main__":
    unittest.main()
