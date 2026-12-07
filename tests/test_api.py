import asyncio
import importlib
import io
import threading
import unittest
from dataclasses import replace

import httpx
from PIL import Image

from core_pjt.config import Settings


class FakeService:
    """시간이 오래 걸리는 모델 경계만 대체하고 실제 API/스레드풀은 사용한다."""
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.fail = False

    def status(self):
        return {'status': 'ok', 'device': 'cpu', 'yolo_loaded': False, 'vlm_loaded': False}

    def detect(self, image):
        if self.fail:
            raise FileNotFoundError('weights missing')
        return [{'class_id': 0, 'label': 'person', 'confidence': 0.9, 'box': [0, 0, 2, 2]}] * 2

    def describe(self, image):
        self.started.set()
        self.release.wait(3)
        return '버스 앞에 사람이 있습니다.'

    def close(self):
        pass


class ApiTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.server = importlib.import_module('core_pjt.server')
        except ModuleNotFoundError:
            raise AssertionError('API 구현이 아직 없습니다.')

    async def asyncSetUp(self):
        self.service = FakeService()
        self.settings = Settings()
        app = self.server.create_app(self.settings, self.service)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')
        buf = io.BytesIO()
        Image.new('RGB', (10, 10)).save(buf, 'JPEG')
        self.jpeg = buf.getvalue()

    async def asyncTearDown(self):
        if hasattr(self, 'service'):
            self.service.release.set()
        if hasattr(self, 'client'):
            await self.client.aclose()

    async def test_raw_image_returns_text_and_elapsed_time(self):
        response = await self.client.post('/api/yolo-detect', content=self.jpeg)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['summary'], 'person 2개')
        self.assertGreaterEqual(response.json()['elapsed_ms'], 0)

    async def test_empty_invalid_and_truncated_input_returns_400(self):
        for body in [b'', b'not a JPEG', self.jpeg[:80]]:
            for route in ['/api/yolo-detect', '/api/vlm-describe']:
                response = await self.client.post(route, content=body)
                self.assertEqual(response.status_code, 400)
                self.assertIsInstance(response.json()['error'], str)

    async def test_input_size_limit_returns_400(self):
        app = self.server.create_app(replace(self.settings, max_image_bytes=50), self.service)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/api/yolo-detect', content=self.jpeg)
        self.assertEqual(response.status_code, 400)

    async def test_missing_model_returns_actionable_error_without_killing_server(self):
        self.service.fail = True
        with self.assertLogs('core_pjt.server', level='ERROR'):
            response = await self.client.post('/api/yolo-detect', content=self.jpeg)
        self.assertEqual(response.status_code, 503)
        self.assertIn('error', response.json())
        self.assertEqual((await self.client.get('/api/health')).status_code, 200)

    async def test_health_remains_responsive_during_vlm_inference(self):
        task = asyncio.create_task(self.client.post('/api/vlm-describe', content=self.jpeg))
        try:
            for _ in range(100):
                if self.service.started.is_set():
                    break
                await asyncio.sleep(0.005)
            self.assertTrue(self.service.started.is_set())
            health = await asyncio.wait_for(self.client.get('/api/health'), timeout=0.5)
            self.assertEqual(health.status_code, 200)
            self.assertFalse(health.json()['vlm_loaded'])
        finally:
            self.service.release.set()
            response = await task
        self.assertEqual(response.json()['description'], '버스 앞에 사람이 있습니다.')


if __name__ == '__main__':
    unittest.main()
