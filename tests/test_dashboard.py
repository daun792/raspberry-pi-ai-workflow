import asyncio
import importlib
import io
import unittest
from dataclasses import replace

import httpx
from PIL import Image

from core_pjt.config import Settings
from tests.helpers import temporary_directory
from tests.test_api import FakeService


class DashboardFake(FakeService):
    def recognize_gesture(self, image, mirror=False):
        return {'hands': [], 'text': '손 없음', 'direction': 'unknown', 'mirror': mirror}

    def answer(self, user_content):
        if self.fail:
            raise RuntimeError('private path must not be exposed')
        return '{"objects":"person 2개","obstacle":false,"direction":"up","summary":"두 사람이 위를 가리킨다."}'


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            self.module = importlib.import_module('core_pjt.dashboard_server')
        except ModuleNotFoundError:
            self.fail('2회차 API 구현이 아직 없습니다.')
        self.service = DashboardFake()
        self.service.release.set()
        self.settings = Settings()
        self.app = self.module.create_app(self.settings, self.service)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')
        buffer = io.BytesIO()
        Image.new('RGB', (10, 10)).save(buffer, 'JPEG')
        self.jpeg = buffer.getvalue()

    async def asyncTearDown(self):
        if hasattr(self, 'service'):
            self.service.release.set()
        if hasattr(self, 'client'):
            await self.client.aclose()

    async def test_raw_image_provides_boxes_and_summary(self):
        response = await self.client.post('/api/yolo-detect', content=self.jpeg)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['summary'], 'person 2개')
        self.assertEqual(response.json()['objects'][0]['box'], [0, 0, 2, 2])

    async def test_vlm_does_not_fabricate_missing_obstacle_state(self):
        response = await self.client.post('/api/vlm-describe', content=self.jpeg)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {'error': 'vlm_failed'})

    async def test_image_errors_and_model_failure_use_stable_codes(self):
        for path in ['/api/yolo-detect', '/api/vlm-describe']:
            for payload, expected in [(b'', 'empty_image'), (b'bad', 'invalid_image')]:
                response = await self.client.post(path, content=payload)
                self.assertEqual((response.status_code, response.json()), (400, {'error': expected}))
        self.service.fail = True
        with self.assertLogs('core_pjt.dashboard_server', level='ERROR'):
            response = await self.client.post('/api/yolo-detect', content=self.jpeg)
        self.assertEqual((response.status_code, response.json()), (500, {'error': 'yolo_failed'}))
        self.service.describe = lambda image: '파란 버스가 오른쪽에 있습니다. 사람이 서 있습니다, 장애물 없음.'
        self.assertEqual((await self.client.post('/api/vlm-describe', content=self.jpeg)).status_code, 200)

    async def test_invalid_llm_json_types_and_empty_prompt_are_rejected(self):
        for payload in [[], None, {'prompt': None}, {'prompt': {}}, {'prompt': 'x', 'yolo_summary': []}]:
            response = await self.client.post('/api/llm-answer', content=__import__('json').dumps(payload))
            self.assertEqual((response.status_code, response.json()['error']), (400, 'invalid_json'))
        self.assertEqual((await self.client.post('/api/llm-answer', json={'prompt': ' '})).json(),
                         {'error': 'empty_prompt'})
        self.assertEqual((await self.client.post('/api/llm-answer', content='{')).status_code, 400)

    async def test_llm_response_has_fixed_shape_source_blocks_and_fingers(self):
        response = await self.client.post('/api/llm-answer', json={
            'prompt': '방향은?', 'yolo_summary': 'person 2개', 'vlm_description': '두 사람이 있다.',
            'gesture_direction': 'up', 'gesture_text': 'Victory, 가리키는 방향: 위, 손가락 2개'})
        result = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertIs(result['need_more_info'], False)
        self.assertIn('위', result['message'])
        self.assertIn('손가락 2개', result['user_content'])
        self.assertTrue(result['parsed']['ok'])

    async def test_deeply_nested_json_is_invalid_json_instead_of_server_failure(self):
        response = await self.client.post('/api/llm-answer', content=b'['*10000+b']'*10000)
        self.assertEqual((response.status_code, response.json()), (400, {'error': 'invalid_json'}))

    async def test_explicit_hand_capture_preserves_photo_and_result_in_new_files(self):
        import json
        from pathlib import Path
        with temporary_directory() as tmp:
            app = self.module.create_app(replace(self.settings, root=Path(tmp)), self.service)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                first = await client.post('/api/gesture-capture', content=self.jpeg)
                second = await client.post('/api/gesture-capture', content=self.jpeg)
                self.assertEqual(first.status_code, 200)
                self.assertNotEqual(first.json()['capture_id'], second.json()['capture_id'])
                photo = Path(tmp)/first.json()['image_file']
                self.assertEqual(photo.read_bytes(), self.jpeg)
                result = json.loads(photo.with_suffix('.json').read_text(encoding='utf8'))
                self.assertEqual(result['text'], '손 없음')
                self.assertEqual((await client.post('/api/gesture-capture', content=b'')).status_code, 400)

    async def test_static_dashboard_and_local_assets_are_served(self):
        self.assertIn('<html', (await self.client.get('/')).text.lower())
        for route in ['/mediapipe/vision_bundle.mjs', '/mediapipe/gesture_recognizer.task']:
            self.assertEqual((await self.client.get(route)).status_code, 200)
        self.assertEqual((await self.client.get('/mediapipe/missing')).status_code, 404)

    async def test_size_limit_and_health_remain_responsive(self):
        app = self.module.create_app(replace(self.settings, max_image_bytes=50), self.service)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            self.assertEqual((await client.post('/api/yolo-detect', content=self.jpeg)).status_code, 400)
        self.service.release.clear()
        task = asyncio.create_task(self.client.post('/api/vlm-describe', content=self.jpeg))
        try:
            for _ in range(100):
                if self.service.started.is_set():
                    break
                await asyncio.sleep(.005)
            self.assertTrue(self.service.started.is_set())
            response = await asyncio.wait_for(self.client.get('/api/health'), .5)
            self.assertEqual(response.status_code, 200)
        finally:
            self.service.release.set()
            await task


if __name__ == '__main__':
    unittest.main()
