"""Gate for the public marketing site in web/.

The site is the project's public face, so it gets the same discipline as
the code: generic copy only (no personal values from the scrub denylist),
a working link to the repository, the Three.js hero wired up, the brand
present, and no em dashes. Deployment config must point Vercel at web/.
"""
from __future__ import annotations

import importlib.util
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "web"
# sync_public.py is private-only tooling: it carries the scrub denylist
# and is excluded from the public tree, so on public CI it does not
# exist. Tests that need it skip there instead of failing to import.
_SYNC_PUBLIC_PATH = REPO / "scripts" / "sync_public.py"
sync_public = None
if _SYNC_PUBLIC_PATH.is_file():
    _spec = importlib.util.spec_from_file_location(
        "sync_public", _SYNC_PUBLIC_PATH)
    sync_public = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sync_public)

REPO_URL = "https://github.com/0xhackerfren/watchkeep"


def _web_text() -> str:
    parts = []
    for path in sorted(WEB.rglob("*")):
        if path.is_file() and path.suffix in {".html", ".css", ".js", ".svg", ".md"}:
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


class WebsiteTests(unittest.TestCase):
    def test_site_files_exist(self):
        for name in ("index.html", "styles.css", "main.js", "favicon.svg",
                     "README.md"):
            self.assertTrue((WEB / name).is_file(), name)

    def test_links_to_repo(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn(REPO_URL, html)
        # The private repo name must never ship on the public site
        # (split literal so this test file does not itself carry it)
        self.assertNotIn("watchkeep-home-" + "network", html)

    def test_brand_and_hero_wired(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn("WATCHKEEP", html)
        self.assertIn('id="scene"', html)
        self.assertIn("three", html.lower())

    def test_no_personal_values_on_site(self):
        if sync_public is None:
            self.skipTest("sync_public.py is not shipped in the public tree")
        self.assertEqual(sync_public.scan_text(_web_text()), [])

    def test_no_em_dashes_on_site(self):
        self.assertNotIn("\u2014", _web_text())
        self.assertNotIn("\u2013", _web_text())

    def test_vercel_deploy_config_points_at_web(self):
        config_path = REPO / "vercel.json"
        self.assertTrue(config_path.is_file())
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(config["outputDirectory"], "web")

    def test_scroll_motion_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "main.js").read_text(encoding="utf-8")
        css = (WEB / "styles.css").read_text(encoding="utf-8")
        self.assertIn("gsap.min.js", html)
        self.assertIn("ScrollTrigger.min.js", html)
        self.assertIn("lenis", html.lower())
        self.assertIn('id="progress"', html)
        self.assertIn('class="marquee"', html)
        self.assertIn("ScrollTrigger", js)
        self.assertIn("__setJourneyProg", js)
        self.assertIn("CatmullRomCurve3", js)
        self.assertIn("horde", js.lower())
        self.assertNotIn("throne", js.lower())
        self.assertIn("@keyframes marquee", css)

    def test_castle_brand(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "styles.css").read_text(encoding="utf-8")
        self.assertIn("Cinzel", html)
        self.assertIn("shield-mark", html)
        self.assertIn("#6ea8e8", css.lower())
        self.assertIn("PARAPET", html)
        self.assertIn('id="chamber"', html)
        # Text banners were removed as failed dressing; the horde now
        # spawns from a cyberspace portal instead.
        self.assertNotIn("makeTextBanner", (WEB / "main.js").read_text(encoding="utf-8"))

    def test_story_content_and_battle_scene(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "main.js").read_text(encoding="utf-8").lower()
        self.assertIn('id="problem"', html)
        self.assertIn("entropy", html.lower())
        self.assertIn("catapult", js)
        self.assertIn("defender", js)
        self.assertIn("arrow", js)
        # Horde materializes out of cyberspace rain; journey pacing is
        # remapped so scenes align with sections (not all spiral)
        self.assertIn("raindata", js)
        self.assertIn("remapjourney", js)
        self.assertIn("spawn", js)
        self.assertIn("portalmat", js)
        self.assertNotIn("3dffa0", _web_text().lower())

    def test_positioning_private_cloud_not_home_lab(self):
        # Positioning: private clouds evolving to enterprise grade,
        # never framed as a home-lab solution.
        html = (WEB / "index.html").read_text(encoding="utf-8").lower()
        readme = (REPO / "README.md").read_text(encoding="utf-8").lower()
        self.assertIn("undefended", html)
        self.assertIn("enterprise", html)
        self.assertNotIn("home lab", html)
        self.assertIn("undefended", readme)
        self.assertNotIn("home lab", readme)

    def test_public_staging_includes_web(self):
        if sync_public is None:
            self.skipTest("sync_public.py is not shipped in the public tree")
        self.assertTrue(sync_public._included("web/index.html"))
        self.assertTrue(sync_public._included("web/main.js"))
        # Release packaging ships too: its contract tests read these
        # paths, so the public tree must carry them or public CI is red.
        self.assertTrue(sync_public._included("Dockerfile"))
        self.assertTrue(sync_public._included("compose.yaml"))
        self.assertTrue(sync_public._included(".github/workflows/release.yml"))
        self.assertTrue(sync_public._included("ct/watchkeep.sh"))
        self.assertTrue(sync_public._included("install/watchkeep-install.sh"))

    def test_social_launch_meta(self):
        # Link unfurls are the launch: a shared URL must render the
        # castle card on X, Slack, Discord and Reddit, not bare text.
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('property="og:image"', html)
        self.assertIn('name="twitter:card"', html)
        self.assertIn("summary_large_image", html)
        self.assertIn('name="theme-color"', html)
        self.assertIn("#070b12", html)
        self.assertIn("SoftwareApplication", html)
        match = re.search(r'property="og:image" content="([^"]+)"', html)
        self.assertIsNotNone(match)
        self.assertTrue(match.group(1).startswith("https://"))
        self.assertTrue((WEB / Path(match.group(1)).name).is_file())

    def test_readme_launch_first_screen(self):
        # The README first screen carries the proof: CI badge, the
        # visual, and the current tool count (kept honest vs the MCP
        # surface; scripts/mcp_stdio_check.py is the count authority).
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("actions/workflows/ci.yml/badge.svg", readme)
        self.assertIn("web/og-image", readme)
        self.assertNotIn("28 read tools", readme)
        self.assertNotIn("(28 tools)", readme)
        self.assertIn("34 read tools", readme)
        self.assertIn("(34 tools)", readme)


if __name__ == "__main__":
    unittest.main()
