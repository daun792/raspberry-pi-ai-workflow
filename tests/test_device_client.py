import importlib.util
import io
import json
import unittest
from unittest.mock import patch


class DeviceClientContractTests(unittest.TestCase):
    def test_device_transport_module_exists(self):
        self.assertIsNotNone(importlib.util.find_spec('core_pjt.device_client'))

    def test_host_rejects_url_injection(self):
        from core_pjt.device_client import validate_host
        for host in ['http://host', 'host:8080', 'host/path', 'host@evil', 'bad..name', '999.2.3.4', 'host\n']:
            with self.subTest(host=host), self.assertRaises(ValueError):
                validate_host(host)
        self.assertEqual(validate_host('raspberrypi.local'), 'raspberrypi.local')
        self.assertEqual(validate_host('192.168.0.7'), '192.168.0.7')

    def test_voice_payload_requires_integer_sequence_and_string_text(self):
        from core_pjt.device_client import voice_poll, DeviceError
        for payload in [{'seq': True, 'text': 'x'}, {'seq': 2, 'text': None}, {'seq': -1, 'text': 'x'}]:
            with self.subTest(payload=payload), patch('core_pjt.device_client.request_json', return_value=payload):
                with self.assertRaises(DeviceError):
                    voice_poll('pi.local')
        with patch('core_pjt.device_client.request_json', return_value={'seq': 2, 'text': 'start'}):
            self.assertEqual(voice_poll('pi.local'), {'seq': 2, 'text': 'start'})

    def test_voice_preserves_session_id_when_device_provides_one(self):
        from core_pjt.device_client import voice_poll, DeviceError
        with patch('core_pjt.device_client.request_json', return_value={'seq': 2, 'text': 'go', 'session_id': 'session-1'}):
            self.assertEqual(voice_poll('pi.local'), {'seq': 2, 'text': 'go', 'session_id': 'session-1'})
        for invalid in ('', None, 123, 'x' * 129):
            with self.subTest(invalid=invalid), patch('core_pjt.device_client.request_json', return_value={
                    'seq': 2, 'text': 'go', 'session_id': invalid}):
                with self.assertRaises(DeviceError):
                    voice_poll('pi.local')

    def test_device_llm_sends_untrusted_result_to_pc_as_raw_json(self):
        import httpx
        from core_pjt.device_client import llm_infer
        observed = []
        original_client = httpx.Client

        def handler(request):
            observed.append(request)
            return httpx.Response(200, json={'tool': 'ask', 'args': {}})

        def client(**kwargs):
            self.assertFalse(kwargs['trust_env'])
            self.assertFalse(kwargs['follow_redirects'])
            return original_client(transport=httpx.MockTransport(handler), **kwargs)

        with patch('httpx.Client', side_effect=client):
            answer = llm_infer('pi.local', 'question', [])
        self.assertEqual(json.loads(answer), {'tool': 'ask', 'args': {}})
        request = observed[0]
        self.assertEqual(str(request.url), 'http://pi.local:8080/llm-infer')
        self.assertEqual(request.method, 'POST')
        self.assertEqual(json.loads(request.content), {'user_content': 'question', 'history': []})
        self.assertEqual(request.extensions['timeout']['connect'], 5)
        self.assertEqual(request.extensions['timeout']['read'], 120)

    def test_device_llm_connection_and_read_errors_become_device_error(self):
        import httpx
        from core_pjt.device_client import llm_infer, DeviceError
        original_client = httpx.Client
        for error in (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError):
            def handler(request):
                raise error('network unavailable', request=request)
            def client(**kwargs):
                return original_client(transport=httpx.MockTransport(handler), **kwargs)
            with self.subTest(error=error), patch('httpx.Client', side_effect=client):
                with self.assertRaises(DeviceError):
                    llm_infer('pi.local', 'question', [])

    def test_device_llm_rejects_redirect_and_oversized_or_invalid_responses(self):
        import httpx
        from core_pjt.device_client import llm_infer, DeviceError
        original_client = httpx.Client
        for response in (httpx.Response(302, headers={'location': 'http://other.local'}),
                         httpx.Response(200, content=b'x' * (1024 * 1024 + 1)),
                         httpx.Response(200, content=b'not json'),
                         httpx.Response(200, json=[])):
            def client(**kwargs):
                return original_client(transport=httpx.MockTransport(lambda request: response), **kwargs)
            with self.subTest(status=response.status_code, length=len(response.content)), patch('httpx.Client', side_effect=client):
                with self.assertRaises(DeviceError):
                    llm_infer('pi.local', 'question', [])

    def test_oled_unavailable_does_not_fail_relay(self):
        from core_pjt.device_client import signal
        with patch('core_pjt.device_client._open', return_value=io.BytesIO(b'{"ok": true, "oled": "unavailable"}')):
            signal('pi.local', '/oled-display', {'text': 'LEFT'})

    def test_oled_available_and_led_responses_succeed(self):
        from core_pjt.device_client import signal
        with patch('core_pjt.device_client._open', return_value=io.BytesIO(b'{"ok": true, "oled": "ready"}')):
            signal('pi.local', '/oled-display', {'text': 'UP'})
        with patch('core_pjt.device_client._open', return_value=io.BytesIO(b'{"ok": true}')):
            signal('pi.local', '/gpio-blink', {'pin': 17})

    def test_signal_failure_or_malformed_reply_raises_device_error(self):
        from core_pjt.device_client import signal, DeviceError
        for response in (b'broken', b'{"ok": false}', b'[]'):
            with self.subTest(response=response), patch('core_pjt.device_client._open', return_value=io.BytesIO(response)):
                with self.assertRaises(DeviceError):
                    signal('pi.local', '/oled-display', {'text': 'RIGHT'})

    def test_signal_uses_five_second_device_timeout(self):
        from core_pjt.device_client import signal
        with patch('core_pjt.device_client._open', return_value=io.BytesIO(b'{"ok":true}')) as opener:
            signal('pi.local', '/gpio-blink', {'pin': 27})
        self.assertEqual(opener.call_args.kwargs['timeout'], 5)


if __name__ == '__main__':
    unittest.main()
