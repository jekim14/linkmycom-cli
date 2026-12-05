# CLI 0.8.2 의 리눅스 화면공유 앱 지원(최신 판 판정, 원격 업데이트 시작, 상태 읽기)을 확인한다.
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import linkmycom  # noqa: E402


def rel(tag: str, *assets: str) -> dict:
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": [{"name": a} for a in assets]}


class LinuxLatestTests(unittest.TestCase):
    def test_linux_latest_needs_a_linux_tarball(self):
        rels = [
            rel("native-v0.10.1", "linkmycom-native-0.10.1-windows-x64.zip"),
            rel("native-v0.10.0", "linkmycom-native-0.10.0-windows-x64.zip", "linkmycom-native-0.10.0-linux-arm64.tar.gz"),
            rel("native-v0.6.0", "linkmycom-native-0.6.0-macos-arm64.zip"),
        ]
        latest = linkmycom.latest_components(rels)
        self.assertEqual(latest["native"], "0.10.1")
        self.assertEqual(linkmycom.latest_for(latest, "native", "linux"), "0.10.0")
        self.assertEqual(linkmycom.latest_for(latest, "native", "macOS"), "0.6.0")
        self.assertEqual(linkmycom.latest_for(latest, "native", "windows"), "0.10.1")
        # 리눅스 묶음이 없는 목록이면 리눅스는 받을 판이 없다(낡음으로 잡지 않는다).
        self.assertEqual(linkmycom.latest_for(linkmycom.latest_components(rels[:1]), "native", "linux"), "")


class LinuxUpdateCommandTests(unittest.TestCase):
    def test_linux_update_starts_the_systemd_unit_without_blocking(self):
        cmd = linkmycom.component_update_command("native", "linux")
        self.assertIn("systemctl start --no-block linkmycom-native-update.service", cmd)
        self.assertNotIn("sudo", cmd)  # 비밀번호를 물을 수 없다. polkit 규칙이 시작만 허용한다.
        self.assertNotIn("Update-Native-Mac.sh", cmd)

    @unittest.skipUnless(shutil.which("bash") and sys.platform != "win32", "POSIX 셸에서만 문법을 확인한다")
    def test_linux_commands_are_valid_shell(self):
        for cmd in (linkmycom.component_update_command("native", "linux"),
                    linkmycom.update_state_read_command("native", "linux")):
            self.assertEqual(subprocess.run(["bash", "-n", "-c", cmd]).returncode, 0, cmd)

    def test_linux_results_are_reported(self):
        ok, msg = linkmycom.component_update_result("native", 0, "LMCUPD|started|systemd linkmycom-native-update.service\n", "")
        self.assertTrue(ok)
        ok, msg = linkmycom.component_update_result("native", 0, "LMCUPD|denied-linux|Interactive authentication required.\n", "")
        self.assertFalse(ok)
        self.assertIn("Interactive authentication required", msg)
        self.assertNotIn("예약 작업", msg)

    def test_linux_state_is_read_from_var_lib(self):
        cmd = linkmycom.update_state_read_command("native", "linux")
        self.assertIn("/var/lib/linkmycom/update-state.json", cmd)
        state = linkmycom.parse_state_line('LMCSTATE|{"schema":1,"checked":"2026-12-03T10:00:00Z","lastResult":"ok"} \n')
        self.assertEqual(state["result"], "ok")


class DoctorScriptLinuxTests(unittest.TestCase):
    def test_doctor_reads_the_linux_native_version(self):
        self.assertIn("/usr/share/linkmycom/native-release.json", linkmycom.DOCTOR_PY)
        self.assertIn("linkmycom-native-update.timer", linkmycom.DOCTOR_PY)
        compile(linkmycom.DOCTOR_PY, "doctor", "exec")


if __name__ == "__main__":
    unittest.main()
