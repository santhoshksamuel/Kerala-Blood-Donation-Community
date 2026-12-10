"""scripts/delete_centres.py: lists by default, deletes only after typing the environment name."""
from __future__ import annotations

import importlib.util
import io
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "delete_centres.py"
spec = importlib.util.spec_from_file_location("delete_centres", SCRIPT)
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)


class FakeClient:
    def __init__(self, ids):
        self.ids = list(ids)
        self.deleted = []

    def scan(self, **kwargs):
        half = len(self.ids) // 2
        if "ExclusiveStartKey" in kwargs:
            return {"Items": [{"centre_id": {"S": i}} for i in self.ids[half:]]}
        return {"Items": [{"centre_id": {"S": i}} for i in self.ids[:half]],
                "LastEvaluatedKey": {"centre_id": {"S": "x"}}}

    def batch_write_item(self, RequestItems):
        for table, requests in RequestItems.items():
            assert len(requests) <= 25
            self.deleted += [r["DeleteRequest"]["Key"]["centre_id"]["S"] for r in requests]
        return {"UnprocessedItems": {}}


IDS = [f"ksacs-2020-{n:03d}" for n in range(1, 61)] + ["manual-1", "manual-2"]


class DeleteCentresTests(unittest.TestCase):
    def run_script(self, answer="dev", **kwargs):
        client = FakeClient(IDS)
        out = io.StringIO()
        code = dc.run("dev", client=client, prompt=lambda _: answer, out=out, **kwargs)
        return code, client, out.getvalue()

    def test_default_lists_and_deletes_nothing(self):
        code, client, text = self.run_script(delete=False, everything=False)
        self.assertEqual(code, 0)
        self.assertEqual(client.deleted, [])
        self.assertIn("60 imported centres", text)

    def test_delete_removes_only_imported_centres(self):
        code, client, _ = self.run_script(delete=True, everything=False)
        self.assertEqual(code, 0)
        self.assertEqual(len(client.deleted), 60)
        self.assertNotIn("manual-1", client.deleted)

    def test_all_flag_removes_every_centre(self):
        _, client, _ = self.run_script(delete=True, everything=True)
        self.assertEqual(len(client.deleted), 62)

    def test_wrong_confirmation_deletes_nothing(self):
        code, client, text = self.run_script(answer="yes", delete=True, everything=False)
        self.assertEqual(code, 3)
        self.assertEqual(client.deleted, [])
        self.assertIn("Cancelled", text)


if __name__ == "__main__":
    unittest.main()
