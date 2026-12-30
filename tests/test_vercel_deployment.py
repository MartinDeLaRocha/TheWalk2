import importlib
import json
import os
import tomllib
import unittest
from pathlib import Path

import daily_app
import daily_walk
import wsgi


ROOT = Path(__file__).resolve().parents[1]


class VercelDeploymentTests(unittest.TestCase):
    def test_manifest_selects_the_wsgi_entrypoint_and_blob_sdk(self):
        manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["tool"]["vercel"]["entrypoint"], "wsgi:app")
        self.assertTrue(any(item.startswith("vercel-blob>=") for item in manifest["project"]["dependencies"]))

    def test_function_bundle_includes_the_text_dashboard_assets(self):
        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        includes = config["functions"]["wsgi.py"]["includeFiles"]
        if isinstance(includes, str):
            includes = [includes]
        self.assertIn("static/daily/**", includes)

    def test_vercel_import_skips_the_local_file_backed_default_app(self):
        previous_vercel = os.environ.get("VERCEL")
        previous_storage = os.environ.get("THEWALK_STORAGE")
        os.environ["VERCEL"] = "1"
        os.environ.pop("THEWALK_STORAGE", None)
        try:
            module = importlib.reload(daily_app)
            self.assertIsNone(module.application)
        finally:
            if previous_vercel is None:
                os.environ.pop("VERCEL", None)
            else:
                os.environ["VERCEL"] = previous_vercel
            if previous_storage is None:
                os.environ.pop("THEWALK_STORAGE", None)
            else:
                os.environ["THEWALK_STORAGE"] = previous_storage
            importlib.reload(daily_app)

    def test_wsgi_entrypoint_exports_a_callable_application(self):
        previous = os.environ.get("THEWALK_STORAGE")
        os.environ["THEWALK_STORAGE"] = "file"
        try:
            module = importlib.import_module("wsgi")
            self.assertTrue(callable(module.app))
            self.assertIs(module.application, module.app)
        finally:
            if previous is None:
                os.environ.pop("THEWALK_STORAGE", None)
            else:
                os.environ["THEWALK_STORAGE"] = previous

    def test_home_page_embeds_complete_path_and_full_route_map_reads_history(self):
        home = (ROOT / "static/daily/index.html").read_text(encoding="utf-8")
        full = (ROOT / "static/daily/full-route-map.html").read_text(encoding="utf-8")
        self.assertIn("COMPLETE PATH SINCE DAY 0", home)
        self.assertIn("/static/daily/full-route-map.html?embed=1", home)
        self.assertIn("route_history", full)
        self.assertIn("body.embed", full)

    def test_wsgi_file_storage_wires_the_free_image_loader(self):
        previous_vercel = os.environ.get("VERCEL")
        previous_storage = os.environ.get("THEWALK_STORAGE")
        os.environ.pop("VERCEL", None)
        os.environ["THEWALK_STORAGE"] = "file"
        try:
            module = importlib.reload(wsgi)
            self.assertIsNotNone(module.state_service.map_image_loader)
            self.assertIs(module.state_service.map_image_loader, daily_walk.rest_map_image_url)
        finally:
            if previous_vercel is None:
                os.environ.pop("VERCEL", None)
            else:
                os.environ["VERCEL"] = previous_vercel
            if previous_storage is None:
                os.environ.pop("THEWALK_STORAGE", None)
            else:
                os.environ["THEWALK_STORAGE"] = previous_storage
            importlib.reload(wsgi)


if __name__ == "__main__":
    unittest.main()
