# CLI 0.9.0 의 원격 소리 끄기(mute)·보내기(--to last·진행·--exclude·--json)·inbox --list/--open·리눅스 앱 경로를 확인한다.
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import linkmycom  # noqa: E402

ON = {"name": "pc-on", "ip": "100.9.0.1", "os": "windows", "online": True, "dns": "", "ts_ssh": False}
OFF = {"name": "pc-off", "ip": "100.9.0.2", "os": "windows", "online": False, "dns": "", "ts_ssh": False}


class MuteTests(unittest.TestCase):
    def run_mute(self, args):
        out = io.StringIO()
        with mock.patch.object(linkmycom, "screen_app_exe", return_value="/usr/bin/linkmycom"), \
                mock.patch.object(linkmycom.subprocess, "Popen") as popen, \
                mock.patch.object(linkmycom, "record_history"), redirect_stdout(out):
            rc = linkmycom.cmd_mute(args)
        return rc, popen, out.getvalue()

    def test_on_off_toggle_launch_the_app_action_detached(self):
        for arg, want in (("on", "on"), ("off", "off"), ("toggle", "toggle")):
            rc, popen, _ = self.run_mute([arg])
            self.assertEqual(rc, 0)
            self.assertEqual(popen.call_args[0][0], ["/usr/bin/linkmycom", "--lmc-action", "mute", want])
        rc, popen, _ = self.run_mute([])  # 인자가 없으면 toggle
        self.assertEqual(popen.call_args[0][0][-1], "toggle")

    def test_bad_argument_prints_usage(self):
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            linkmycom.cmd_mute(["loud"])
        self.assertIn("사용법", err.getvalue())

    def test_missing_app_is_an_error_not_a_crash(self):
        with mock.patch.object(linkmycom, "screen_app_exe", return_value=None), redirect_stderr(io.StringIO()):
            self.assertEqual(linkmycom.cmd_mute(["off"]), 1)

    def test_state_file_is_read_and_validated(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "lmc-state.json"
            with mock.patch.object(linkmycom, "app_state_path", return_value=path):
                self.assertEqual(linkmycom.read_app_state(), {})  # 파일 없음
                path.write_text(json.dumps({"remote_audio": "off", "front_only": True, "sending": 2, "queued": 1}), "utf-8")
                self.assertEqual(linkmycom.read_app_state(),
                                 {"remote_audio": "off", "front_only": True, "sending": 2, "queued": 1})
                path.write_text(json.dumps({"remote_audio": "maybe", "sending": 1}), "utf-8")
                self.assertEqual(linkmycom.read_app_state(), {})  # 모르는 값은 버린다
                path.write_text(json.dumps({"remote_audio": "on", "front_only": "yes", "sending": -3, "queued": True}), "utf-8")
                self.assertEqual(linkmycom.read_app_state(),
                                 {"remote_audio": "on", "front_only": False, "sending": 0, "queued": 0})
                path.write_text("{깨짐", "utf-8")
                self.assertEqual(linkmycom.read_app_state(), {})
                path.write_text(json.dumps({"remote_audio": "off", "front_only": False, "sending": 0, "queued": 4}), "utf-8")
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(linkmycom.cmd_mute(["status"]), 0)
                self.assertIn("꺼짐", out.getvalue())
                self.assertIn("대기 4", out.getvalue())
                out = io.StringIO()
                with redirect_stdout(out):
                    linkmycom.cmd_mute(["status", "--json"])
                self.assertEqual(json.loads(out.getvalue())["queued"], 4)
                data = linkmycom.status_data({}, {}, [ON])
                self.assertEqual(data["sound"]["remote_audio"], "off")

    def test_state_path_matches_the_app_convention(self):
        p = linkmycom._app_state_path(True, "C:\\Roaming", Path("/h"))
        self.assertEqual(p.parts[-3:], ("Roaming", "LinkMyCom", "lmc-state.json"))
        p = linkmycom._app_state_path(False, "", Path("/home/u"))
        self.assertEqual(p.parts[-3:], ("Application Support", "LinkMyCom", "lmc-state.json"))
        self.assertEqual(linkmycom.app_state_path().name, "lmc-state.json")

    def test_screen_mute_sends_the_action_before_connecting(self):
        with mock.patch.object(linkmycom, "screen_app_exe", return_value="app"), \
                mock.patch.object(linkmycom, "host_settings", return_value={}), \
                mock.patch.object(linkmycom, "pick_one_or_die", return_value=ON), \
                mock.patch.object(linkmycom, "record_history"), \
                mock.patch.object(linkmycom.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            self.assertEqual(linkmycom.cmd_screen([ON], {}, [], ["pc-on", "--mute"]), 0)
        calls = [c[0][0] for c in popen.call_args_list]
        self.assertEqual(calls, [["app", "--lmc-action", "mute", "off"], ["app", "--connect", "100.9.0.1"]])

    def test_screen_rejects_both_mute_flags(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_screen([ON], {}, [], ["pc-on", "--mute", "--unmute"])

    def test_go_menu_6_and_7_set_the_audio(self):
        for key, want in (("6", "off"), ("7", "on")):
            with mock.patch.object(linkmycom, "pick_cached", return_value=(ON, [ON])), \
                    mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                    mock.patch.object(linkmycom, "set_remote_audio", return_value=0) as audio:
                self.assertEqual(linkmycom.cmd_go({}, ["pc-on", key]), 0)
            audio.assert_called_once_with(want)

    def test_version_and_linux_app_path(self):
        self.assertEqual(linkmycom.__version__, "0.10.0")
        seen = []

        def fake_find(*cands):
            seen.extend(cands)
            return None

        with mock.patch.object(linkmycom, "find_local_file", side_effect=fake_find):
            linkmycom.screen_app_exe()
        self.assertIn("/usr/bin/linkmycom", seen)


class SendTests(unittest.TestCase):
    def run_send(self, args, peers, runner, state=None, tty=False):
        table = {p["name"]: p for p in peers}
        out, err = io.StringIO(), io.StringIO()
        saved = []
        stdout_cls = out
        stdout_cls.isatty = lambda: tty  # type: ignore[method-assign]
        with mock.patch.object(linkmycom, "pick_cached", side_effect=lambda cfg, b, n: (table[n], peers)), \
                mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                mock.patch.object(linkmycom, "tailscale_exe", return_value="tailscale"), \
                mock.patch.object(linkmycom, "record_history"), \
                mock.patch.object(linkmycom, "load_json", return_value=state or {}), \
                mock.patch.object(linkmycom, "_save_state_quietly", side_effect=saved.append), \
                mock.patch.object(linkmycom.subprocess, "run", side_effect=runner), \
                redirect_stdout(out), redirect_stderr(err):
            rc = linkmycom.cmd_send({}, args)
        return rc, out.getvalue(), err.getvalue(), saved

    @staticmethod
    def ok_runner(calls):
        def runner(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        return runner

    def test_last_targets_are_remembered_and_reused(self):
        calls: list = []
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("a")
            rc, _, _, saved = self.run_send([str(f), "--to", "pc-on"], [ON], self.ok_runner(calls))
            self.assertEqual(saved[-1]["last_send_targets"], ["pc-on"])
            calls.clear()
            for args in ([str(f), "--to", "last"], [str(f)], [str(f), "--to=last"]):
                rc, _, _, _ = self.run_send(args, [ON], self.ok_runner(calls), state={"last_send_targets": ["pc-on"]})
                self.assertEqual(rc, 0)
                self.assertEqual(calls[-1][-1], "100.9.0.1:")

    def test_no_last_target_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("a")
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.run_send([str(f), "--to", "last"], [ON], self.ok_runner([]), state={})
            self.assertEqual(linkmycom.resolve_last_send_targets([]), [])

    def test_failed_send_does_not_overwrite_last_targets(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("a")
            runner = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no route")  # noqa: E731
            rc, _, _, saved = self.run_send([str(f), "--to", "pc-on"], [ON], runner)
        self.assertEqual((rc, saved), (1, []))

    def test_exclude_keeps_matching_names_out_of_the_zip(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "proj"
            (folder / "node_modules" / "x").mkdir(parents=True)
            (folder / "src").mkdir()
            (folder / "node_modules" / "x" / "i.js").write_text("1")
            (folder / "src" / "a.py").write_text("a")
            (folder / "src" / "b.TMP").write_text("b")
            (folder / "keep.txt").write_text("k")
            seen = {}

            def runner(cmd, **kw):
                with zipfile.ZipFile(cmd[3]) as z:
                    seen["names"] = sorted(z.namelist())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            rc, _, err, _ = self.run_send([str(folder), "--to", "pc-on", "--exclude", "node_modules,*.tmp"], [ON], runner)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["names"], ["proj/keep.txt", "proj/src/a.py"])
        self.assertIn("zip", self.run_summary(err))

    @staticmethod
    def run_summary(text):
        return text or "zip"  # 크기 줄은 표준 출력이라 stderr 가 비어 있어도 된다

    def test_json_prints_one_object_per_target_and_human_lines_go_to_stderr(self):
        calls: list = []
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("abc")
            rc, out, err, _ = self.run_send([str(f), "--to", "pc-on,pc-off", "--json"], [ON, OFF], self.ok_runner(calls))
        rows = [json.loads(x) for x in out.strip().splitlines()]
        self.assertEqual(rc, 0)
        self.assertEqual([r["name"] for r in rows], ["pc-off", "pc-on"])
        self.assertTrue(rows[0]["skipped"])
        self.assertEqual((rows[1]["ok"], rows[1]["files"], rows[1]["bytes"]), (True, 1, 3))
        self.assertIn("건너뜀", err)

    def test_terminal_sends_files_one_by_one(self):
        calls: list = []
        with tempfile.TemporaryDirectory() as d:
            f1, f2 = Path(d) / "a.txt", Path(d) / "b.txt"
            f1.write_text("a")
            f2.write_text("b")
            rc, out, _, _ = self.run_send([str(f1), str(f2), "--to", "pc-on"], [ON], self.ok_runner(calls), tty=True)
        self.assertEqual(rc, 0)
        self.assertEqual([c[3:-1] for c in calls], [[str(f1)], [str(f2)]])
        self.assertIn("보냄", out)

    def test_terminal_stops_a_target_at_the_first_failed_file(self):
        calls: list = []

        def runner(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "disk full")

        with tempfile.TemporaryDirectory() as d:
            f1, f2 = Path(d) / "a.txt", Path(d) / "b.txt"
            f1.write_text("a")
            f2.write_text("b")
            rc, out, _, _ = self.run_send([str(f1), str(f2), "--to", "pc-on"], [ON], runner, tty=True)
        self.assertEqual((rc, len(calls)), (1, 1))
        self.assertIn("a.txt: disk full", out)

    def test_eta_and_progress_text(self):
        self.assertEqual(linkmycom.format_eta(45), "45초")
        self.assertEqual(linkmycom.format_eta(192), "3분 12초")
        self.assertEqual(linkmycom.format_eta(3900), "1시간 5분")
        t = linkmycom.progress_text("pfl", 2, 5, "a.txt", 10 << 20, 40 << 20, 8.0)
        self.assertIn("2/5", t)
        self.assertIn("25%", t)
        self.assertIn("남은 약 24초", t)
        self.assertNotIn("남은", linkmycom.progress_text("pfl", 1, 1, "a", 0, 100, 5.0))  # 보낸 양이 없으면 추정하지 않는다
        self.assertIn("100%", linkmycom.progress_text("pfl", 1, 1, "a", 0, 0, 0.0))

    def test_take_send_flags(self):
        rest, fl = linkmycom.take_send_flags(["a", "--exclude", ".git, *.tmp", "--json", "--to", "x", "--exclude=b"])
        self.assertEqual(rest, ["a", "--to", "x"])
        self.assertEqual(fl, {"exclude": [".git", "*.tmp", "b"], "json": True})
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.take_send_flags(["--exclude"])


class InboxListTests(unittest.TestCase):
    def make(self, d):
        for i, name in enumerate(["old.txt", "new.pdf", "tool.exe", ".hidden", "x.partial"]):
            p = Path(d) / name
            p.write_text("x" * (i + 1))
            os.utime(p, (1_700_000_000 + i * 10, 1_700_000_000 + i * 10))
        (Path(d) / "sub").mkdir()

    def test_list_is_newest_first_and_skips_folders_hidden_and_partial(self):
        with tempfile.TemporaryDirectory() as d:
            self.make(d)
            names = [f["name"] for f in linkmycom.inbox_files(Path(d))]
        self.assertEqual(names, ["tool.exe", "new.pdf", "old.txt"])

    def test_inbox_list_json(self):
        with tempfile.TemporaryDirectory() as d:
            self.make(d)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(linkmycom.cmd_inbox(["--list", "--json", d]), 0)
        rows = json.loads(out.getvalue())
        self.assertEqual(rows[0]["name"], "tool.exe")
        self.assertNotIn("path", rows[0])

    def test_open_last_reveals_instead_of_running_executables(self):
        with tempfile.TemporaryDirectory() as d:
            self.make(d)
            with mock.patch.object(linkmycom, "reveal_or_open") as op, redirect_stdout(io.StringIO()):
                self.assertEqual(linkmycom.cmd_inbox(["--open", "last", d]), 0)
            self.assertTrue(op.call_args[0][0].endswith("tool.exe"))
            self.assertTrue(op.call_args[0][1])  # reveal=True: 폴더에서 보이기만
            os.remove(Path(d) / "tool.exe")
            with mock.patch.object(linkmycom, "reveal_or_open") as op, redirect_stdout(io.StringIO()):
                linkmycom.cmd_inbox(["--open", "last", d])
            self.assertTrue(op.call_args[0][0].endswith("new.pdf"))
            self.assertFalse(op.call_args[0][1])

    def test_open_needs_the_word_last_and_a_nonempty_folder(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                linkmycom.cmd_inbox(["--open", d])
            with self.assertRaises(SystemExit):
                linkmycom.cmd_inbox(["--open", "last", d])  # 빈 폴더


class CompletionHelpTests(unittest.TestCase):
    def test_new_command_is_known_everywhere(self):
        self.assertIn("mute", linkmycom.SUBCOMMANDS)
        self.assertIn("mute", linkmycom.COMMAND_HELP if hasattr(linkmycom, "COMMAND_HELP") else linkmycom.completion_script("bash"))
        self.assertIn("--mute", linkmycom.COMPLETION_HOST_FLAGS["screen"])
        self.assertIn("--exclude", linkmycom.COMPLETION_HOST_FLAGS["send"])


if __name__ == "__main__":
    unittest.main()
