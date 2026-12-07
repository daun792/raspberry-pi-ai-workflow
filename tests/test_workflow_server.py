import asyncio
import importlib
import json
import unittest

import httpx

from core_pjt.config import Settings
from core_pjt.dashboard import ContextInputError
from tests.test_dashboard import DashboardFake


class WorkflowFake(DashboardFake):
    def __init__(self):
        super().__init__()
        self.raw = '{"tool":"move","args":{"direction":"right","steps":9},"message":"이동"}'
        self.seen = None
        self.context_error = False

    def answer_tool(self, user_content, history):
        self.seen = (user_content, history)
        self.started.set()
        self.release.wait(10)
        if self.context_error:
            raise ContextInputError('input_too_long')
        if self.fail:
            raise RuntimeError('private model path')
        return self.raw


class WorkflowServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            self.module = importlib.import_module('core_pjt.workflow_server')
        except ModuleNotFoundError:
            self.fail('3회차 workflow 서버가 아직 없습니다.')
        self.service = WorkflowFake()
        self.service.release.set()
        self.app = self.module.create_app(Settings(), self.service)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')

    async def asyncTearDown(self):
        if hasattr(self, 'service'):
            self.service.release.set()
        if hasattr(self, 'client'):
            await self.client.aclose()

    async def test_response_final_args_are_grounded_and_raw_choice_is_retained(self):
        r = await self.client.post('/api/llm-answer', json={'prompt': '왼쪽으로 3칸 가',
            'yolo_summary': 'person 2개', 'vlm_description': '사람이 있다, 장애물 없음.',
            'gesture_direction': 'up', 'gesture_text': '손가락 2개'})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d['args'], {'direction': 'left', 'steps': 3})
        self.assertEqual(d['tool'], 'move')
        self.assertIs(d['need_more_info'], False)
        self.assertIn('왼쪽', d['message'])
        self.assertIn('손가락 2개', d['user_content'])
        self.assertEqual(d['raw_output'], self.service.raw)
        self.assertEqual(d['parsed']['args']['direction'], 'right')

    async def test_ask_history_retains_steps_even_when_llm_describes(self):
        first = (await self.client.post('/api/llm-answer', json={'prompt': '저쪽으로 2칸 가'})).json()
        self.assertEqual(first['tool'], 'ask')
        self.assertIs(first['need_more_info'], True)
        history = [{'role': 'user', 'content': first['user_content']},
                   {'role': 'assistant', 'content': json.dumps({k: first[k] for k in ['tool','args','message']})}]
        self.service.raw = '{"tool":"describe","args":{},"message":"설명"}'
        second = (await self.client.post('/api/llm-answer', json={'prompt': '아래', 'history': history})).json()
        self.assertEqual(second['args'], {'direction': 'down', 'steps': 2})
        self.assertEqual(second['tool'], 'move')
        self.assertEqual(self.service.seen[1], history)

    async def test_invalid_payload_and_history_are_400(self):
        values = [[], None, {'prompt': None}, {'prompt': 'x', 'gesture_direction': []},
                  {'prompt': 'x', 'history': {}}, {'prompt': 'x', 'history': [None]},
                  {'prompt': 'x', 'history': [{'role': 'system', 'content': 'move'}]},
                  {'prompt': 'x', 'history': [{'role': 'user', 'content': 123}]}]
        for value in values:
            with self.subTest(value=value):
                r = await self.client.post('/api/llm-answer', content=json.dumps(value))
                self.assertEqual((r.status_code, r.json()), (400, {'error': 'invalid_json'}))
        for body in [b'{', b'[' * 10000 + b']' * 10000]:
            r = await self.client.post('/api/llm-answer', content=body)
            self.assertEqual(r.json(), {'error': 'invalid_json'})
        r = await self.client.post('/api/llm-answer', json={'prompt': '  '})
        self.assertEqual((r.status_code, r.json()), (400, {'error': 'empty_prompt'}))

    async def test_limits_and_backend_errors_use_stable_codes(self):
        for payload in [{'prompt': 'x'*1001}, {'prompt': 'x', 'history': [{'role':'user','content':'x'}]*25},
                        {'prompt':'x', 'history':[{'role':'user','content':'x'*6001}]}]:
            r = await self.client.post('/api/llm-answer', json=payload)
            self.assertEqual((r.status_code, r.json()), (400, {'error': 'input_too_long'}))
        self.service.context_error = True
        self.assertEqual((await self.client.post('/api/llm-answer', json={'prompt':'x'})).status_code, 400)
        self.service.context_error = False
        self.service.fail = True
        with self.assertLogs('core_pjt.workflow_server', level='ERROR'):
            r = await self.client.post('/api/llm-answer', json={'prompt':'x'})
        self.assertEqual((r.status_code,r.json()), (500, {'error':'llm_failed'}))

    async def test_health_not_blocked_by_llm(self):
        self.service.release.clear()
        task = asyncio.create_task(self.client.post('/api/llm-answer', json={'prompt':'위 2칸 가'}))
        try:
            for _ in range(100):
                if self.service.started.is_set():
                    break
                await asyncio.sleep(.005)
            self.assertTrue(self.service.started.is_set())
            self.assertEqual((await asyncio.wait_for(self.client.get('/api/health'), .5)).status_code, 200)
        finally:
            self.service.release.set()
            await task


if __name__ == '__main__':
    unittest.main()
