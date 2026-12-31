"""Exercise the distribution and console script from outside the source tree."""

import email
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import venv
import zipfile
from pathlib import Path

from tests import FORBIDDEN_POLICY, OVERLAY, ROOT, seed_permissions
from gongyu import __version__, assets
from gongyu.assets import CATALOG


class WheelTests(unittest.TestCase):
    def test_wheel_inputs_are_exact_catalog_files(self):
        self.assertIn("herdr/templates/kimi.md.template", CATALOG)
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        includes = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
        self.assertEqual(includes, {name: "gongyu/_assets/" + name for name in CATALOG})

    def test_sdist_to_wheel_and_isolated_console(self):
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch).resolve()
            self.assertFalse(work.is_relative_to(ROOT))
            out = work / "artifacts"
            out.mkdir()
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
            for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
                env.pop(key, None)

            def invoke(*args, expected=0, runtime=False):
                process = subprocess.run(list(map(str, args)), cwd=work, env=isolated if runtime else env,
                                         capture_output=True, timeout=180, encoding="utf-8", errors="replace")
                self.assertEqual(process.returncode, expected, process.stdout + process.stderr)
                return process.stdout

            distribution = f"gongyu-{__version__}"
            sdist = out / f"{distribution}.tar.gz"
            wheel = out / f"{distribution}-py3-none-any.whl"
            if importlib.util.find_spec("build"):
                invoke(sys.executable, "-m", "build", "--sdist", "--outdir", out, ROOT)
                shutil.unpack_archive(sdist, work / "source")
                invoke(sys.executable, "-m", "build", "--wheel", "--outdir", out, work / "source" / distribution)
            else:
                uv = shutil.which("uv")
                self.assertIsNotNone(uv, "Install uv or the Python build frontend for distribution tests")
                invoke(uv, "build", "--python", sys.executable, "--sdist", "--out-dir", out, ROOT)
                invoke(uv, "build", "--python", sys.executable, "--wheel", "--out-dir", out, sdist)

            with tarfile.open(sdist) as archive:
                members = {m.name for m in archive.getmembers() if m.isfile()}
                for name in (*CATALOG, "src/gongyu/schema-v2.sql", "tests/test_wheel.py", ".gitattributes", "AGENTS.md", "pyproject.toml", "LICENSE"):
                    self.assertIn(f"{distribution}/{name}", members)
                for key in CATALOG:
                    with archive.extractfile(f"{distribution}/{key}") as asset:
                        self.assertEqual(asset.read(), (ROOT / key).read_bytes(), key)
            with zipfile.ZipFile(wheel) as archive:
                prefix = "gongyu/_assets/"
                self.assertEqual({p.removeprefix(prefix) for p in archive.namelist() if p.startswith(prefix)}, set(CATALOG))
                for key in CATALOG:
                    self.assertEqual(archive.read(prefix + key), (ROOT / key).read_bytes())
                meta = email.message_from_bytes(archive.read(f"{distribution}.dist-info/METADATA"))
                self.assertEqual(meta["Requires-Python"], ">=3.11")
                self.assertEqual(meta.get_all("Requires-Dist"), ["rich>=13.7"])
                self.assertIn("gongyu/py.typed", archive.namelist())
                self.assertEqual(archive.read("gongyu/schema-v2.sql"), (ROOT / "src/gongyu/schema-v2.sql").read_bytes())

            environment = work / "venv"
            venv.EnvBuilder(with_pip=True).create(environment)
            bindir = environment / ("Scripts" if os.name == "nt" else "bin")
            python = bindir / ("python.exe" if os.name == "nt" else "python")
            gongyu = bindir / ("gongyu.exe" if os.name == "nt" else "gongyu")
            invoke(python, "-I", "-m", "pip", "install", "--no-index", "--no-deps", wheel)
            tools = work / "bin"
            tools.mkdir()
            if os.name == "nt":
                # A native fixture launcher avoids cmd.exe. Python runs the execpolicy
                # fixture in the subprocess working directory.
                shutil.copyfile(python, bindir / "codex.exe")
                (work / "execpolicy").write_text(f"print({FORBIDDEN_POLICY.decode('ascii')!r})\n", encoding="utf-8")
            else:
                stub = tools / "codex"
                stub.write_bytes(b"#!/bin/sh\n"
                                 b'if [ "$1" = execpolicy ]; then echo \'' + FORBIDDEN_POLICY + b"';\n"
                                 b"else echo codex-cli 0.177.4; fi\n")
                stub.chmod(0o755)
            home = work / "owner"
            home.mkdir()
            seed_permissions(home / ".codex", "codex")
            initial = set(home.rglob("*"))
            isolated = dict(env, PATH=os.pathsep.join(map(str, (tools, bindir))), HOME=str(home), USERPROFILE=str(home))
            isolated.pop("PYTHONDONTWRITEBYTECODE", None)
            for key in ("CODEX_HOME", "COPILOT_HOME", "HERDR_APP_HOME", "APPDATA", "PYTHONPYCACHEPREFIX"):
                isolated.pop(key, None)
            origin = invoke(python, "-I", "-c", "import gongyu; print(gongyu.__file__)", runtime=True)
            self.assertTrue(Path(origin.strip()).resolve().is_relative_to(environment))
            self.assertEqual(invoke(gongyu, "--version", runtime=True).strip(), f"gongyu {__version__}")
            self.assertIn("doctor", invoke(python, "-I", "-m", "gongyu", "--help", runtime=True))

            def report(cmd, *args, expected=0):
                flags = [] if cmd == "show" else ["--home", home]
                raw = invoke(gongyu, cmd, *args, *flags, "--json", expected=expected, runtime=True)
                data = json.loads(raw)
                command_path = f"{cmd} {args[0]}" if cmd == "lead" else cmd
                self.assertEqual((data["schema_version"], data["command"], data["version"], data["exit_code"]),
                                 (5, command_path, __version__, expected))
                return data

            self.assertEqual(len(report("show")["assets"]), len(CATALOG))
            for key in CATALOG:
                if key.startswith("herdr/templates/"):
                    self.assertEqual(report("show", key)["content"].encode("utf-8"), assets.read(key))
            self.assertEqual(report("show", "roles/tech-lead.md")["content"], (ROOT / "roles/tech-lead.md").read_text(encoding="utf-8"))
            probe = ROOT / "skills/harness-probe/SKILL.md"
            self.assertEqual(report("show", "harness-probe")["content"], probe.read_text(encoding="utf-8"))
            self.assertTrue(invoke(gongyu, "show", "docs/setup.md", runtime=True).startswith("# Setup"))
            report("show", "../README.md", expected=2)
            report("apply", "--check", "--dry-run", expected=2)
            report("apply", "--manuals", "generate", expected=2)
            self.assertEqual(report("doctor")["summary"]["state"], "fresh")
            self.assertIn("Status: Not installed (fresh)", invoke(gongyu, "doctor", "--home", home, runtime=True))
            report("doctor", "--strict", expected=1)
            report("apply", "--check", expected=1)
            report("apply", "--dry-run")
            self.assertEqual(set(home.rglob("*")), initial)
            version_flags = ("--harness-version", "0.177.4") if os.name == "nt" else ()
            assignment = report("assign", "--harness", "codex", "--role", "code-review",
                                "--task-id", "fixture", "--model", "example", "--effort", "default",
                                "--trust-level", "trusted", *version_flags)["assignment"]
            self.assertEqual(assignment["harness_version"], "0.177.4")
            self.assertEqual(report("status")["assignments"][0]["attempt_id"], assignment["attempt_id"])
            self.assertEqual(report("doctor")["ledger"]["open_attempts"], 1)
            self.assertEqual(report("apply")["legacy_manuals"], [])
            self.assertEqual((home / ".agents/skills/harness-probe/SKILL.md").read_bytes(), probe.read_bytes())
            record = json.loads((home / ".agents/gongyu.json").read_bytes())
            self.assertEqual(record["schema_version"], 2)
            self.assertNotIn("manuals", record)
            self.assertEqual(report("doctor")["summary"]["state"], "needs-onboarding")
            (home / ".agents/local/tech-lead.md").write_bytes(OVERLAY.encode())
            self.assertEqual(report("doctor")["summary"]["state"], "needs-apply")
            report("apply")
            self.assertEqual(report("apply", "--check")["summary"]["planned_writes"], 0)
            lead = report("lead", "set", "--actor", "owner", "--harness", "codex",
                          "--route", "default", "--model", "example", "--effort", "default")["leads"]
            self.assertEqual(report("lead", "list")["leads"], lead)
            self.assertTrue(report("doctor", "--strict")["summary"]["converged"])
            role = home / ".codex/tech-lead.config.toml"
            preview = report("uninstall", "--dry-run")
            self.assertGreater(preview["summary"]["planned_removals"], 0)
            self.assertTrue(role.is_file())
            self.assertEqual(report("uninstall")["actions"], preview["actions"])
            self.assertFalse(role.exists())
            self.assertEqual({p.name for p in (home / ".agents").iterdir()}, {"local"})
            self.assertEqual((home / ".agents/local/tech-lead.md").read_bytes(), OVERLAY.encode())
            self.assertEqual(report("doctor")["summary"]["state"], "fresh")
            self.assertFalse(list(home.rglob("__pycache__")))
