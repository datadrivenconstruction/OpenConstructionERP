# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The installed-app smoke runner (RFC 38 T17) refuses what the launcher refuses and names real projects."""

import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("smoke_path", ROOT / "smoke_path.py")
sp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sp)

HEALTHY = '{"status": "ok", "database": "ok"}'


class WaitForApp(unittest.TestCase):
    def test_a_healthy_body_passes(self):
        self.assertIsNone(sp.wait_for_app("http://x", 5, fetch=lambda _u: HEALTHY, sleep=lambda _s: None))

    def test_a_body_the_launcher_would_refuse_fails_with_its_reason(self):
        body = '{"status": "degraded", "database": "error"}'
        reason = sp.wait_for_app("http://x", 0, fetch=lambda _u: body, sleep=lambda _s: None)
        self.assertIn("database", reason)

    def test_an_app_that_never_answers_fails(self):
        def down(_u):
            raise OSError("refused")

        reason = sp.wait_for_app("http://x", 0, fetch=down, sleep=lambda _s: None)
        self.assertIn("does not answer", reason)

    def test_it_keeps_polling_until_the_app_comes_up(self):
        bodies = iter(["", HEALTHY])
        self.assertIsNone(sp.wait_for_app("http://x", 600, fetch=lambda _u: next(bodies), sleep=lambda _s: None))


class EngineCommand(unittest.TestCase):
    def test_every_engine_maps_to_a_project_the_config_declares(self):
        config = (ROOT.parent / "frontend" / sp.CONFIG).read_text(encoding="utf-8")
        declared = set(re.findall(r"name: '([a-z]+)'", config))
        self.assertTrue(set(sp.ENGINES.values()) <= declared, declared)

    def test_the_command_points_at_the_url_it_was_given(self):
        argv, env = sp.engine_command("Safari", "http://127.0.0.1:9")
        self.assertIn("--project=webkit", argv)
        self.assertEqual(env["OE_TEST_BASE_URL"], "http://127.0.0.1:9")

    def test_an_unknown_engine_is_refused(self):
        with self.assertRaises(SystemExit):
            sp.engine_command("netscape", "http://x")


if __name__ == "__main__":
    unittest.main()
