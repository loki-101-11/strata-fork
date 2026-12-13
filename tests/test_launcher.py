import json
from pathlib import Path
import tempfile
import unittest

import launcher


class Profiles(unittest.TestCase):
    def test_bindings(self):
        for name, ctx, draft in (("256k", 262144, "dflash2"), ("512k", 524288, "mtp")):
            cfg = launcher.profile(name)
            self.assertEqual(cfg["context"], ctx)
            self.assertEqual(cfg["drafting"], draft)
            self.assertEqual(cfg["env"]["STRATA_KV_GROW"], "1")
            self.assertEqual(cfg["sampling"]["temperature"], 0.7)
            self.assertNotIn("api_key", cfg)
            self.assertNotIn("..", json.dumps(cfg))
        self.assertEqual(launcher.profile("256k")["env"]["STRATA_ARENA_PIN_GIB"], "none")
        launcher.verify(launcher.ROOT / "profiles/table-upmix.txt", launcher.TABLE)

    def test_private_key(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "local.key"
            self.assertEqual(launcher.read_key(key, True), launcher.read_key(key))
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            link = Path(d) / "link"
            link.symlink_to(key)
            with self.assertRaises(OSError):
                launcher.read_key(link)
            key.chmod(0o644)
            with self.assertRaises(ValueError):
                launcher.read_key(key)
            key.chmod(0o600)
            key.write_text("none")
            with self.assertRaises(ValueError):
                launcher.read_key(key)

    def test_cross_build_and_changed_binary(self):
        with tempfile.TemporaryDirectory() as d:
            build = Path(d)
            (build / "strata.profile").write_text("256k " + "0"*64)
            (build / "strata").write_text("example")
            (build / "strata").chmod(0o700)
            with self.assertRaisesRegex(ValueError, "matching build"):
                launcher.check_build(build, "512k")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                launcher.check_build(build, "256k")


if __name__ == "__main__":
    unittest.main()
