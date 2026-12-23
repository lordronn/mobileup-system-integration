"""Launcher regression tests. Never contact the user's Docker daemon."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stand


class StandProjects(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    @staticmethod
    def project(name):
        with patch.object(stand.subprocess, "run") as docker:
            stand.compose(name, "ps")
            args = docker.call_args.args[0]
        return args[args.index("-p") + 1]

    def test_fresh_copies_are_isolated_and_repeat_init_preserves_identity(self):
        for name in ("demo", "check", "load-test"):
            projects = []
            for port in (19080, 19180):
                copy = self.root / name / str(port)
                copy.mkdir(parents=True)
                with patch.object(stand, "ROOT", copy):
                    stand.initialize(name, port)
                    first = self.project(name)
                    original = stand.config_path(name).read_bytes()
                    stand.initialize(name, port + 10)
                    self.assertTrue(original == stand.config_path(name).read_bytes())
                    self.assertEqual(first, self.project(name))
                    projects.append(first)
            self.assertNotEqual(*projects)

    def test_existing_projects_keep_their_volumes(self):
        with patch.object(stand, "ROOT", self.root):
            for name, expected in (("demo", "mobileup-cert"), ("check", "mobileup-cert-check")):
                stand.initialize(name)
                path = stand.config_path(name)
                lines = path.read_text().splitlines(keepends=True)
                path.write_text("".join(line for line in lines if not line.startswith("INSTANCE_ID=")))
                stand.initialize(name)
                self.assertEqual(self.project(name), expected)

    def test_invalid_or_duplicate_instance_id_never_reaches_docker(self):
        with patch.object(stand, "ROOT", self.root), patch.object(stand.subprocess, "run") as docker:
            stand.initialize("demo")
            path = stand.config_path("demo")
            settings = path.read_text().splitlines(keepends=True)
            base = "".join(line for line in settings if not line.startswith("INSTANCE_ID="))
            for invalid in ("", "../other", "bad", "a" * 16 + "\nINSTANCE_ID=" + "b" * 16):
                path.write_text(base + "INSTANCE_ID=" + invalid + "\n")
                with self.assertRaises(SystemExit):
                    stand.compose("demo", "stop")
            docker.assert_not_called()
