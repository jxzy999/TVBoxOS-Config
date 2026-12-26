"""Exercise both POSIX launchers without Android, a downloaded snapshot, or network I/O."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
# Only emulate process creation and the file prerequisites checked by the wrapper.
PYTHON = """
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ['COMMAND_LOG'], 'a') as output:
    output.write(json.dumps(args) + '\\n')
if args[0] == '-c':
    sys.exit(1 if os.getenv('FAIL_STAGE') == 'lxml' else 0)
name = args[1]
if name == 'audit_tools.collect':
    work = Path(args[args.index('--out') + 1])
    for path in ('upstream/duo.json','packages.json','unix-probe/summary.json',
                 'unix-probe/hls.json','shortlist/summary.json'):
        (work/path).parent.mkdir(parents=True,exist_ok=True)
        (work/path).touch()
if name == 'audit_tools.origin_probe' and '--fetch-configs' in args:
    name = 'configs'
if name == os.getenv('FAIL_STAGE'):
    sys.exit(1)
"""


class UnixLaunchers(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.work = self.root / "private run"
        self.log = self.root / "commands"
        for name, content in [
            ("python3", "#!" + sys.executable + "\n" + PYTHON),
            ("sleep", "#!/bin/sh\nexit 0\n"),
        ]:
            executable = self.root / name
            executable.write_text(content)
            executable.chmod(0o700)

    def launch(self, mode="1", failure="", wrapper="unix_run"):
        env = {
            "PATH": f"{self.root}:/bin:/usr/bin",
            "COMMAND_LOG": str(self.log),
            "FAIL_STAGE": failure,
        }
        if mode is not None:
            env["PLUGINS"] = mode
        result = subprocess.run(
            ["sh", str(ROOT / f"audit_tools/{wrapper}.sh"), "--online", str(self.work)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        calls = (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )
        return result, [call for call in calls if call[0] == "-m"]

    def test_default_preserves_base_workflow(self):
        result, calls = self.launch(None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][1], "audit_tools.shortlist")
        self.assertFalse((self.work / "plugins.tsv").exists())

    def test_append_checks_and_summary_without_dependencies(self):
        result, calls = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [a[1] for a in calls[-6:]],
            [
                "audit_tools." + name
                for name in (
                    "extra_vod",
                    "origin_probe",
                    "unix_bili",
                    "template_probe",
                    "origin_probe",
                    "unix_results",
                )
            ],
        )
        self.assertTrue(all("--online" in a for a in calls[-6:-1]))
        self.assertIn("--fetch-configs", calls[-5])
        self.assertTrue(all(str(self.work / "configs") in a for a in calls[-5:-1]))
        self.assertEqual(
            calls[-1][2:], [str(self.work), str(self.work / "unix-results")]
        )
        self.assertFalse(any("--dependencies" in a or "--literals" in a for a in calls))
        # Existing stage evidence is not overwritten by appending a second time.
        again, after = self.launch(wrapper="unix_plugins")
        self.assertNotEqual(again.returncode, 0)
        self.assertEqual(calls, after)

    def test_failed_module_keeps_independent_checks_and_summary(self):
        result, calls = self.launch(failure="audit_tools.extra_vod")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-1][1], "audit_tools.unix_results")
        report = (self.work / "plugins.tsv").read_text()
        self.assertIn("extra-vod\tFAILED", report)
        self.assertIn("origins\tOK", report)
        self.assertIn("unix-results\tOK", report)

    def test_missing_configuration_never_used(self):
        result, calls = self.launch(failure="configs")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-1][1], "audit_tools.unix_results")
        self.assertEqual(calls[-2][1], "audit_tools.origin_probe")
        self.assertNotIn("--configs", calls[-2])
        self.assertEqual(
            (self.work / "plugins.tsv").read_text().count("SKIPPED_CONFIGS"), 2
        )

    def test_missing_lxml_only_affects_template(self):
        result, calls = self.launch(failure="lxml")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any("audit_tools.template_probe" in a for a in calls))
        self.assertEqual(calls[-1][1], "audit_tools.unix_results")
        self.assertIn(
            "templates\tMISSING_LXML", (self.work / "plugins.tsv").read_text()
        )

    def test_reject_typo_before_collection(self):
        result, calls = self.launch("yes")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(calls, [])

    def test_base_rejection_only_summarises_collected_inventory(self):
        result, calls = self.launch(failure="audit_tools.unix_probe")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-2][1], "audit_tools.unix_probe")
        self.assertEqual(calls[-1][1], "audit_tools.unix_results")
        self.assertNotIn("--online", calls[-1])
        self.assertIn(
            "audit_tools.unix_probe\tFAILED", (self.work / "plugins.tsv").read_text()
        )
