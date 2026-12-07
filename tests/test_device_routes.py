import importlib.util
import unittest
from unittest.mock import patch


AVAILABLE = all(importlib.util.find_spec(name) for name in ('fastapi', 'httpx', 'PIL'))


@unittest.skipUnless(AVAILABLE, 'FastAPI, httpx and Pillow are required for HTTP integration tests')
class DeviceRoutesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import httpx
        from core_pjt.config import Settings
        from core_pjt.workflow_server import create_app
        from tests.test_workflow_server import WorkflowFake
        self.backend = WorkflowFake()
        self.backend.release.set()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_app(Settings(), self.backend)), base_url='http://test')

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_signal_maps_direction_to_device_pin(self):
        with patch('core_pjt.device_client.signal') as signal:
            result = await self.client.post('/api/robot-signal', json={'ip': 'pi.local', 'direction': 'right'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {'ok': True})
        signal.assert_called_once_with('pi.local', '/gpio-blink', {'pin': 17})

    async def test_device_failure_is_502_and_invalid_host_is_400(self):
        from core_pjt.device_client import DeviceError
        with patch('core_pjt.device_client.signal', side_effect=DeviceError('offline')):
            result = await self.client.post('/api/oled-display', json={'ip': 'pi.local', 'direction': 'up'})
        self.assertEqual(result.status_code, 502)
        bad = await self.client.post('/api/oled-display', json={'ip': 'host/path', 'direction': 'up'})
        self.assertEqual(bad.status_code, 400)

    async def test_voice_uses_device_llm_and_pc_rules(self):
        raw = '{"tool":"move","args":{"direction":"left","steps":9},"message":"move"}'
        with patch('core_pjt.device_client.llm_infer', return_value=raw):
            response = await self.client.post('/api/llm-answer', json={
                'prompt': 'right 3칸 가', 'source': 'voice', 'ip': 'pi.local'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['args'], {'direction': 'right', 'steps': 3})
        self.assertIsNone(self.backend.seen)

    async def test_voice_poll_returns_payload_and_device_failure_is_isolated(self):
        from core_pjt.device_client import DeviceError
        with patch('core_pjt.device_client.voice_poll', return_value={'seq': 2, 'text': 'go', 'session_id': 's1'}):
            response = await self.client.get('/api/voice-poll', params={'ip': 'pi.local'})
        self.assertEqual(response.json(), {'seq': 2, 'text': 'go', 'session_id': 's1'})
        with patch('core_pjt.device_client.voice_poll', side_effect=DeviceError('offline')):
            response = await self.client.get('/api/voice-poll', params={'ip': 'pi.local'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual((await self.client.get('/api/health')).status_code, 200)
