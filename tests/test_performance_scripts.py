import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / "scripts" / "performance-control.sh"
REQUEST = ROOT / "scripts" / "performance-control-request.sh"


def executable(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
    path.chmod(0o755)


class PerformanceShellTests(unittest.TestCase):
    def test_scripts_have_real_bash_parameter_expansion(self):
        for path in (CONTROL, REQUEST):
            self.assertNotIn(r"\${", path.read_text(), str(path))

    def test_silent_mode_schedules_exact_delay_then_stops_latency_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "calls.log"
            systemctl = root / "systemctl"
            systemd_run = root / "systemd-run"
            executable(systemctl, "printf 'systemctl'; printf ' <%s>' \"$@\"; echo >> \"$CALL_LOG\"\n")
            executable(systemd_run, "printf 'systemd-run'; printf ' <%s>' \"$@\"; echo >> \"$CALL_LOG\"\n")
            source = CONTROL.read_text().replace("/usr/bin/systemctl", str(systemctl)).replace("/usr/bin/systemd-run", str(systemd_run))
            script = root / "control.sh"
            script.write_text(source)
            result = subprocess.run(["bash", str(script), "silent", "10800"], env={**os.environ, "CALL_LOG": str(log)}, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text()
            self.assertIn("systemd-run <", calls)
            self.assertIn("--on-active=10800s", calls)
            self.assertIn("adsb-cpu-latency-restore", calls)
            self.assertIn("systemctl <stop> <adsb-cpu-latency.service>", calls)

    def test_invalid_silent_delay_is_rejected_before_system_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "calls.log"
            systemctl = root / "systemctl"
            systemd_run = root / "systemd-run"
            executable(systemctl, "echo called >> \"$CALL_LOG\"\n")
            executable(systemd_run, "echo called >> \"$CALL_LOG\"\n")
            script = root / "control.sh"
            script.write_text(CONTROL.read_text().replace("/usr/bin/systemctl", str(systemctl)).replace("/usr/bin/systemd-run", str(systemd_run)))
            result = subprocess.run(["bash", str(script), "silent", "0"], env={**os.environ, "CALL_LOG": str(log)}, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(log.exists())

    def test_maximum_mode_cancels_timer_and_starts_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "calls.log"
            systemctl = root / "systemctl"
            executable(systemctl, "printf 'systemctl'; printf ' <%s>' \"$@\"; echo >> \"$CALL_LOG\"\n")
            script = root / "control.sh"
            script.write_text(CONTROL.read_text().replace("/usr/bin/systemctl", str(systemctl)))
            result = subprocess.run(["bash", str(script), "maximum"], env={**os.environ, "CALL_LOG": str(log)}, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text()
            self.assertIn("systemctl <stop> <adsb-cpu-latency-restore.timer>", calls)
            self.assertIn("systemctl <start> <adsb-cpu-latency.service>", calls)

    def _request_script(self, root: Path, controller: Path, result: Path) -> Path:
        source = REQUEST.read_text()
        source = source.replace("/run/airspace-performance-control/result.json", str(result))
        source = source.replace("/usr/local/sbin/airspace-performance-control", str(controller))
        script = root / "request.sh"
        script.write_text(source)
        return script

    def test_request_helper_reads_request_and_writes_matching_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            controller = root / "controller"
            executable(controller, "printf '%s\\n' \"$@\" > \"$CONTROL_LOG\"\n")
            request = root / "request"
            request.write_text("silent\n10800\n" + "a" * 32 + "\n")
            result = root / "result.json"
            script = self._request_script(root, controller, result)
            completed = subprocess.run(["bash", str(script), str(request)], env={**os.environ, "CONTROL_LOG": str(root / "control.log")}, text=True, capture_output=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual((root / "control.log").read_text().splitlines(), ["silent", "10800"])
            payload = json.loads(result.read_text())
            self.assertEqual(payload, {"request_id": "a" * 32, "ok": True})

    def test_request_helper_rejects_invalid_request_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            controller = root / "controller"
            executable(controller, "exit 0\n")
            request = root / "request"
            request.write_text("silent\n10800\nnot-a-valid-id\n")
            result = root / "result.json"
            script = self._request_script(root, controller, result)
            completed = subprocess.run(["bash", str(script), str(request)], text=True, capture_output=True)
            self.assertEqual(completed.returncode, 2)
            self.assertFalse(result.exists())

    def test_request_helper_reports_controller_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            controller = root / "controller"
            executable(controller, "echo 'controlled failure' >&2\nexit 1\n")
            request = root / "request"
            request.write_text("maximum\n0\n" + "b" * 32 + "\n")
            result = root / "result.json"
            script = self._request_script(root, controller, result)
            completed = subprocess.run(["bash", str(script), str(request)], text=True, capture_output=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(result.read_text())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["request_id"], "b" * 32)
            self.assertIn("controlled failure", payload["error"])


if __name__ == "__main__":
    unittest.main()
