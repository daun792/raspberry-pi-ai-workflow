import json
import unittest
from unittest.mock import patch

from core_pjt import workflow_server


class _Request:
    async def stream(self):
        yield json.dumps({
            'prompt': '앞에 뭐가 보여?',
            'source': 'device',
            'ip': '172.30.1.98',
            'yolo_summary': 'person 1개',
            'vlm_description': '사람이 보입니다, 장애물 없음.',
        }, ensure_ascii=False).encode('utf-8')


class _Backend:
    def close(self):
        pass


async def _run_inline(func, *args):
    return func(*args)


class DescribeEndpointTests(unittest.TestCase):
    def test_device_wrong_move_proposal_uses_scene_description_without_moving(self):
        app = workflow_server.create_app(service=_Backend())
        endpoint = next(route.endpoint for route in app.routes if getattr(route, 'path', None) == '/api/llm-answer')
        proposal = json.dumps({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '이동'})
        with patch.object(workflow_server, 'run_in_threadpool', _run_inline), patch.object(workflow_server.device_client, 'llm_infer', return_value=proposal):
            task = endpoint(_Request())
            with self.assertRaises(StopIteration) as finished:
                task.send(None)
        response = finished.exception.value
        self.assertEqual(response['tool'], 'describe')
        self.assertIn('사람이 보입니다', response['message'])


if __name__ == '__main__':
    unittest.main()
