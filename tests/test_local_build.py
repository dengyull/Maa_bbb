"""本地 Windows 包的首次启动不能用正式版覆盖测试资源。"""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1] / "tools"


class LocalBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "install/config/config.json"
        for name in ("resource", "tasks"):
            (self.root / "assets" / name).mkdir(parents=True)
        (self.root / "assets/interface.json").write_text("{}", encoding="utf-8")

    def install(self, version, system="win"):
        with (patch.object(sys, "argv", ["install.py", version, system, "x64"]),
              patch.object(sys, "path", [str(TOOLS), *sys.path])):
            installer = runpy.run_path(str(TOOLS / "install.py"))
        install = installer["install_resource"]
        with patch.dict(install.__globals__, working_dir=self.root,
                        install_path=self.root / "install", configure_ocr_model=lambda: None):
            install()

    def test_fresh_local_package_disables_updates_and_startup(self):
        self.install("v1.13.24-local.ec35224")
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8")), {
            "Update": {"auto_update": False},
            "Bundle": {"bundle_auto_update": False},
            "General": {"run_after_startup": False, "run_after_startup_arg": False},
        })

    def test_local_sync_preserves_existing_settings(self):
        self.config.parent.mkdir(parents=True)
        existing = {"General": {"run_after_startup": True}, "Update": {
            "auto_update": True, "resource_update_channel": 2}}
        self.config.write_text(json.dumps(existing), encoding="utf-8")
        self.install("v1.13.6-local-elysian")
        result = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(result["General"]["run_after_startup"])
        self.assertEqual(result["Update"]["resource_update_channel"], 2)
        self.assertFalse(result["Update"]["auto_update"])

    def test_release_or_non_windows_build_does_not_seed_mfw_config(self):
        for version, system in (("v1.13.24", "win"), ("v1.13.24-beta.1", "win"),
                                ("v1.13.24-local.example", "linux")):
            with self.subTest(version=version, system=system):
                self.install(version, system)
                self.assertFalse(self.config.exists())
