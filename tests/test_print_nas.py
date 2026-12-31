from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.print_nas import plan, probe, verify


class PrintNAS(unittest.TestCase):
    def test_scope(self):
        p = plan("/mnt/models", ["192.168.70.0/24"])
        self.assertEqual(p["samba"].count("read only = no"), 1)
        self.assertNotIn("force user", p["samba"])
        catalog = p["samba"].split("[PrintCatalog]")[1]
        for field in ("read only = yes", "valid users = printread", "hosts deny = ALL",
                      "follow symlinks = no", "/library/approved"):
            self.assertIn(field, catalog)
        self.assertNotIn("printdrop", catalog)
        self.assertEqual(p["layout"]["originals"], "printindex:printdrop 2750")

    def test_bad_plan(self):
        for path in ("/", "/srv/../x", "/srv/watchkeep/shares/x", "/mnt/a\n[bad]"):
            with self.assertRaises(ValueError):
                plan(path, ["10.0.0.1/32"])
        for nets in ([], ["0.0.0.0/0"], ["8.8.8.8"], ["::1"]):
            with self.assertRaises(ValueError):
                plan("/srv/models", nets)

    def test_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            probe(root)
            self.assertFalse(list(root.iterdir()))
            result = probe(root, keep=True)
            target = root / "restore"
            shutil.copyfile(root / result["file"], target)
            self.assertEqual(verify(target, result["sha256"])["off_host_backup"], "unverified")
            target.write_bytes(bytes(65536))
            with self.assertRaises(ValueError):
                verify(target, result["sha256"])

    def test_signal_is_bounded_and_private(self):
        from scripts.print_nas import assess_scan, health
        report = dict(version=1, timestamp=2000, errors=0, status="ok")
        gib = 1024**3
        self.assertEqual(assess_scan(report, 2100, 20*gib, 50*gib), "ok")
        self.assertEqual(assess_scan(report, 10000, 20*gib, 50*gib), "stale")
        self.assertEqual(assess_scan(report, 0, 20*gib, 50*gib), "unknown")
        self.assertEqual(assess_scan(report, 2100, 9*gib, 50*gib), "low_space")
        self.assertEqual(assess_scan(report, 2100, 2*gib, 5*gib), "low_space")
        self.assertEqual(assess_scan(dict(report,errors=1), 2100, 20*gib, 50*gib), "failed")
        self.assertEqual(assess_scan(dict(report,status="running"), 2100, 20*gib, 50*gib), "running")
        self.assertEqual(assess_scan(dict(report,filename="private"), 2100, 20*gib, 50*gib), "unknown")
        self.assertEqual(health(Path("/"))["scan"], "unknown")
