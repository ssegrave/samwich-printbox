"""Validator tests. Run from the repo root:  py -m unittest discover -s services/validator/tests -v

Builds small synthetic sliced 3MF files (same layout as real Bambu Studio / OrcaSlicer
exports: Metadata/slice_info.config, plate_N.gcode, plate_N.png, project_settings.config)
and fakes S3/DynamoDB for the handler, so no AWS access is needed.
"""
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "watcher")]

import validate  # noqa: E402

SLICE_INFO = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <header><header_item key="X-BBL-Client-Version" value="02.09.01.70"/></header>
  <plate>
    <metadata key="index" value="1"/>
    <metadata key="prediction" value="3720"/>
    <metadata key="weight" value="12.5"/>
    <metadata key="nozzle_diameters" value="{nozzle}"/>
    <filament id="1" type="PLA" color="#FFFFFF" used_g="12.5" used_m="4.1"/>
  </plate>
</config>"""


def make_3mf(path, printer="Bambu Lab P1S", nozzle="0.4", sliced=True, gcode=True, extra=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model",
                   '<model><metadata name="Application">BambuStudio-02.09.01.70</metadata>'
                   '<metadata name="Title">Test cube</metadata><resources/></model>')
        z.writestr("Metadata/project_settings.config", json.dumps({"printer_model": printer}))
        if sliced:
            z.writestr("Metadata/slice_info.config", SLICE_INFO.format(nozzle=nozzle))
        if gcode:
            z.writestr("Metadata/plate_1.gcode", "G28\nM104 S210\n")
        z.writestr("Metadata/plate_1.png", b"\x89PNG fake")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return path if isinstance(path, io.BytesIO) else Path(path)


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_checks(self, **kw):
        info, checks = validate.check_file(make_3mf(self.dir / "job.gcode.3mf", **kw))
        return info, checks, {c["name"]: c["ok"] for c in checks}

    def test_good_p1s_passes(self):
        info, checks, _ = self.run_checks()
        self.assertTrue(validate.passed(checks), validate.reasons(checks))
        self.assertEqual(info["printer_model"], "Bambu Lab P1S")
        self.assertEqual(info["total_print_time_s"], 3720)

    def test_h3c_two_nozzles_pass(self):
        _, checks, _ = self.run_checks(printer="Bambu Lab H3C", nozzle="0.4 0.4")
        self.assertTrue(validate.passed(checks), validate.reasons(checks))

    def test_wrong_printer_rejected(self):
        _, checks, by = self.run_checks(printer="Bambu Lab X1C")
        self.assertFalse(by["printer"])
        self.assertIn("X1C", " ".join(validate.reasons(checks)))

    def test_wrong_nozzle_rejected(self):
        _, _, by = self.run_checks(nozzle="1.0")
        self.assertFalse(by["nozzle"])

    def test_unsliced_project_rejected(self):
        info, checks, by = self.run_checks(sliced=False)
        self.assertIsNone(info)
        self.assertFalse(by["sliced"])
        self.assertIn("Export plate sliced file", " ".join(validate.reasons(checks)))

    def test_no_gcode_rejected(self):
        _, _, by = self.run_checks(gcode=False)
        self.assertFalse(by["sliced"])

    def test_path_traversal_rejected(self):
        _, _, by = self.run_checks(extra={"../../evil.sh": "x"})
        self.assertFalse(by["paths"])

    def test_absolute_path_rejected(self):
        _, _, by = self.run_checks(extra={"/etc/passwd": "x"})
        self.assertFalse(by["paths"])

    def test_not_a_zip_rejected(self):
        p = self.dir / "fake.gcode.3mf"
        p.write_bytes(b"this is not a zip file")
        _, checks = validate.check_file(p)
        self.assertEqual([c["name"] for c in checks if not c["ok"]], ["zip"])

    def test_zip_bomb_rejected(self):
        old = validate.MAX_UNCOMPRESSED_BYTES
        validate.MAX_UNCOMPRESSED_BYTES = 1024 * 1024  # 1 MB for the test
        try:
            _, _, by = self.run_checks(extra={"Metadata/big.bin": b"\0" * (2 * 1024 * 1024)})
            self.assertFalse(by["uncompressed"])
        finally:
            validate.MAX_UNCOMPRESSED_BYTES = old

    def test_too_many_entries_rejected(self):
        old = validate.MAX_ENTRIES
        validate.MAX_ENTRIES = 10
        try:
            _, _, by = self.run_checks(extra={f"Metadata/x{i}.txt": "x" for i in range(20)})
            self.assertFalse(by["entries"])
        finally:
            validate.MAX_ENTRIES = old


# ------------------------------------------------------------ handler with fakes ----

class FakeClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3:
    def __init__(self):
        self.objects = {}  # key -> (bytes, metadata)

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeClientError("403")  # what real S3 returns without s3:ListBucket
        data, meta = self.objects[Key]
        return {"ContentLength": len(data), "Metadata": dict(meta)}

    def download_file(self, Bucket, Key, Filename):
        Path(Filename).write_bytes(self.objects[Key][0])

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[Key] = (Body, {})

    def copy_object(self, Bucket, Key, CopySource, MetadataDirective):
        self.objects[Key] = self.objects[CopySource["Key"]]

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


class FakeTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item, ConditionExpression=None):
        if Item["jobId"] in self.items:
            raise FakeClientError("ConditionalCheckFailedException")
        self.items[Item["jobId"]] = Item


def load_handler():
    """Import handler.py with boto3/botocore replaced by stubs."""
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda *a, **k: None
    boto3.resource = lambda *a, **k: types.SimpleNamespace(Table=lambda name: None)
    botocore = types.ModuleType("botocore")
    exceptions = types.ModuleType("botocore.exceptions")
    exceptions.ClientError = FakeClientError
    sys.modules.update({"boto3": boto3, "botocore": botocore, "botocore.exceptions": exceptions})
    os.environ.setdefault("JOBS_TABLE", "test-jobs")
    sys.modules.pop("handler", None)
    import handler
    return handler


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.handler = load_handler()
        self.s3, self.table = FakeS3(), FakeTable()
        self.handler.s3, self.handler.table = self.s3, self.table
        self.tmp = tempfile.TemporaryDirectory()
        self.handler.TMP_DIR = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put_incoming(self, key, **kw):
        buf = io.BytesIO()
        make_3mf(buf, **kw)
        meta = {"source": "bambuddy-vp", "uploaded-by": "admin", "original-filename": "Cube.gcode.3mf",
                "bambuddy-file-id": "2"}
        self.s3.objects[key] = (buf.getvalue(), meta)

    def event(self, key):
        return {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": key.replace(" ", "+")}}}]}

    def test_good_file_approved(self):
        key = "incoming/20261215145836-bb2-Cube.gcode.3mf"
        self.put_incoming(key)
        out = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.assertEqual(out["status"], "new")
        self.assertNotIn(key, self.s3.objects)
        self.assertIn("approved/20261215145836-bb2-Cube.gcode.3mf", self.s3.objects)
        item = self.table.items[out["jobId"]]
        self.assertEqual(item["sender"], "admin")
        self.assertEqual(item["printerModel"], "Bambu Lab P1S")
        self.assertEqual(item["thumbnails"], [f"thumbnails/{out['jobId']}/plate1.png"])

    def test_bad_file_rejected_with_reason(self):
        key = "incoming/x-bb3-Other.gcode.3mf"
        self.put_incoming(key, printer="Bambu Lab X1C")
        out = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.assertEqual(out["status"], "invalid")
        self.assertIn("rejected/x-bb3-Other.gcode.3mf", self.s3.objects)
        self.assertTrue(self.table.items[out["jobId"]]["reasons"])

    def test_resend_same_key_keeps_item(self):
        key = "incoming/a-bb4-Cube.gcode.3mf"
        self.put_incoming(key)
        first = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.table.items[first["jobId"]]["status"] = "done"  # Samuel changed it meanwhile
        self.put_incoming(key)  # bridge re-put after a failed Bambuddy delete
        second = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.assertEqual(second["result"], "exists")
        self.assertEqual(self.table.items[first["jobId"]]["status"], "done")
        self.assertNotIn(key, self.s3.objects)

    def test_duplicate_event_after_move_is_noop(self):
        key = "incoming/b-bb5-Cube.gcode.3mf"
        self.put_incoming(key)
        self.handler.lambda_handler(self.event(key), None)
        again = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.assertEqual(again["result"], "gone")

    def test_key_with_spaces_decoded(self):
        key = "incoming/c-bb6-My Cube.gcode.3mf"
        self.put_incoming(key)
        out = self.handler.lambda_handler(self.event(key), None)["results"][0]
        self.assertEqual(out["dest"], "approved/c-bb6-My Cube.gcode.3mf")

    def test_non_incoming_keys_ignored(self):
        self.assertEqual(self.handler.lambda_handler(self.event("approved/x.3mf"), None), {"results": []})


if __name__ == "__main__":
    unittest.main()
