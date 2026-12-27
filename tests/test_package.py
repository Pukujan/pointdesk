"""Check both release layouts with temporary files. No GUI process is started."""
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bundle import package


class Packaging(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        (self.root / "README.md").write_bytes(b"README")
        (self.root / "LICENSE").write_bytes(b"Apache License")
        for name in ("pointdesk.pyz", "pointdesk-native", "pointdesk-native.exe", "PointDesk.exe", "scratch"):
            (self.dist / name).write_bytes(name.encode())
        self.app_files = ["Info.plist", "MacOS/PointDesk", "Resources/PointDesk.icns",
                          "_CodeSignature/CodeResources"]
        for name in self.app_files:
            path = self.dist / "PointDesk.app/Contents" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            if name == "MacOS/PointDesk":
                path.chmod(0o755)

    def test_mac_includes_complete_app(self):
        archive = package(self.root, self.dist, windows=False)
        self.assertEqual(archive.name, "pointdesk-macos-universal.zip")
        with zipfile.ZipFile(archive) as bundle:
            prefix = "pointdesk/PointDesk.app/Contents/"
            self.assertEqual(bundle.read("pointdesk/LICENSE"), b"Apache License")
            expected = {"pointdesk/LICENSE", "pointdesk/pointdesk.pyz", "pointdesk/pointdesk-native", "pointdesk/README.md"}
            self.assertEqual(set(bundle.namelist()), expected | {prefix + name for name in self.app_files})
            for name in self.app_files:
                self.assertEqual(bundle.read(prefix + name), name.encode())
            if os.name == "posix":
                mode = bundle.getinfo(prefix + "MacOS/PointDesk").external_attr >> 16
                self.assertTrue(mode & 0o100)

    def test_windows_includes_tray_and_runtime(self):
        archive = package(self.root, self.dist, windows=True)
        self.assertEqual(archive.name, "pointdesk-windows-x64.zip")
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(bundle.read("pointdesk/LICENSE"), b"Apache License")
            self.assertEqual(set(bundle.namelist()), {
                "pointdesk/LICENSE",
                "pointdesk/pointdesk.pyz", "pointdesk/pointdesk-native.exe",
                "pointdesk/PointDesk.exe", "pointdesk/README.md",
            })
