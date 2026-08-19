import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, "src")

from api_error_playbook import analyse_error, analyse_records, classify, load_records, main, render_markdown


class ApiErrorPlaybookTests(unittest.TestCase):
    def test_classifies_rate_limit_as_retryable(self):
        self.assertEqual(classify(429)["group"], "rate_limit")
        self.assertTrue(classify(429)["retryable"])

    def test_classifies_server_failure_as_retryable(self):
        self.assertEqual(classify(503)["group"], "server")
        self.assertTrue(classify(503)["retryable"])

    def test_rejects_invalid_status(self):
        with self.assertRaisesRegex(ValueError, "status"):
            classify("not-a-status")

    def test_adds_request_id_to_diagnostic_checklist(self):
        item = analyse_error({"status": 401, "method": "get", "endpoint": "/v1/profile", "requestId": "req-42"})
        self.assertEqual(item["method"], "GET")
        self.assertEqual(item["request_id"], "req-42")
        self.assertTrue(any("request ID" in step for step in item["checklist"]))

    def test_summarises_groups_and_renders_markdown(self):
        report = analyse_records([{"status": 429, "endpoint": "/v1/orders"}, {"status": 422, "endpoint": "/v1/orders"}])
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["by_group"], {"rate_limit": 1, "validation": 1})
        self.assertIn("План диагностики", render_markdown(report))

    def test_loads_object_with_errors_and_cli_writes_json_report(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "errors.json"
            output = Path(directory) / "report.json"
            source.write_text(json.dumps({"errors": [{"status": 404, "endpoint": "/v1/missing"}]}), encoding="utf-8")
            self.assertEqual(load_records(source)[0]["status"], 404)
            self.assertEqual(main([str(source), "--format", "json", "--output", str(output)]), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["items"][0]["group"], "resource")

    def test_cli_returns_error_code_for_invalid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.json"
            source.write_text("{", encoding="utf-8")
            self.assertEqual(main([str(source)]), 2)


if __name__ == "__main__":
    unittest.main()
