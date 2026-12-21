# CLI 0.10.0 의 lmc get(다른 PC 파일 목록·가져오기): 인자 해석, JSON 모양, OS 별 목록 스크립트, 덮어쓰지 않는 이름, 경로 거부, 번호 선택을 확인한다.
import base64
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import linkmycom  # noqa: E402

WIN = {"name": "pc-win", "ip": "100.9.0.1", "os": "windows", "online": True, "dns": "", "ts_ssh": False}
LIN = {"name": "pc-lin", "ip": "100.9.0.2", "os": "linux", "online": True, "dns": "", "ts_ssh": False}
MAC = {"name": "pc-mac", "ip": "100.9.0.3", "os": "macOS", "online": True, "dns": "", "ts_ssh": False}

WIN_OUT = ("\ufeffLMCGET|DIR|C:\\Users\\a\\Downloads\r\n"
           "LMCGET|f|100|1700000000|C:\\Users\\a\\Downloads\\old.txt\r\n"
           "LMCGET|d|0|1700000500|C:\\Users\\a\\Downloads\\새 폴더\r\n"
           "LMCGET|f|2048|1700000900|C:\\Users\\a\\Downloads\\a|b.pdf\r\n")


def ps_of(cmd):
    return base64.b64decode(cmd.rsplit(" ", 1)[1]).decode("utf-16-le")


def run_cli(args, peer=WIN, stdin_tty=False):
    """cmd_get 을 돌려 (종료 코드, stdout, stderr). 장비 이름 풀이는 peer 로 고정."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
            mock.patch.object(linkmycom, "pick_cached", return_value=(peer, [peer])), \
            mock.patch.object(linkmycom, "record_history") as hist, \
            mock.patch.object(linkmycom.sys.stdin, "isatty", return_value=stdin_tty), \
            redirect_stdout(out), redirect_stderr(err):
        try:
            rc = linkmycom.cmd_get({}, args)
        except SystemExit as e:
            rc = e.code
    run_cli.history = hist
    return rc, out.getvalue(), err.getvalue()


class VersionAndWiringTest(unittest.TestCase):
    def test_version_and_registration(self):
        self.assertEqual(linkmycom.__version__, "0.10.0")
        self.assertIn("get", linkmycom.SUBCOMMANDS)
        self.assertIn("get", linkmycom.HOST_COMMANDS)
        self.assertIn("--list", linkmycom.COMPLETION_HOST_FLAGS["get"])
        self.assertIn("linkmycom get <이름> --list", linkmycom.__doc__)


class ParseArgsTest(unittest.TestCase):
    def test_list_options(self):
        o = linkmycom.parse_get_args(["pc", "--list", "--folder", "desktop", "--limit", "9999", "--json"])
        self.assertEqual((o["name"], o["list"], o["folder"], o["limit"], o["json"], o["paths"]),
                         ("pc", True, "desktop", linkmycom.GET_LIST_MAX, True, []))
        self.assertEqual(linkmycom.parse_get_args(["pc", "--list"])["limit"], 50)
        self.assertEqual(linkmycom.parse_get_args(["pc", "--list", "--limit=7"])["limit"], 7)
        self.assertEqual(linkmycom.parse_get_args(["pc", "--list", "--limit", "0"])["limit"], 1)

    def test_fetch_options(self):
        o = linkmycom.parse_get_args(["pc", "/a/b.txt", "C:\\x y\\z.txt", "--to", "D:\\out", "--json"])
        self.assertEqual((o["paths"], o["to"], o["list"]), (["/a/b.txt", "C:\\x y\\z.txt"], "D:\\out", False))
        self.assertEqual(linkmycom.parse_get_args(["pc", "/a", "--to=/tmp/x"])["to"], "/tmp/x")

    def test_errors(self):
        for bad in ([], ["pc", "--limit", "abc"], ["pc", "--bogus"], ["pc", "--list", "/a"], ["pc", "--folder"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                linkmycom.parse_get_args(bad)

    def test_folder_normalisation(self):
        self.assertEqual(linkmycom.normalize_get_folder("Downloads"), ("downloads", ""))
        self.assertEqual(linkmycom.normalize_get_folder("C:\\Data"), ("path", "C:\\Data"))
        self.assertEqual(linkmycom.normalize_get_folder("/srv/x"), ("path", "/srv/x"))
        for bad in ("relative/dir", "/a\nb", "/a\0b"):
            with self.assertRaises(ValueError):
                linkmycom.normalize_get_folder(bad)


class ListScriptTest(unittest.TestCase):
    def test_windows_uses_encoded_powershell_without_sockets(self):
        cmd, stdin = linkmycom.get_list_command("windows", "downloads", "", 50)
        self.assertIsNone(stdin)
        self.assertTrue(cmd.startswith("powershell -NoProfile -NonInteractive -EncodedCommand "))
        self.assertLess(len(cmd), 8191)
        ps = ps_of(cmd)
        self.assertIn("374DE290-123F-4565-9164-39C4925E467B", ps)
        self.assertIn("GetFolderPath('Desktop')", ps)
        self.assertIn("GetFolderPath('MyDocuments')", ps)
        self.assertIn("USERPROFILE", ps)
        self.assertIn("-First 50", ps)
        for banned in ("TcpClient", "WebSocket", "Net.Sockets"):
            self.assertNotIn(banned, ps)

    def test_windows_custom_path_is_quoted(self):
        ps = ps_of(linkmycom.get_list_command("windows", "path", "D:\\it's here", 5)[0])
        self.assertIn("'D:\\it''s here'", ps)

    def test_windows_too_long_path_rejected(self):
        with self.assertRaises(ValueError):
            linkmycom.get_list_command("windows", "path", "C:\\" + "a" * 4000, 5)

    def test_posix_uses_python_on_stdin(self):
        for os_name in ("linux", "macos"):
            cmd, stdin = linkmycom.get_list_command(os_name, "documents", "", 20)
            self.assertIn("python3 -", cmd)
            self.assertIn("xdg-user-dir", stdin)
            self.assertIn("'documents'", stdin)
            self.assertIn("LIM = 20", stdin)
            compile(stdin, "<get>", "exec")

    def test_posix_script_lists_real_folder(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a.txt").write_text("hi")
            Path(d, ".hidden").write_text("x")
            Path(d, "sub").mkdir()
            script = linkmycom.get_list_py("path", d, 10)
            r = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, encoding="utf-8")
        folder, entries, error = linkmycom.parse_get_listing(r.stdout)
        self.assertEqual(error, "")
        self.assertEqual(sorted(e["name"] for e in entries), ["a.txt", "sub"])
        self.assertEqual({e["name"]: e["dir"] for e in entries}, {"a.txt": False, "sub": True})
        self.assertEqual(next(e for e in entries if e["name"] == "a.txt")["size"], 2)


class ListingTest(unittest.TestCase):
    def test_parse_listing_sorts_newest_first_and_keeps_pipes_in_path(self):
        folder, entries, error = linkmycom.parse_get_listing(WIN_OUT)
        self.assertEqual((folder, error), ("C:\\Users\\a\\Downloads", ""))
        self.assertEqual([e["name"] for e in entries], ["a|b.pdf", "새 폴더", "old.txt"])
        self.assertEqual(entries[1], {"name": "새 폴더", "path": "C:\\Users\\a\\Downloads\\새 폴더", "size": 0,
                                      "mtime": 1700000500, "dir": True})

    def test_json_list_shape(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, WIN_OUT, "")) as rr:
            rc, out, _ = run_cli(["pc-win", "--list", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(list(data), ["device", "os", "folder", "path", "entries"])
        self.assertEqual((data["device"], data["os"], data["folder"], data["path"]),
                         ("pc-win", "windows", "downloads", "C:\\Users\\a\\Downloads"))
        self.assertEqual(set(data["entries"][0]), {"name", "path", "size", "mtime", "dir"})
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIsNone(rr.call_args[1]["stdin_text"])

    def test_limit_applies(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, WIN_OUT, "")):
            rc, out, _ = run_cli(["pc-win", "--list", "--json", "--limit", "2"])
        self.assertEqual(len(json.loads(out)["entries"]), 2)

    def test_posix_peer_sends_script_on_stdin(self):
        text = "LMCGET|DIR|/home/je/다운로드\nLMCGET|f|5|1700000000|/home/je/다운로드/x.txt\n"
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, text, "")) as rr:
            rc, out, _ = run_cli(["pc-lin", "--list", "--json", "--folder", "desktop"], peer=LIN)
        self.assertEqual(rc, 0)
        self.assertIn("'desktop'", rr.call_args[1]["stdin_text"])
        self.assertEqual(json.loads(out)["os"], "linux")
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, text, "")):
            _, out, _ = run_cli(["pc-mac", "--list", "--json"], peer=MAC)
        self.assertEqual(json.loads(out)["os"], "macos")

    def test_json_error_exit_1(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(255, "", "ssh: connect timed out")):
            rc, out, _ = run_cli(["pc-win", "--list", "--json"])
        data = json.loads(out)
        self.assertEqual(rc, 1)
        self.assertEqual(set(data), {"device", "error"})
        self.assertIn("SSH", data["error"])

    def test_missing_folder_error(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, "LMCGET|ERR|folder not found\n", "")):
            rc, out, _ = run_cli(["pc-win", "--list", "--json", "--folder", "C:\\nope"])
        self.assertEqual(rc, 1)
        self.assertIn("폴더가 없습니다", json.loads(out)["error"])

    def test_bad_folder_json_error(self):
        rc, out, _ = run_cli(["pc-win", "--list", "--json", "--folder", "relative"])
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(out))

    def test_plain_table(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, WIN_OUT, "")):
            rc, out, _ = run_cli(["pc-win", "--list"])
        self.assertEqual(rc, 0)
        for word in ("번호", "이름", "크기", "수정 시각", "a|b.pdf", "새 폴더/", "2.0 KiB"):
            self.assertIn(word, out)

    def test_unknown_device_json(self):
        out = io.StringIO()
        with mock.patch.object(linkmycom, "ssh_config_blocks", return_value=[]), \
                mock.patch.object(linkmycom, "pick_cached", side_effect=SystemExit(1)), \
                redirect_stdout(out):
            rc = linkmycom.cmd_get({}, ["nope", "--list", "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out.getvalue())["device"], "nope")


class NamingTest(unittest.TestCase):
    def test_unique_names(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            self.assertEqual(linkmycom.unique_local_path(p, "a.txt"), p / "a.txt")
            (p / "a.txt").write_text("1")
            self.assertEqual(linkmycom.unique_local_path(p, "a.txt"), p / "a (1).txt")
            (p / "a (1).txt").write_text("2")
            self.assertEqual(linkmycom.unique_local_path(p, "a.txt"), p / "a (2).txt")
            (p / "pack.v2").mkdir()
            self.assertEqual(linkmycom.unique_local_path(p, "pack.v2", True), p / "pack.v2 (1)")
            (p / "noext").write_text("")
            self.assertEqual(linkmycom.unique_local_path(p, "noext"), p / "noext (1)")
            (p / ".bashrc").write_text("")
            self.assertEqual(linkmycom.unique_local_path(p, ".bashrc"), p / ".bashrc (1)")

    def test_remote_basename(self):
        self.assertEqual(linkmycom.remote_basename("C:\\Users\\a\\x y.txt"), "x y.txt")
        self.assertEqual(linkmycom.remote_basename("/home/je/dir/"), "dir")


class FetchTest(unittest.TestCase):
    """scp 는 가짜: 마지막 인자(임시 폴더)에 원격 이름의 파일을 만든다."""

    def fake_scp(self, content=b"data", rc=0, err=""):
        def run(cmd, **kw):
            self.cmds.append(cmd)
            if rc == 0:
                name = linkmycom.remote_basename(cmd[-2].split(":", 1)[1].strip('"'))
                (Path(cmd[-1]) / name).write_bytes(content)
            return subprocess.CompletedProcess(cmd, rc, "", err)
        return run

    def setUp(self):
        self.cmds = []
        self.tmp = tempfile.TemporaryDirectory()
        self.to = Path(self.tmp.name)
        patches = [mock.patch.object(linkmycom, "scp_base", return_value=("scp", ["-P", "22"], "u@100.9.0.1")),
                   mock.patch.object(linkmycom, "local_downloads_dir", return_value=self.to)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def get(self, args, peer=WIN, run=None):
        with mock.patch.object(linkmycom.subprocess, "run", run or self.fake_scp()):
            return run_cli(args, peer=peer)

    def test_json_lines_and_summary(self):
        rc, out, _ = self.get(["pc-win", "C:\\Users\\a\\Down loads\\r.txt", "--to", str(self.to), "--json"])
        lines = [json.loads(x) for x in out.strip().splitlines()]
        self.assertEqual(rc, 0)
        self.assertEqual(lines[0], {"path": "C:\\Users\\a\\Down loads\\r.txt", "saved": str(self.to / "r.txt"),
                                    "ok": True, "bytes": 4, "error": None})
        self.assertEqual(lines[1], {"done": True, "ok": 1, "failed": 0, "to": str(self.to)})
        self.assertEqual((self.to / "r.txt").read_bytes(), b"data")
        self.assertEqual([p.name for p in self.to.iterdir()], ["r.txt"])  # 임시 폴더는 남지 않는다
        run_cli.history.assert_called_once()
        self.assertEqual(run_cli.history.call_args[0][:2], ("get", ["pc-win"]))

    def test_windows_scp_flags_and_quoting(self):
        self.get(["pc-win", "C:\\Users\\a\\x y.txt", "--to", str(self.to), "--json"])
        cmd = self.cmds[0]
        self.assertEqual(cmd[:4], ["scp", "-O", "-r", "-q"])
        self.assertIn('u@100.9.0.1:"C:/Users/a/x y.txt"', cmd)

    def test_posix_scp_has_no_O_and_plain_path(self):
        self.get(["pc-lin", "/home/je/a b.txt", "--to", str(self.to), "--json"], peer=LIN)
        cmd = self.cmds[0]
        self.assertNotIn("-O", cmd)
        self.assertIn("u@100.9.0.1:/home/je/a b.txt", cmd)

    def test_never_overwrites(self):
        (self.to / "r.txt").write_text("mine")
        rc, out, _ = self.get(["pc-lin", "/x/r.txt", "/x/r.txt", "--to", str(self.to), "--json"], peer=LIN)
        saved = [json.loads(x).get("saved") for x in out.strip().splitlines()[:2]]
        self.assertEqual(saved, [str(self.to / "r (1).txt"), str(self.to / "r (2).txt")])
        self.assertEqual((self.to / "r.txt").read_text(), "mine")

    def test_failure_exit_1_and_korean_error(self):
        run = self.fake_scp(rc=1, err="scp: /x/n.txt: No such file or directory")
        rc, out, _ = self.get(["pc-lin", "/x/n.txt", "--to", str(self.to), "--json"], peer=LIN, run=run)
        lines = [json.loads(x) for x in out.strip().splitlines()]
        self.assertEqual(rc, 1)
        self.assertEqual((lines[0]["ok"], lines[0]["saved"], lines[0]["error"]), (False, None, "원격에 그 경로가 없습니다"))
        self.assertEqual(lines[1], {"done": True, "ok": 0, "failed": 1, "to": str(self.to)})

    def test_rejects_unsafe_paths_without_running_scp(self):
        rc, out, _ = self.get(["pc-lin", "/x/a\nb", "/x/a\0b", "--to", str(self.to), "--json"], peer=LIN)
        lines = [json.loads(x) for x in out.strip().splitlines()]
        self.assertEqual(rc, 1)
        self.assertEqual(self.cmds, [])
        self.assertTrue(all(not x["ok"] and "줄바꿈" in x["error"] for x in lines[:2]))
        rc, out, _ = self.get(["pc-win", 'C:\\a"b.txt', "--to", str(self.to), "--json"])
        self.assertEqual(self.cmds, [])
        self.assertFalse(json.loads(out.splitlines()[0])["ok"])

    def test_refuses_drive_root(self):
        rc, out, _ = self.get(["pc-win", "C:\\", "--to", str(self.to), "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(self.cmds, [])

    def test_default_target_is_downloads(self):
        rc, out, _ = self.get(["pc-lin", "/x/d.txt", "--json"], peer=LIN)
        self.assertEqual(json.loads(out.splitlines()[-1])["to"], str(self.to))
        self.assertTrue((self.to / "d.txt").exists())

    def test_folder_copy(self):
        def run(cmd, **kw):
            self.cmds.append(cmd)
            d = Path(cmd[-1]) / "proj"
            (d / "sub").mkdir(parents=True)
            (d / "sub" / "f.txt").write_text("abc")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        (self.to / "proj").mkdir()
        rc, out, _ = self.get(["pc-lin", "/x/proj/", "--to", str(self.to), "--json"], peer=LIN, run=run)
        first = json.loads(out.splitlines()[0])
        self.assertEqual((rc, first["saved"], first["bytes"]), (0, str(self.to / "proj (1)"), 3))

    def test_no_paths_noninteractive_is_usage_exit_2(self):
        rc, _, err = self.get(["pc-lin", "--json"], peer=LIN)
        self.assertEqual(rc, 2)
        self.assertIn("사용법", err)
        rc, _, err = self.get(["pc-lin"], peer=LIN)
        self.assertEqual(rc, 2)

    def test_interactive_selection_fetches_chosen(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, WIN_OUT, "")), \
                mock.patch("builtins.input", return_value="2-3") as ask:
            rc, out, err = self._interactive()
        self.assertEqual(rc, 0, err)
        self.assertIn("가져올 번호(예 1,3-5, 엔터면 취소)", ask.call_args[0][0])
        self.assertEqual(sorted(p.name for p in self.to.iterdir()), ["old.txt", "새 폴더"])

    def _interactive(self):
        with mock.patch.object(linkmycom.subprocess, "run", self.fake_scp()):
            return run_cli(["pc-win"], stdin_tty=True)

    def test_interactive_cancel(self):
        with mock.patch.object(linkmycom, "run_remote", return_value=(0, WIN_OUT, "")), \
                mock.patch("builtins.input", return_value=""):
            rc, _, _ = self._interactive()
        self.assertEqual(rc, 0)
        self.assertEqual(self.cmds, [])


class SelectionTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(linkmycom.parse_number_selection("1,3-5", 9), [1, 3, 4, 5])
        self.assertEqual(linkmycom.parse_number_selection(" 2 , 2, 5-3 ", 9), [2, 3, 4, 5])
        self.assertEqual(linkmycom.parse_number_selection("1 2", 3), [1, 2])
        self.assertEqual(linkmycom.parse_number_selection("", 3), [])

    def test_bad_input(self):
        for bad in ("0", "10", "a", "1-", "1,,x", "2-99"):
            with self.assertRaises(ValueError):
                linkmycom.parse_number_selection(bad, 9)


if __name__ == "__main__":
    unittest.main()
