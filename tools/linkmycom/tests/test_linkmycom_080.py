# linkmycom 0.8.0 시험: 일일 유지 작업의 CLI 자동 업데이트와 이번 개선 항목들.
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import linkmycom  # noqa: E402

NEW_SRC = b'# fake\n__version__ = "9.9.9"\nprint("new")\n'


class MaintainCliUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.old = d / "old.py"
        self.cur = d / "cur.py"
        self.old.write_text('__version__ = "0.7.1"\n', encoding="utf-8")
        self.cur.write_text('__version__ = "9.9.9"\n', encoding="utf-8")

    def patches(self, tag="v9.9.9"):
        return (mock.patch.object(linkmycom, "local_install_paths", return_value=[str(self.old), str(self.cur)]),
                mock.patch.object(linkmycom, "latest_release", return_value={"tag_name": tag}),
                mock.patch.object(linkmycom, "fetch_release_source", return_value=(NEW_SRC, "9.9.9")))

    def test_only_lower_installs_are_replaced_and_a_backup_is_kept(self):
        p1, p2, p3 = self.patches()
        with p1, p2, p3:
            changed = linkmycom.update_local_installs({})
        self.assertEqual(len(changed), 1)
        self.assertIn("old.py", changed[0])
        self.assertIn("0.7.1->9.9.9", changed[0])
        self.assertEqual(self.old.read_bytes(), NEW_SRC)
        self.assertEqual(Path(str(self.old) + ".prev").read_text(encoding="utf-8"), '__version__ = "0.7.1"\n')
        self.assertEqual(self.cur.read_text(encoding="utf-8"), '__version__ = "9.9.9"\n')   # 이미 최신이면 그대로

    def test_nothing_is_downloaded_when_every_install_is_current(self):
        self.old.write_text('__version__ = "9.9.9"\n', encoding="utf-8")
        p1, p2, p3 = self.patches()
        with p1, p2, p3 as fetch:
            self.assertEqual(linkmycom.update_local_installs({}), [])
        fetch.assert_not_called()

    def test_maintain_records_the_update_and_respects_the_switch(self):
        with mock.patch.object(linkmycom, "refresh_keys", return_value=0), \
                mock.patch.object(linkmycom, "refresh_profiles", return_value=[]), \
                mock.patch.object(linkmycom, "local_doctor_rows", return_value=[]), \
                mock.patch.object(linkmycom, "update_local_installs", return_value=["x: 0.7.1->9.9.9"]) as upd, \
                mock.patch.object(linkmycom, "_save_state_quietly") as save, \
                mock.patch.object(linkmycom, "load_json", return_value={}):
            self.assertEqual(linkmycom.cmd_maintain({}, ["--quiet"]), 0)
            self.assertIn("cli_update x: 0.7.1->9.9.9", save.call_args[0][0]["maintain"]["done"])
            upd.reset_mock()
            linkmycom.cmd_maintain({"auto_update_apply": False}, ["--quiet"])
            upd.assert_not_called()

    def test_update_failure_does_not_stop_maintain(self):
        with mock.patch.object(linkmycom, "refresh_keys", return_value=2), \
                mock.patch.object(linkmycom, "refresh_profiles", return_value=[]), \
                mock.patch.object(linkmycom, "local_doctor_rows", return_value=[]), \
                mock.patch.object(linkmycom, "update_local_installs", side_effect=OSError("offline")), \
                mock.patch.object(linkmycom, "_save_state_quietly") as save, \
                mock.patch.object(linkmycom, "load_json", return_value={}):
            self.assertEqual(linkmycom.cmd_maintain({}, ["--quiet"]), 1)
            m = save.call_args[0][0]["maintain"]
            self.assertIn("keys_refresh 2", m["done"])
            self.assertTrue(any(e.startswith("cli_update offline") for e in m["errors"]))


ON ={"name": "pc-on", "ip": "100.9.0.1", "os": "windows", "online": True, "dns": "", "ts_ssh": False}
OFF = {"name": "pc-off", "ip": "100.9.0.2", "os": "windows", "online": False, "dns": "", "ts_ssh": False}
MAC = {"name": "mac1", "ip": "100.9.0.3", "os": "macOS", "online": True, "dns": "", "ts_ssh": False}

CODE_REQ_LINE = ('2026-12-03 10:00:00.000 Df tccd[412:9f3] [com.apple.TCC:access] matchesCodeRequirement: msgID=7.1, '
                 'from io.github.jekim14.LinkMyCom : cdhash H"aaaaaaaaaaaaaaaaaaaa"; status: -67050\n')
CTX_LINE = ('2026-12-03 10:00:00.001 Df tccd[412:9f3] [com.apple.TCC:access] AUTHREQ_CTX: msgID=7.1, '
            'service=kTCCServiceScreenCapture, preflight=yes\n')


def peer_map(*peers):
    table = {p["name"]: p for p in peers}
    return lambda cfg, blocks, name: (table[name], list(peers))


class MacNativeUpdateStartTests(unittest.TestCase):
    def test_mac_updater_is_started_through_launchd_first(self):
        # SSH 세션에서 nohup 으로 띄운 업데이터는 세션과 함께 꺼졌다(2026-12-03). launchd 작업이 있으면 그것을 kickstart 한다.
        cmd = linkmycom.component_update_command("native", "macOS")
        self.assertIn("launchctl kickstart", cmd)
        self.assertIn("com.linkmycom.native-update", cmd)
        self.assertLess(cmd.index("launchctl kickstart"), cmd.index("nohup"))   # 작업이 없을 때만 예전 방식


class ClipTextFromStdinTests(unittest.TestCase):
    def test_text_without_a_value_or_dash_reads_stdin(self):
        # 타워(0.7.0)는 'clip <이름> --text' 로 부르고 글자를 표준 입력으로 넘긴다(명령줄·.cmd 를 거치지 않게).
        for args in (["pc-on", "--text"], ["pc-on", "--text", "-"]):
            fake = io.TextIOWrapper(io.BytesIO("한글 클립 \"따옴표\"".encode("utf-8")), encoding="utf-8")
            with mock.patch.object(linkmycom.sys, "stdin", fake):
                names, text, files = linkmycom.parse_clip_args(args)
            self.assertEqual((names, text, files), (["pc-on"], "한글 클립 \"따옴표\"", []))
        self.assertEqual(linkmycom.parse_clip_args(["pc-on", "--text", "abc"])[1], "abc")


class VersionAndHelpTests(unittest.TestCase):
    def test_version_commands_help_and_completion(self):
        self.assertEqual(linkmycom.__version__, "0.10.0")
        for sub in ("go", "ssh", "mac"):
            self.assertIn(sub, linkmycom.SUBCOMMANDS)
            self.assertIn(sub, linkmycom.COMMAND_HELP)
            self.assertIn(f"linkmycom {sub}", linkmycom.__doc__)
        for shell in linkmycom.COMPLETION_SHELLS:
            text = linkmycom.completion_script(shell)
            for word in ("--tab", "restart-server", "--image", "--no-zip", "--force"):
                self.assertIn(word, text)

    def test_speed_constants(self):
        self.assertEqual(linkmycom.REMOTE_WORKERS, 8)
        self.assertEqual(linkmycom.FLEET_STATUS_TIMEOUT, 60)

    def test_fleet_rows_uses_the_shorter_timeout(self):
        seen = []

        def fake_remote(peer, cfg, blocks, remote, stdin_text=None, timeout=120, ssh=None):
            seen.append(timeout)
            return 0, "LMCDOC|cli|INFO|linkmycom 0.8.0\n", ""

        with mock.patch.object(linkmycom, "cached_peers", return_value=([ON], True)), \
                mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                mock.patch.object(linkmycom, "ssh_bin", return_value="ssh"), \
                mock.patch.object(linkmycom, "skip_without_ssh", return_value=None), \
                mock.patch.object(linkmycom, "local_doctor_rows", return_value=[]), \
                mock.patch.object(linkmycom, "run_remote", side_effect=fake_remote):
            linkmycom.fleet_rows({})
        self.assertEqual(seen, [60])


class CliAutoUpdateRowTests(unittest.TestCase):
    def test_doctor_script_reports_the_daily_job_and_mac_screen_sharing(self):
        s = linkmycom.DOCTOR_PY
        self.assertTrue(s.isascii())
        self.assertIn('out("cli_auto"', s)
        self.assertIn("UPD_ALL = UPD_TASKS + (TOWER_TASK, TASK)", s)
        self.assertIn('out("mac_vnc"', s)
        self.assertIn("5900", s)
        for key in ("cli_auto", "mac_vnc", "perm_stale"):
            self.assertIn(key, linkmycom.DOCTOR_LABELS)

    def test_fleet_summary_appends_the_cli_job(self):
        f = linkmycom.auto_update_summary
        base = ("auto_update", "OK", "tasks LinkMyCom-NativeUpdate; last ok 2026-11-18 04:30")
        self.assertEqual(f([base, ("cli_auto", "OK", "CLI daily")]), "OK ok CLI 매일")
        self.assertEqual(f([base, ("cli_auto", "WARN", "no daily job")]), "OK ok CLI 작업 없음")
        self.assertEqual(f([("cli_auto", "OK", "x")]), "CLI 매일")  # 화면공유·타워가 없는 PC
        self.assertEqual(f([base]), "OK ok")

    def test_missing_job_warns_and_doctor_fix_reregisters_it_once(self):
        rows = [("cli_auto", "WARN", "no daily job"), ("keys_task", "WARN", "missing")]
        keys = [k for k, _ in linkmycom.plan_fixes(rows, "Windows")]
        self.assertEqual(keys, ["keys_task"])
        self.assertEqual([k for k, _ in linkmycom.plan_fixes([("cli_auto", "WARN", "x")], "Darwin")], ["keys_task"])
        self.assertEqual(linkmycom.plan_fixes([("cli_auto", "OK", "x")], "Windows"), [])
        self.assertEqual(linkmycom.STATUS_TASK_ROWS["cli_auto"], linkmycom.SCHEDULE_TASK_NAME)

    def test_status_text_shows_the_daily_job_and_last_maintain(self):
        state = {"maintain": {"time": "2026-12-03T04:30:00", "errors": ["cli_update boom"]}}
        text = linkmycom.cli_auto_update_text({}, state, [("cli_auto", "OK", "x")])
        self.assertIn("CLI 매일", text)
        self.assertIn("마지막 유지", text)
        self.assertIn("CLI 오류 cli_update boom", text)
        self.assertIn("매일 유지 작업 없음", linkmycom.cli_auto_update_text({}, {}, [("cli_auto", "WARN", "x")]))
        self.assertNotIn("매일", linkmycom.cli_auto_update_text({}, {}))  # 기존 호출(rows 없음)은 그대로


class GoAndSshTests(unittest.TestCase):
    def setUp(self):
        for name, val in (("pick_cached", peer_map(ON)), ("ssh_config_blocks", lambda: [])):
            p = mock.patch.object(linkmycom, name, side_effect=val)
            p.start()
            self.addCleanup(p.stop)

    def test_non_interactive_without_a_number_prints_usage(self):
        with mock.patch.object(linkmycom.sys.stdin, "isatty", return_value=False), redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit):
            linkmycom.cmd_go({}, ["pc-on"])
        self.assertIn("1 화면", err.getvalue())

    def test_each_number_runs_its_action(self):
        with mock.patch.object(linkmycom, "cmd_screen", return_value=0) as screen, \
                mock.patch.object(linkmycom, "cmd_ssh", return_value=0) as ssh, \
                mock.patch.object(linkmycom, "cmd_send", return_value=0) as send, \
                mock.patch.object(linkmycom, "cmd_clip", return_value=0) as clip:
            linkmycom.cmd_go({}, ["pc-on", "1"])
            self.assertEqual(screen.call_args[0][3], ["pc-on"])
            linkmycom.cmd_go({}, ["pc-on", "5"])
            self.assertEqual(screen.call_args[0][3], ["pc-on", "--files"])
            linkmycom.cmd_go({}, ["pc-on", "2"])
            ssh.assert_called_once_with({}, ["pc-on"])
            linkmycom.cmd_go({}, ["pc-on", "3", "a.txt", "b.txt"])
            send.assert_called_once_with({}, ["a.txt", "b.txt", "--to", "pc-on"])
            linkmycom.cmd_go({}, ["pc-on", "4"])
            clip.assert_called_once_with({}, ["pc-on"])

    def test_menu_choice_is_read_from_the_terminal(self):
        with mock.patch.object(linkmycom.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", return_value="4"), \
                mock.patch.object(linkmycom, "cmd_clip", return_value=0) as clip, redirect_stdout(io.StringIO()):
            self.assertEqual(linkmycom.cmd_go({}, ["pc-on"]), 0)
        clip.assert_called_once()

    def test_windows_terminal_tab_command_follows_the_shared_contract(self):
        self.assertEqual(linkmycom.wt_tab_command("wt.exe", "pc-on", ["C:\\x\\lmc.cmd"]),
                         ["wt.exe", "-w", "0", "new-tab", "--title", "pc-on", "C:\\x\\lmc.cmd", "pc-on"])

    def test_ssh_tab_uses_wt_and_falls_back_to_the_current_window(self):
        with mock.patch.object(linkmycom, "wt_exe", return_value="wt.exe"), \
                mock.patch.object(linkmycom, "profile_launcher", return_value=["lmc.cmd"]), \
                mock.patch.object(linkmycom.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            self.assertEqual(linkmycom.cmd_ssh({}, ["pc-on", "--tab"]), 0)
        self.assertEqual(popen.call_args[0][0], ["wt.exe", "-w", "0", "new-tab", "--title", "pc-on", "lmc.cmd", "pc-on"])
        with mock.patch.object(linkmycom, "wt_exe", return_value=None), \
                mock.patch.object(linkmycom, "connect", return_value=0) as connect, redirect_stderr(io.StringIO()):
            self.assertEqual(linkmycom.cmd_ssh({}, ["pc-on", "--tab"]), 0)
        connect.assert_called_once()
        with mock.patch.object(linkmycom, "connect", return_value=0) as connect:  # --tab 이 없으면 늘 지금 창
            linkmycom.cmd_ssh({}, ["pc-on", "-L", "1:2:3"])
        self.assertEqual(connect.call_args[0][3], ["-L", "1:2:3"])


class SendTests(unittest.TestCase):
    def run_send(self, args, peers, runner):
        table = {p["name"]: p for p in peers}
        out = io.StringIO()
        with mock.patch.object(linkmycom, "pick_cached", side_effect=lambda cfg, b, n: (table[n], peers)), \
                mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                mock.patch.object(linkmycom, "tailscale_exe", return_value="tailscale"), \
                mock.patch.object(linkmycom, "record_history"), \
                mock.patch.object(linkmycom, "_save_state_quietly"), \
                mock.patch.object(linkmycom.subprocess, "run", side_effect=runner), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            rc = linkmycom.cmd_send({}, args)
        return rc, out.getvalue()

    def test_folder_is_zipped_sent_and_the_temp_zip_removed(self):
        import zipfile

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "report"
            (folder / "sub").mkdir(parents=True)
            (folder / "a.txt").write_text("a")
            (folder / "sub" / "b.txt").write_text("b")
            seen = {}

            def runner(cmd, **kw):
                zpath = cmd[3]
                seen["path"] = zpath
                with zipfile.ZipFile(zpath) as z:
                    seen["names"] = sorted(z.namelist())
                return subprocess.CompletedProcess(cmd, 0, "", "")

            rc, _ = self.run_send([str(folder), "--to", "pc-on"], [ON], runner)
        self.assertEqual(rc, 0)
        self.assertTrue(seen["path"].endswith("report.zip"))
        self.assertEqual(seen["names"], ["report/a.txt", "report/sub/b.txt"])
        self.assertFalse(os.path.exists(seen["path"]))

    def test_no_zip_refuses_folders(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_send({}, [d, "--to", "pc-on", "--no-zip"])

    def test_offline_targets_are_skipped_unless_forced(self):
        calls = []

        def runner(cmd, **kw):
            calls.append(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("a")
            rc, out = self.run_send([str(f), "--to", "pc-on,pc-off"], [ON, OFF], runner)
            self.assertEqual((rc, calls), (0, ["100.9.0.1:"]))
            self.assertIn("건너뜀", out)
            calls.clear()
            rc, out = self.run_send([str(f), "--to", "pc-on,pc-off", "--force"], [ON, OFF], runner)
            self.assertEqual((rc, sorted(calls)), (0, ["100.9.0.1:", "100.9.0.2:"]))
            calls.clear()
            rc, out = self.run_send([str(f), "--to", "pc-off"], [OFF], runner)
            self.assertEqual((rc, calls), (1, []))  # 보낼 곳이 하나도 없으면 1


class ClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(linkmycom, "STATE_PATH", Path(self.tmp.name) / "state.json")
        p.start()
        self.addCleanup(p.stop)
        self.sent = []

        def fake_send(host, data, port=None, timeout=10.0, reply_timeout=None):
            self.sent.append((host, data))
            return (False, "unsupported kind") if host == "100.9.0.3" else (True, "")

        for name, val in (("send_clip", fake_send), ("ssh_config_blocks", lambda: []), ("pick_cached", peer_map(ON, MAC))):
            q = mock.patch.object(linkmycom, name, side_effect=val)
            q.start()
            self.addCleanup(q.stop)
        r = mock.patch.object(linkmycom, "cached_peers", return_value=([ON, OFF, MAC], True))
        r.start()
        self.addCleanup(r.stop)

    def png(self, size=64):
        path = Path(self.tmp.name) / "x.png"
        path.write_bytes(linkmycom.PNG_MAGIC + b"\0" * size)
        return str(path)

    def test_image_message_and_head(self):
        msg = linkmycom.clip_message("image", linkmycom.PNG_MAGIC + b"abc", "me")
        head, body = msg.split(b"\n", 1)
        self.assertTrue(head.startswith(b"LMCCLIP 1 image 11 "))
        self.assertEqual(body, linkmycom.PNG_MAGIC + b"abc")

    def test_image_option_sends_png_and_old_app_gets_a_hint(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = linkmycom.cmd_clip({}, ["pc-on,mac1", "--image", self.png()])
        self.assertEqual(rc, 1)
        self.assertTrue(all(d.startswith(b"LMCCLIP 1 image ") for _, d in self.sent))
        self.assertIn("옛 판", out.getvalue())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_clip({}, ["pc-on", "--image", self.png(linkmycom.CLIP_MAX_IMAGE)])
        bad = Path(self.tmp.name) / "no.png"
        bad.write_bytes(b"not png")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_clip({}, ["pc-on", "--image", str(bad)])

    def test_windows_clipboard_with_only_an_image_reads_as_png(self):
        import base64

        stdout = "I" + base64.b64encode(linkmycom.PNG_MAGIC + b"xyz").decode() + "\n"
        with mock.patch.object(linkmycom.platform, "system", return_value="Windows"), \
                mock.patch.object(linkmycom.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 0, stdout, "")) as run:
            kind, data = linkmycom.read_local_clipboard()
        self.assertEqual((kind, data), ("image", linkmycom.PNG_MAGIC + b"xyz"))
        script = base64.b64decode(run.call_args[0][0][-1]).decode("utf-16-le")
        self.assertIn("Get-Clipboard -Format Image", script)
        self.assertNotIn("Sockets", script)  # 백신(AhnLab)이 막는 소켓 코드는 PowerShell 에 넣지 않는다

    def test_last_target_is_remembered_and_reused(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(linkmycom.cmd_clip({}, ["pc-on", "--text", "hi"]), 0)
            self.sent.clear()
            self.assertEqual(linkmycom.cmd_clip({}, ["--text", "again"]), 0)
        self.assertEqual([h for h, _ in self.sent], ["100.9.0.1"])
        self.assertEqual(linkmycom.load_json(linkmycom.STATE_PATH)["last_clip_targets"], ["pc-on"])

    def test_no_name_and_no_history_is_usage(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_clip({}, ["--text", "x"])

    def test_all_means_every_online_pc_except_hidden(self):
        with redirect_stdout(io.StringIO()):
            linkmycom.cmd_clip({"hidden": ["mac1"]}, ["all", "--text", "x"])
        self.assertEqual([h for h, _ in self.sent], ["100.9.0.1"])  # pc-off 는 꺼짐, mac1 은 숨김
        self.sent.clear()
        with redirect_stdout(io.StringIO()):
            linkmycom.cmd_clip({}, ["all", "--text", "x"])
        self.assertEqual(sorted(h for h, _ in self.sent), ["100.9.0.1", "100.9.0.3"])


class ProfileRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.paths = {"wt": d / "wt.json", "iterm": d / "iterm.json"}
        p = mock.patch.object(linkmycom, "profile_path", side_effect=lambda kind: self.paths[kind])
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(linkmycom, "profile_launcher", return_value=["lmc"])
        q.start()
        self.addCleanup(q.stop)

    def test_nothing_happens_without_a_managed_file(self):
        with mock.patch.object(linkmycom, "cached_peers") as peers:
            self.assertEqual(linkmycom.refresh_profiles(), [])
            self.paths["wt"].write_text('{"profiles": []}', encoding="utf-8")  # 사람이 만든 파일은 건드리지 않는다
            self.assertEqual(linkmycom.refresh_profiles(), [])
        peers.assert_not_called()
        self.assertEqual(self.paths["wt"].read_text(encoding="utf-8"), '{"profiles": []}')

    def test_managed_file_is_rewritten_only_when_the_device_list_changed(self):
        linkmycom.write_managed_profile(self.paths["wt"], linkmycom.wt_fragment([ON], ["lmc"]))
        with mock.patch.object(linkmycom, "cached_peers", return_value=([ON], True)):
            self.assertEqual(linkmycom.refresh_profiles(), [])
        with mock.patch.object(linkmycom, "cached_peers", return_value=([ON, MAC], True)):
            self.assertEqual(linkmycom.refresh_profiles(), ["wt 2"])
        data = linkmycom.json.loads(self.paths["wt"].read_text(encoding="utf-8"))
        self.assertEqual(len(data["profiles"]), 2)
        self.assertEqual(data["linkmycomManaged"], linkmycom.PROFILE_MARK)

    def test_maintain_records_the_refresh(self):
        with mock.patch.object(linkmycom, "refresh_keys", return_value=0), \
                mock.patch.object(linkmycom, "local_doctor_rows", return_value=[]), \
                mock.patch.object(linkmycom, "update_local_installs", return_value=[]), \
                mock.patch.object(linkmycom, "refresh_profiles", return_value=["wt 3"]), \
                mock.patch.object(linkmycom, "_save_state_quietly") as save, \
                mock.patch.object(linkmycom, "load_json", return_value={}):
            self.assertEqual(linkmycom.cmd_maintain({}, ["--quiet"]), 0)
        self.assertIn("profiles wt 3", save.call_args[0][0]["maintain"]["done"])


class MacPermissionTests(unittest.TestCase):
    def test_stale_signature_is_found_per_service(self):
        out = ("LMCTCC|BEGIN\n" + CTX_LINE + CODE_REQ_LINE + "LMCTCC|CURRENT|bbbbbbbbbbbbbbbbbbbb\nLMCTCC|END\n")
        cur, stale = linkmycom.parse_stale_signatures(out)
        self.assertEqual(cur, "bbbbbbbbbbbbbbbbbbbb")
        self.assertEqual(stale, {"kTCCServiceScreenCapture": ["aaaaaaaaaaaaaaaaaaaa"]})
        # 지금 서명과 같은 cdhash 의 기록은 옛 기록이 아니다
        same = out.replace("LMCTCC|CURRENT|bbbbbbbbbbbbbbbbbbbb", "LMCTCC|CURRENT|aaaaaaaaaaaaaaaaaaaa")
        self.assertEqual(linkmycom.parse_stale_signatures(same)[1], {})

    def test_permission_table_gets_a_stale_row_and_old_outputs_are_unchanged(self):
        out = "LMCTCC|BEGIN\n" + CTX_LINE + CODE_REQ_LINE + "LMCTCC|CURRENT|bbbbbbbbbbbbbbbbbbbb\nLMCTCC|END\n"
        rows = linkmycom.permission_rows_from_output(out)
        stale = [r for r in rows if r[0] == "perm_stale"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0][1], "WARN")
        self.assertIn("화면 기록", stale[0][2])
        self.assertIn("--fix", stale[0][2])
        clean = linkmycom.permission_rows_from_output("LMCTCC|BEGIN\nLMCTCC|CURRENT|bbbb\nLMCTCC|END\n")
        self.assertEqual([r for r in clean if r[0] == "perm_stale"][0][1], "OK")
        self.assertFalse([r for r in linkmycom.permission_rows_from_output("LMCTCC|BEGIN\nLMCTCC|END\n") if r[0] == "perm_stale"])

    def test_fix_plan_resets_only_the_stale_service_and_opens_its_pane(self):
        resets, anchors = linkmycom.mac_fix_plan({"kTCCServiceScreenCapture": ["a"]})
        self.assertEqual((resets, anchors), (["ScreenCapture"], ["Privacy_ScreenCapture"]))
        resets, anchors = linkmycom.mac_fix_plan({"": ["a"]})  # 서비스를 알 수 없으면 전부
        self.assertEqual(resets, ["ScreenCapture", "Accessibility", "PostEvent", "ListenEvent"])
        script = linkmycom.mac_fix_script(["ScreenCapture"], ["Privacy_ScreenCapture"])
        self.assertIn("tccutil reset ScreenCapture io.github.jekim14.LinkMyCom", script)
        self.assertIn('open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"', script)

    def test_fix_asks_unless_yes_and_runs_the_script(self):
        out = "LMCTCC|BEGIN\n" + CTX_LINE + CODE_REQ_LINE + "LMCTCC|CURRENT|bbbb\nLMCTCC|END\n"
        ran = []

        def fake_run(cfg, peer, script, timeout=60):
            ran.append(script)
            return 0, "LMCFIX|RESET|ScreenCapture\nLMCFIX|OPEN|Privacy_ScreenCapture\n", ""

        with mock.patch.object(linkmycom, "mac_run", side_effect=fake_run), redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            with mock.patch.object(linkmycom.sys.stdin, "isatty", return_value=False):
                self.assertEqual(linkmycom.mac_permission_fix({}, None, "mac1", out, yes=False), 1)  # 비대화형 --yes 없음
                self.assertEqual(ran, [])
            with mock.patch.object(linkmycom.sys.stdin, "isatty", return_value=True), \
                    mock.patch("builtins.input", return_value="n"):
                self.assertEqual(linkmycom.mac_permission_fix({}, None, "mac1", out, yes=False), 1)
                self.assertEqual(ran, [])
            self.assertEqual(linkmycom.mac_permission_fix({}, None, "mac1", out, yes=True), 0)
            self.assertEqual(len(ran), 1)
            self.assertEqual(linkmycom.mac_permission_fix({}, None, "mac1", "LMCTCC|BEGIN\nLMCTCC|END\n", yes=True), 0)
            self.assertEqual(len(ran), 1)  # 옛 기록이 없으면 아무것도 지우지 않는다

    def test_json_with_fix_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            linkmycom.cmd_doctor_permissions({}, None, as_json=True, fix=True)

    def test_script_uses_recent_log_before_opening_the_app(self):
        s = linkmycom.MAC_PERM_SCRIPT
        self.assertTrue(s.isascii())
        self.assertLess(s.index("sudo -n true"), s.index("log show --last 5m"))
        self.assertLess(s.index("log show --last 5m"), s.index("log stream"))
        self.assertLess(s.index("LMCTCC|RECENT"), s.index("open -g -a"))
        self.assertIn("codesign -dr -", s)
        self.assertIn("matchesCodeRequirement", s)
        self.assertEqual(s.count("$(mainpids)"), 2)


class MacCommandTests(unittest.TestCase):
    def run_mac(self, args, outputs, os_name="macOS"):
        scripts = []

        def fake_run(cfg, peer, script, timeout=60):
            scripts.append(script)
            return outputs.pop(0)

        out, err = io.StringIO(), io.StringIO()
        target = dict(MAC, os=os_name)
        with mock.patch.object(linkmycom, "mac_run", side_effect=fake_run), \
                mock.patch.object(linkmycom, "pick_cached", side_effect=peer_map(target)), \
                mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                redirect_stdout(out), redirect_stderr(err):
            try:
                rc = linkmycom.cmd_mac({}, args)
            except SystemExit as e:
                rc = e.code
        return rc, scripts, out.getvalue(), err.getvalue()

    def test_settings_opens_the_named_pane_and_says_which(self):
        for key, anchor, label in (("screen", "Privacy_ScreenCapture", "화면 기록"),
                                   ("accessibility", "Privacy_Accessibility", "손쉬운 사용"),
                                   ("input", "Privacy_ListenEvent", "입력 모니터링")):
            rc, scripts, out, _ = self.run_mac(["settings", "mac1", key], [(0, "", "")])
            self.assertEqual(rc, 0)
            self.assertEqual(scripts, [f'open "x-apple.systempreferences:com.apple.preference.security?{anchor}"'])
            self.assertIn(label, out)

    def test_settings_rejects_unknown_pane_and_non_mac(self):
        self.assertEqual(self.run_mac(["settings", "mac1", "bogus"], [])[0], 1)
        self.assertEqual(self.run_mac(["settings", "mac1", "screen"], [], os_name="windows")[0], 1)
        self.assertEqual(self.run_mac(["bogus", "mac1"], [])[0], 1)

    def test_settings_watch_reports_a_permission_decision(self):
        log = "LMCTCC|BEGIN\n" + CTX_LINE.replace("7.1", "9.1") + \
              "2026-12-03 10:00:01.000 Df tccd[412:9f3] [com.apple.TCC:access] AUTHREQ_RESULT: msgID=9.1, authValue=2, authReason=5\n" \
              "LMCTCC|END\n"
        rc, scripts, out, _ = self.run_mac(["settings", "mac1", "screen", "--watch"], [(0, "", ""), (0, log, "")])
        self.assertEqual(rc, 0)
        self.assertIn("log stream", scripts[1])
        self.assertIn("권한 판정 화면 기록: OK", out)
        rc, _, out, _ = self.run_mac(["settings", "mac1", "screen", "--watch"], [(0, "", ""), (0, "LMCTCC|NOSUDO\n", "")])
        self.assertIn("sudo", out)

    def test_restart_server_script_and_result(self):
        s = linkmycom.MAC_RESTART_SCRIPT
        self.assertTrue(s.isascii())
        self.assertIn("/Library/LaunchAgents/io.github.jekim14.LinkMyCom_server.plist", s)
        self.assertIn('basename "$PLIST" .plist', s)  # label 은 plist 파일 이름에서
        self.assertIn('launchctl kickstart -k "gui/$(id -u)/$LABEL"', s)
        self.assertLess(s.index("kickstart"), s.index("pkill"))  # kickstart 가 먼저, 안 되면 프로세스 끝내기
        self.assertIn("[L]inkMyCom", s)  # 스크립트 자신의 명령줄에 걸리지 않게
        rc, scripts, out, _ = self.run_mac(["restart-server", "mac1"],
                                           [(0, "LMCMAC|KICKSTART|io.github.jekim14.LinkMyCom_server\nLMCMAC|RUNNING\n", "")])
        self.assertEqual((rc, scripts), (0, [s]))
        rc, _, _, err = self.run_mac(["restart-server", "mac1"], [(1, "LMCMAC|NONE|x\n", "")])
        self.assertEqual(rc, 1)

    def test_vnc_command_per_os(self):
        self.assertEqual(linkmycom.mac_vnc_command("100.9.0.3", "Darwin"), ["open", "vnc://100.9.0.3"])
        with mock.patch.object(linkmycom, "mac_vnc_viewers", return_value=[("C:\\v\\vncviewer.exe", ["plain"])]):
            self.assertEqual(linkmycom.mac_vnc_command("100.9.0.3", "Windows"), ["C:\\v\\vncviewer.exe", "100.9.0.3"])
        with mock.patch.object(linkmycom, "mac_vnc_viewers", return_value=[("C:\\v\\tvnviewer.exe", ["tight"])]):
            self.assertEqual(linkmycom.mac_vnc_command("100.9.0.3", "Windows"),
                             ["C:\\v\\tvnviewer.exe", "-host=100.9.0.3", "-port=5900"])
        with mock.patch.object(linkmycom, "mac_vnc_viewers", return_value=[]):
            self.assertIsNone(linkmycom.mac_vnc_command("100.9.0.3", "Windows"))

    def test_vnc_launches_the_viewer_or_explains(self):
        with mock.patch.object(linkmycom, "port_open", return_value=True), \
                mock.patch.object(linkmycom, "mac_vnc_command", return_value=["viewer", "100.9.0.3"]), \
                mock.patch.object(linkmycom.subprocess, "Popen") as popen:
            self.assertEqual(self.run_mac(["vnc", "mac1"], [])[0], 0)
        self.assertEqual(popen.call_args[0][0], ["viewer", "100.9.0.3"])
        with mock.patch.object(linkmycom, "port_open", return_value=False), \
                mock.patch.object(linkmycom, "mac_vnc_command", return_value=None):
            rc, _, _, err = self.run_mac(["vnc", "mac1"], [])
        self.assertEqual(rc, 1)
        self.assertIn("5900", err)


if __name__ == "__main__":
    unittest.main()
