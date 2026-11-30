import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from storyforge.telemetry import increment, run_session, stage, submit_with_context


class TelemetryTests(unittest.TestCase):
    def test_thread_counters_are_not_lost(self):
        with tempfile.TemporaryDirectory() as directory, patch("sys.stderr", io.StringIO()):
            with run_session(Path(directory), "test") as report:
                with ThreadPoolExecutor(4) as pool:
                    jobs = [submit_with_context(pool, increment, "model_attempts") for _ in range(100)]
                    [job.result() for job in jobs]
            self.assertEqual(report["counters"]["model_attempts"], 100)
            self.assertEqual(report["status"], "success")
            self.assertTrue((Path(directory) / "debug/run_metrics.json").is_file())

    def test_failure_is_recorded_without_exception_payload(self):
        with tempfile.TemporaryDirectory() as directory, patch("sys.stderr", io.StringIO()):
            with self.assertRaises(RuntimeError):
                with run_session(Path(directory), "test"):
                    with stage("model"):
                        raise RuntimeError("sensitive_request_payload")
            root = Path(directory)
            report = json.loads((root / "debug/run_metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["error_type"], "RuntimeError")
            self.assertEqual(report["stages"][0]["status"], "failed")
            log = (root / "debug/analysis.log").read_text(encoding="utf-8")
            self.assertNotIn("sensitive_request_payload", log)
            self.assertNotIn("sensitive_request_payload", json.dumps(report))
            increment("outside_context")
            self.assertNotIn("outside_context", report["counters"])

    def test_simultaneous_runs_remain_isolated(self):
        with tempfile.TemporaryDirectory() as directory, patch("sys.stderr", io.StringIO()):
            def run(index):
                with run_session(Path(directory) / str(index), "test") as report:
                    increment("model_attempts", index)
                return report
            with ThreadPoolExecutor(2) as pool:
                reports = list(pool.map(run, (2, 7)))
            self.assertEqual([r["counters"]["model_attempts"] for r in reports], [2, 7])
            self.assertNotEqual(reports[0]["run_id"], reports[1]["run_id"])

    def test_stage_records_success_and_failure(self):
        with tempfile.TemporaryDirectory() as directory, patch("sys.stderr", io.StringIO()):
            with run_session(Path(directory), "test") as report:
                with stage("ok"):
                    increment("frames_sampled", 2)
            self.assertEqual(report["stages"][0]["name"], "ok")
            self.assertEqual(report["stages"][0]["status"], "success")
            self.assertEqual(report["counters"]["frames_sampled"], 2)


if __name__ == "__main__":
    unittest.main()