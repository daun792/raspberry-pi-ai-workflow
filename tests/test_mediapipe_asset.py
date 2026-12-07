import unittest
from pathlib import Path
from starlette.routing import Mount
from core_pjt.dashboard_server import create_app
from core_pjt.config import Settings

class MediaPipeAssetTests(unittest.TestCase):
    def test_mjs_served_with_javascript_content_type(self):
        settings = Settings.from_env()
        app = create_app(settings)
        mount = next(route for route in app.routes if isinstance(route, Mount) and route.path == '/mediapipe')
        asset = settings.web_assets_path / 'vision_bundle.mjs'
        self.assertTrue(asset.is_file())
        response = mount.app.file_response(str(asset), asset.stat(), {'method': 'GET', 'headers': []})
        self.assertIn(response.headers['content-type'].split(';')[0], ('text/javascript', 'application/javascript'))

    def test_stale_cached_module_etag_gets_fresh_javascript(self):
        settings = Settings.from_env()
        app = create_app(settings)
        mount = next(route for route in app.routes if isinstance(route, Mount) and route.path == '/mediapipe')
        asset = settings.web_assets_path / 'vision_bundle.mjs'
        initial = mount.app.file_response(str(asset), asset.stat(), {'method': 'GET', 'headers': []})
        etag = initial.headers['etag'].encode('ascii')
        cached = mount.app.file_response(str(asset), asset.stat(), {'method': 'GET', 'headers': [(b'if-none-match', etag)]})
        self.assertEqual(cached.status_code, 200)
        self.assertIn(cached.headers['content-type'].split(';')[0], ('text/javascript', 'application/javascript'))

if __name__ == '__main__':
    unittest.main()
