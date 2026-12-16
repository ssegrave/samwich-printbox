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

    def query(self, IndexName, KeyConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues,
              ScanIndexForward, Limit):
        status = ExpressionAttributeValues[":s"]
        rows = sorted((i for i in self.items.values() if i["status"] == status),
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
    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://bucket.s3.us-east-1.amazonaws.com/{Params['Key']}?expires={ExpiresIn}"


class FakeCognito:
    def __init__(self, mfa_users):
        self.mfa_users = set(mfa_users)

    def admin_get_user(self, UserPoolId, Username):
        return {"UserMFASettingList": ["SOFTWARE_TOKEN_MFA"]} if Username in self.mfa_users else {}


JOB = {"jobId": "a" * 20, "status": "new", "createdAt": "2026-12-16T10:00:00+00:00", "name": "Cube",
       "s3Key": "approved/x-Cube.gcode.3mf", "originalFilename": "Cube.gcode.3mf",
       "thumbnails": ["thumbnails/aaaa/plate1.png"], "printerModel": "Bambu Lab P1S"}
OLDER = dict(JOB, jobId="b" * 20, createdAt="2026-12-15T10:00:00+00:00", name="Older")
BAD = dict(JOB, jobId="c" * 20, status="invalid", s3Key="rejected/x-Bad.3mf", thumbnails=[])


def event(route, claims=None, path_id=None, query=None, body=None):
    claims = claims if claims is not None else {"username": "sam", "cognito:groups": "[admins]"}
    return {"routeKey": route, "pathParameters": {"id": path_id} if path_id else None,
            "queryStringParameters": query, "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"jwt": {"claims": claims}}}}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.table = FakeTable([JOB, OLDER, BAD])
        app.table = self.table
        app.s3 = FakeS3()
        app.cognito = FakeCognito({"sam"})
        app._mfa_cache.clear()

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
        self.assertEqual([j["name"] for j in body["jobs"]], ["Cube", "Older"])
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

    def test_unknown_route(self):
        self.assertEqual(self.call("DELETE /jobs/{id}", path_id=JOB["jobId"])[0], 404)


if __name__ == "__main__":
    unittest.main()
