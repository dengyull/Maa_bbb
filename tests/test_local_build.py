"""检查 Windows 正式版与本地测试包的更新配置。"""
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
            "Update": {"auto_update": False, "force_github": True, "resource_update_channel": 2},
            "Compatibility": {"multi_resource_adaptation": False},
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

    def test_release_checks_only_the_fork_stable_channel(self):
        import jsonc

        interface = jsonc.loads((TOOLS.parent / "assets/interface.json").read_text(encoding="utf-8"))
        self.assertEqual(interface["github"], "https://github.com/dengyull/Maa_bbb")
        self.assertNotIn("mirrorchyan_rid", interface)
        self.assertNotIn("mirrorchyan_multiplatform", interface)
        self.install("v1.14.1")
        result = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(result["Update"], {
            "auto_update": True, "force_github": True, "resource_update_channel": 2,
        })
        self.assertFalse(result["Compatibility"]["multi_resource_adaptation"])
        self.assertFalse(result["Bundle"]["bundle_auto_update"])

    def test_release_respects_opt_out(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"Update": {"auto_update": false}}', encoding="utf-8")
        self.install("v1.14.2")
        self.assertFalse(json.loads(self.config.read_text(encoding="utf-8"))["Update"]["auto_update"])

    def test_beta_does_not_replace_test_resources(self):
        self.install("v1.14.1-beta.1")
        self.assertFalse(json.loads(self.config.read_text(encoding="utf-8"))["Update"]["auto_update"])

    def test_non_windows_build_does_not_seed_mfw_config(self):
        self.install("v1.14.1", "linux")
        self.assertFalse(self.config.exists())
