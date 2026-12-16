"""Only temporary Codex homes and offline CLI calls are used here."""

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PYTHON = [sys.executable, "-I", "-B", "-X", "utf8"]


class CodexInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="hri 安装 ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "Codex Home"
        self.target = self.home / "skills/harmony-ri"
        self.source = self.base / "source"
        for filename in ("scripts/install-codex.py", "hri", "hri.cmd", "hri.py"):
            dest = self.source / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / filename, dest)
        shutil.copytree(ROOT / "skills/harmony-ri", self.source / "skills/harmony-ri")
        shutil.copytree(ROOT / "harmony_ri", self.source / "harmony_ri")
        self.installer = self.source / "scripts/install-codex.py"
        self.env = dict(
            os.environ,
            CODEX_HOME=str(self.home),
            HOME=str(self.base),
            USERPROFILE=str(self.base),
            HRI_PYTHON=sys.executable,
            HARMONY_HDC=str(self.base / "no-hdc"),
            HARMONY_RI_HOME=str(self.base / "no-device-output"),
            HARMONY_DEVICE_HOME=str(self.base / "no-device-locks"),
        )

    def command(self, argv, *, success=True, stdin=None):
        result = subprocess.run(
            argv, cwd=self.base, env=self.env, input=stdin,
            capture_output=True, encoding="utf-8", timeout=15,
        )
        if not success:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def install(self, *args, success=True):
        return self.command([*PYTHON, self.installer, *args], success=success)

    def test_dry_run_explicit_home_and_remove(self):
        self.assertEqual(self.install("--remove")["action"], "absent")
        self.assertTrue(self.install("--dry-run")["dry_run"])
        self.assertFalse(self.home.exists())
        other = self.base / "other"
        args = ["--codex-home", other]
        result = self.install(*args)
        self.assertEqual(result["action"], "install")
        self.assertFalse(self.home.exists())
        target = other / "skills/harmony-ri"
        sibling = other / "skills/keep"
        sibling.write_bytes(b"mine")
        self.assertEqual(self.install(*args)["action"], "unchanged")
        self.assertTrue(self.install(*args, "--remove", "--dry-run")["dry_run"])
        self.assertTrue((target / "SKILL.md").is_file())
        self.assertEqual(self.install(*args, "--remove")["action"], "remove")
        self.assertFalse(target.exists())
        self.assertEqual(sibling.read_bytes(), b"mine")

    def test_standalone_cli_after_moving_source(self):
        (self.source / "harmony_ri/local.py").write_text("raise AssertionError")
        self.install()
        self.source.rename(self.base / "moved")
        scripts = self.target / "scripts"
        self.assertFalse((scripts / "harmony_ri/local.py").exists())
        self.assertTrue((self.target / "agents/openai.yaml").is_file())
        self.assertTrue((scripts / "hri.cmd").is_file())
        cli = [*PYTHON, scripts / "hri.py", "--json"]
        if shutil.which("bash") and (os.name != "nt" or os.environ.get("MSYSTEM")):
            cli = ["bash", (scripts / "hri").as_posix(), "--json"]
        catalog = self.command([*cli, "catalog", "--name", "swipe"])
        self.assertEqual(catalog["data"][0]["name"], "swipe")
        preview = self.command([*cli, "--device", "dev-0123456789ab", "swipe", "--direction", "right"])
        self.assertTrue(preview["data"]["preview"])
        self.assertFalse(preview["data"]["device_contacted"])
        self.assertRegex(preview["data"]["plan_id"], r"^[a-f0-9]{64}$")
        scene = {"name": "offline", "steps": [{"op": "swipe", "direction": "left"}]}
        result = self.command([*cli, "run", "--file", "-"], stdin=json.dumps(scene))
        self.assertEqual(result["data"]["operations"], ["swipe"])
        self.assertFalse((self.base / "no-device-output").exists())
        self.assertFalse((self.base / "no-device-locks").exists())
        self.assertFalse(list(scripts.rglob("__pycache__")))

    def test_update_and_interrupted_swap(self):
        self.install()
        original = (self.target / "SKILL.md").read_bytes()
        changed = original + b"\nUpdated.\n"
        (self.source / "skills/harmony-ri/SKILL.md").write_bytes(changed)
        self.assertEqual(self.install("--dry-run")["action"], "update")
        self.assertEqual((self.target / "SKILL.md").read_bytes(), original)
        rename = Path.rename

        def fail_once(path, destination):
            if path.name == "new":
                raise OSError("simulated swap failure")
            return rename(path, destination)

        manage = runpy.run_path(str(self.installer))["manage"]
        with patch.object(Path, "rename", fail_once), self.assertRaisesRegex(OSError, "simulated"):
            manage(self.home)
        self.assertEqual((self.target / "SKILL.md").read_bytes(), original)
        self.assertEqual(self.install()["action"], "update")
        self.assertEqual((self.target / "SKILL.md").read_bytes(), changed)
        self.assertEqual(self.install()["action"], "unchanged")

    def test_unmanaged_or_modified_skill_is_preserved(self):
        self.target.mkdir(parents=True)
        user_file = self.target / "SKILL.md"
        user_file.write_bytes(b"user skill")
        for args in ([], ["--dry-run"], ["--remove"]):
            self.install(*args, success=False)
            self.assertEqual(user_file.read_bytes(), b"user skill")
        user_file.unlink()
        self.target.rmdir()
        self.install()
        for path in (user_file, self.target / "scripts/hri.py", self.target / "notes.txt",
                     self.target / ".harmony-ri-install.json"):
            with self.subTest(path=path.name):
                old = path.read_bytes() if path.exists() else None
                path.write_bytes(b"user changes")
                for args in ([], ["--remove"]):
                    self.install(*args, success=False)
                    self.assertEqual(path.read_bytes(), b"user changes")
                if old is None:
                    path.unlink()
                else:
                    path.write_bytes(old)

    def test_linked_skills_or_runtime_are_preserved(self):
        self.home.mkdir()
        outside = self.base / "outside"
        outside.mkdir()
        link = self.home / "skills"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.install(success=False)
        self.assertEqual(list(outside.iterdir()), [])
        link.unlink()
        self.install()
        entry = self.target / "scripts/hri.py"
        real = outside / "entry.py"
        entry.rename(real)
        entry.symlink_to(real)
        self.install("--remove", success=False)
        self.assertTrue(entry.is_symlink())
        self.assertTrue(real.exists())


if __name__ == "__main__":
    unittest.main()
