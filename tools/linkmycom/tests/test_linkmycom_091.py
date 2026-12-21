# CLI 0.9.1 이 PowerShell 7 에서 불렸을 때 자식 Windows PowerShell 5.1 에 7 전용 PSModulePath 를 넘기지 않는지 확인한다.
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import linkmycom  # noqa: E402

PS7 = ";".join([
    r"D:\문서\PowerShell\Modules",
    r"C:\Program Files\PowerShell\Modules",
    r"c:\program files\windowsapps\microsoft.powershell_7.7.0.0_x64__8wekyb3d8bbwe\Modules",
    r"C:\Program Files\WindowsPowerShell\Modules",
    r"C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules",
])


class PsModulePathTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(linkmycom.__version__, "0.10.0")

    def test_drops_only_powershell7_entries(self):
        self.assertEqual(linkmycom.windows_ps_module_path(PS7),
                         r"C:\Program Files\WindowsPowerShell\Modules;C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules")

    def test_keeps_windows_powershell_and_custom_paths(self):
        value = r"C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules;D:\tools\MyModules"
        self.assertEqual(linkmycom.windows_ps_module_path(value), value)

    def test_all_ps7_becomes_empty(self):
        self.assertEqual(linkmycom.windows_ps_module_path(r"C:\Program Files\PowerShell\Modules;"), "")

    def test_scrub_changes_env_only_on_windows(self):
        with mock.patch.object(linkmycom.os, "name", "nt"), mock.patch.dict(os.environ, {"PSModulePath": PS7}):
            linkmycom.scrub_windows_ps_env()
            self.assertNotIn("PowerShell\\Modules;C", os.environ["PSModulePath"].replace("WindowsPowerShell", "W"))
            self.assertIn("WindowsPowerShell", os.environ["PSModulePath"])
        with mock.patch.object(linkmycom.os, "name", "nt"), \
                mock.patch.dict(os.environ, {"PSModulePath": r"C:\Program Files\PowerShell\Modules"}):
            linkmycom.scrub_windows_ps_env()
            self.assertNotIn("PSModulePath", os.environ)
        with mock.patch.object(linkmycom.os, "name", "posix"), mock.patch.dict(os.environ, {"PSModulePath": PS7}):
            linkmycom.scrub_windows_ps_env()
            self.assertEqual(os.environ["PSModulePath"], PS7)


if __name__ == "__main__":
    unittest.main()