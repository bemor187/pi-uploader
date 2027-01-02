"""Tests for the unsafe-archive guard in scripts/restore.sh (--check-only mode)."""

import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESTORE = os.path.join(ROOT, "scripts", "restore.sh")


def make_tgz(path, names):
    with tarfile.open(path, "w:gz") as tar:
        for name in names:
            if name.startswith("../"):
                info = tarfile.TarInfo(name=name)
                payload = b"evil\n"
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            else:
                info = tarfile.TarInfo(name=name)
                payload = b"data\n"
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))


class RestoreGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def run_guard(self, archive):
        bash = shutil.which("bash") or "bash"
        # Run from the archive's folder with a bare file name, so GNU tar (MSYS on
        # Windows) never sees a drive letter as a remote host name.
        return subprocess.run(
            [bash, RESTORE, "--check-only", os.path.basename(archive)],
            cwd=os.path.dirname(archive),
            capture_output=True,
            text=True,
        )

    def test_normal_archive_passes(self):
        archive = self.path("normal.tgz")
        make_tgz(archive, ["etc/uploader.env", "var/lib/uploader/a.db"])
        result = self.run_guard(archive)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dotdot_entry_is_refused(self):
        archive = self.path("evil.tgz")
        make_tgz(archive, ["../evil", "etc/uploader.env"])
        result = self.run_guard(archive)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refusing to restore it", result.stdout)

    def test_dotdot_entry_first_in_large_archive_is_refused(self):
        archive = self.path("large-evil.tgz")
        names = ["../evil"] + ["var/lib/uploader/f%04d" % i for i in range(3000)]
        make_tgz(archive, names)
        result = self.run_guard(archive)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refusing to restore it", result.stdout)

    def test_absolute_path_is_refused(self):
        archive = self.path("abs.tgz")
        make_tgz(archive, ["/etc/passwd", "etc/uploader.env"])
        result = self.run_guard(archive)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refusing to restore it", result.stdout)

    def test_damaged_archive_fails(self):
        archive = self.path("broken.tgz")
        with open(archive, "wb") as f:
            f.write(b"not a tar file")
        result = self.run_guard(archive)
        self.assertEqual(result.returncode, 1)
        self.assertIn("backup is damaged", result.stdout)

    def test_missing_file_fails(self):
        result = self.run_guard(self.path("missing.tgz"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no such file", result.stdout)


if __name__ == "__main__":
    unittest.main()
