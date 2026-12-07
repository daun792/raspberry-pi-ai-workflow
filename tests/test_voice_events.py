import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from core_pjt.device_voice import DeviceVoice
from core_pjt.device_server import create_server
from tests.test_device_server import FakeConnection, FakeHardware


class VoiceEventsStateTests(unittest.TestCase):
    def setUp(self):
        self.voice = DeviceVoice()
        self.voice._active = True
        self.session = self.voice.get_voice()['session_id']

    def publish(self, text):
        with patch.object(self.voice, '_run_whisper', return_value=text):
            self.voice._transcribe('no-such-test-voice-file.wav')

    def test_events_are_ordered_non_consuming_and_include_empty_results(self):
        for text in ('first', '', 'third'):
            self.publish(text)
        latest = self.voice.get_voice()
        result = self.voice.get_voice_events(0, self.session)
        self.assertEqual(result, {'session_id': self.session, 'seq': 3,
            'events': [{'seq': 1, 'text': 'first'}, {'seq': 2, 'text': ''},
                       {'seq': 3, 'text': 'third'}], 'overflow': False, 'reset': False, 'has_more': False})
        self.assertEqual(self.voice.get_voice_events(0, self.session), result)
        self.assertEqual(self.voice.get_voice_events(2, self.session)['events'], [{'seq': 3, 'text': 'third'}])
        self.assertEqual(self.voice.get_voice(), latest)

    def test_session_change_future_cursor_and_overflow_are_explicit(self):
        for n in range(130):
            self.publish(str(n))
        overflow = self.voice.get_voice_events(0, self.session)
        self.assertTrue(overflow['overflow'])
        self.assertFalse(overflow['reset'])
        self.assertEqual(128, len(overflow['events']))
        self.assertEqual(3, overflow['events'][0]['seq'])
        for after, session in ((0, 'old-session'), (131, self.session)):
            result = self.voice.get_voice_events(after, session)
            self.assertEqual(result, {'session_id': self.session, 'seq': 130,
                'events': [], 'overflow': False, 'reset': True, 'has_more': False})

    def test_large_event_is_never_truncated_for_execution_and_latest_value_is_unchanged(self):
        text = '가' * 50000
        self.publish(text)
        self.assertEqual(text, self.voice.get_voice()['text'])
        result = self.voice.get_voice_events(0, self.session)
        self.assertEqual([{'seq': 1, 'text': '', 'too_large': True}], result['events'])
        self.assertFalse(result['has_more'])

    def test_escaped_control_characters_are_bounded_by_serialized_bytes(self):
        text = '\x00' * 30000
        self.publish(text)
        self.assertEqual(text, self.voice.get_voice()['text'])
        result = self.voice.get_voice_events(0, self.session)
        self.assertEqual([{'seq': 1, 'text': '', 'too_large': True}], result['events'])

    def test_large_valid_events_are_paged_in_order_within_serialized_byte_budget(self):
        for n in range(6):
            self.publish(f'{n}:' + '가' * 40000)
        cursor, seen = 0, []
        pages = 0
        while True:
            result = self.voice.get_voice_events(cursor, self.session)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False).encode('utf-8')), 512 * 1024)
            self.assertEqual(6, result['seq'])
            self.assertTrue(result['events'])
            seen.extend(event['seq'] for event in result['events'])
            cursor = result['events'][-1]['seq']
            pages += 1
            if not result['has_more']:
                break
            self.assertLess(pages, 10)
        self.assertGreater(pages, 1)
        self.assertEqual([1, 2, 3, 4, 5, 6], seen)

    def test_voice_events_refuse_inactive_or_failed_service(self):
        self.voice._active = False
        with self.assertRaises(RuntimeError):
            self.voice.get_voice_events(0, self.session)


class VoiceEventsPiHTTPTests(unittest.TestCase):
    def setUp(self):
        self.voice = DeviceVoice()
        self.voice._active = True
        self.session = self.voice.get_voice()['session_id']
        self.server = create_server('127.0.0.1', 0, FakeHardware(), self.voice)

    def tearDown(self):
        self.server.server_close()

    def get(self, path):
        request = (f'GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n').encode('ascii')
        connection = FakeConnection(request)
        self.server.RequestHandlerClass(connection, ('127.0.0.1', 12345), self.server)
        header, body = connection.writer.getvalue().split(b'\r\n\r\n', 1)
        return int(header.split(b'\r\n', 1)[0].split()[1]), json.loads(body)

    def test_endpoint_and_legacy_voice_are_independent(self):
        with patch.object(self.voice, '_run_whisper', return_value='hello'):
            self.voice._transcribe('no-such-test-voice-file.wav')
        status, body = self.get(f'/voice-events?after=0&session_id={self.session}')
        self.assertEqual(status, 200)
        self.assertEqual(body['events'], [{'seq': 1, 'text': 'hello'}])
        self.assertEqual(self.get('/voice-text'), (200, {'seq': 1, 'text': 'hello', 'session_id': self.session}))

    def test_rejects_missing_ambiguous_and_invalid_parameters(self):
        for query in ('', '?after=-1&session_id=s', '?after=x&session_id=s',
                      '?after=1&after=2&session_id=s', '?after=0', '?after=0&session_id=',
                      '?after=9007199254740992&session_id=s', '?after=0&session_id=' + 'x' * 129):
            with self.subTest(query=query):
                self.assertEqual(self.get('/voice-events' + query), (400, {'error': 'invalid_request'}))

    def test_pi_http_pages_are_accepted_by_pc_transport_without_data_loss(self):
        from core_pjt.device_client import voice_events
        for n in range(6):
            with patch.object(self.voice, '_run_whisper', return_value=f'{n}:' + '가' * 40000):
                self.voice._transcribe('no-such-test-voice-file.wav')
        cursor, delivered, pages = 0, [], 0
        while True:
            status, body = self.get(f'/voice-events?after={cursor}&session_id={self.session}')
            self.assertEqual(status, 200)
            raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.assertLessEqual(len(raw), 512 * 1024)
            with patch('core_pjt.device_client._opener.open', return_value=io.BytesIO(raw)):
                data = voice_events('pi.local', cursor, self.session)
            delivered.extend(item['seq'] for item in data['events'])
            cursor = data['events'][-1]['seq']
            pages += 1
            if not data['has_more']:
                break
            self.assertLess(pages, 10)
        self.assertGreater(pages, 1)
        self.assertEqual([1, 2, 3, 4, 5, 6], delivered)


class VoiceEventsClientTests(unittest.TestCase):
    def test_proxy_reader_validates_payload_and_preserves_events(self):
        from core_pjt.device_client import voice_events
        data = {'session_id': 's1', 'seq': 3,
                'events': [{'seq': 2, 'text': ''}, {'seq': 3, 'text': 'hello'}],
                'overflow': False, 'reset': False}
        with patch('core_pjt.device_client._opener.open', return_value=io.BytesIO(json.dumps(data).encode())):
            self.assertEqual(voice_events('pi.local', 1, 's1'), data)

    def test_legacy_endpoint_404_is_distinct_from_network_and_bad_payload(self):
        from core_pjt.device_client import voice_events, DeviceError, DeviceEventsUnsupported
        not_found = urllib.error.HTTPError('http://pi.local:8080/voice-events', 404, '', {}, None)
        with patch('core_pjt.device_client._opener.open', side_effect=not_found):
            with self.assertRaises(DeviceEventsUnsupported):
                voice_events('pi.local', 0, 's1')
        unavailable = urllib.error.HTTPError('http://pi.local:8080/voice-events', 503, '', {}, None)
        with patch('core_pjt.device_client._opener.open', side_effect=unavailable):
            with self.assertRaises(DeviceError) as error:
                voice_events('pi.local', 0, 's1')
            self.assertNotIsInstance(error.exception, DeviceEventsUnsupported)
        for body in (b'{}', b'[]', b'not-json', b'{"seq":true}'):
            with self.subTest(body=body), patch('core_pjt.device_client._opener.open', return_value=io.BytesIO(body)):
                with self.assertRaises(DeviceError):
                    voice_events('pi.local', 0, 's1')

    def test_invalid_event_sequences_cannot_silently_drop_or_replay_speech(self):
        from core_pjt.device_client import voice_events, DeviceError
        invalid = [
            {'session_id': 's1', 'seq': 3, 'events': [{'seq': 3, 'text': 'x'}], 'overflow': False, 'reset': False},
            {'session_id': 's1', 'seq': 3, 'events': [{'seq': 2, 'text': 'x'}, {'seq': 2, 'text': 'y'}], 'overflow': False, 'reset': False},
            {'session_id': 's1', 'seq': 3, 'events': [{'seq': 2, 'text': 'x'}], 'overflow': False, 'reset': False},
            {'session_id': 's1', 'seq': 3, 'events': [], 'overflow': False, 'reset': False},
            {'session_id': 's1', 'seq': 3, 'events': [], 'overflow': False, 'reset': True},
            {'session_id': 'other', 'seq': 3, 'events': [{'seq': 2, 'text': 'x'}], 'overflow': False, 'reset': False},
            {'session_id': 'other', 'seq': 3, 'events': [{'seq': 2, 'text': 'x'}], 'overflow': False, 'reset': True},
        ]
        for data in invalid:
            with self.subTest(data=data), patch('core_pjt.device_client._opener.open',
                                                return_value=io.BytesIO(json.dumps(data).encode())):
                with self.assertRaises(DeviceError):
                    voice_events('pi.local', 1, 's1')

    def test_valid_overflow_and_restart_do_not_raise(self):
        from core_pjt.device_client import voice_events
        for data in (
            {'session_id': 's1', 'seq': 4, 'events': [{'seq': 3, 'text': 'c'}, {'seq': 4, 'text': 'd'}],
             'overflow': True, 'reset': False},
            {'session_id': 'new', 'seq': 2, 'events': [], 'overflow': False, 'reset': True},
        ):
            with self.subTest(data=data), patch('core_pjt.device_client._opener.open',
                                                return_value=io.BytesIO(json.dumps(data).encode())):
                self.assertEqual(voice_events('pi.local', 1, 's1'), data)

    def test_valid_pagination_and_oversized_placeholder_are_preserved(self):
        from core_pjt.device_client import voice_events
        for data in (
            {'session_id': 's1', 'seq': 4, 'events': [{'seq': 2, 'text': 'x'}, {'seq': 3, 'text': ''}],
             'overflow': False, 'reset': False, 'has_more': True},
            {'session_id': 's1', 'seq': 2, 'events': [{'seq': 2, 'text': '', 'too_large': True}],
             'overflow': False, 'reset': False, 'has_more': False},
        ):
            with self.subTest(data=data), patch('core_pjt.device_client._opener.open',
                                                return_value=io.BytesIO(json.dumps(data).encode())):
                self.assertEqual(voice_events('pi.local', 1, 's1'), data)

    def test_invalid_page_or_oversized_marker_is_rejected(self):
        from core_pjt.device_client import voice_events, DeviceError
        invalid = [
            {'session_id': 's1', 'seq': 4, 'events': [{'seq': 2, 'text': 'x'}], 'overflow': False, 'reset': False},
            {'session_id': 's1', 'seq': 2, 'events': [{'seq': 2, 'text': 'x'}], 'overflow': False, 'reset': False, 'has_more': True},
            {'session_id': 's1', 'seq': 2, 'events': [{'seq': 2, 'text': 'command', 'too_large': True}], 'overflow': False, 'reset': False, 'has_more': False},
            {'session_id': 's1', 'seq': 2, 'events': [{'seq': 2, 'text': '', 'too_large': 'yes'}], 'overflow': False, 'reset': False, 'has_more': False},
        ]
        for data in invalid:
            with self.subTest(data=data), patch('core_pjt.device_client._opener.open',
                                                return_value=io.BytesIO(json.dumps(data).encode())):
                with self.assertRaises(DeviceError):
                    voice_events('pi.local', 1, 's1')


class VoiceEventsProxyHTTPTests(unittest.TestCase):
    def setUp(self):
        from core_pjt.config import Settings
        from core_pjt.workflow_server import create_app
        from tests.test_workflow_server import WorkflowFake
        async def inline(func, *args):
            return func(*args)
        self.inline_patch = patch('core_pjt.dashboard_server.run_in_threadpool', new=inline)
        self.inline_patch.start()
        self.addCleanup(self.inline_patch.stop)
        app = create_app(Settings(), WorkflowFake())
        self.endpoint = next(route.endpoint for route in app.routes if getattr(route, 'path', '') == '/api/voice-events')

    def call(self, params):
        from urllib.parse import urlencode
        from starlette.requests import Request
        request = Request({'type': 'http', 'method': 'GET', 'path': '/api/voice-events',
                           'query_string': urlencode(params).encode('ascii'), 'headers': []})
        coroutine = self.endpoint(request, ip=params.get('ip', ''), after=params.get('after', ''),
                                  session_id=params.get('session_id', ''))
        try:
            coroutine.send(None)
        except StopIteration as done:
            response = done.value
            if isinstance(response, dict):
                return 200, response
            return response.status_code, json.loads(response.body)
        finally:
            coroutine.close()
        self.fail('The inline mock unexpectedly suspended')

    def test_proxy_returns_events_and_maps_legacy_404(self):
        from core_pjt.device_client import DeviceEventsUnsupported
        result = {'session_id': 's1', 'seq': 1, 'events': [{'seq': 1, 'text': 'x'}],
                  'overflow': False, 'reset': False}
        with patch('core_pjt.device_client.voice_events', return_value=result) as get_events:
            response = self.call({'ip': 'pi.local', 'after': '0', 'session_id': 's1'})
        self.assertEqual(response, (200, result))
        get_events.assert_called_once_with('pi.local', 0, 's1')
        with patch('core_pjt.device_client.voice_events', side_effect=DeviceEventsUnsupported('unsupported')):
            response = self.call({'ip': 'pi.local', 'after': '0', 'session_id': 's1'})
        self.assertEqual(response, (404, {'error': 'unsupported'}))

    def test_proxy_rejects_invalid_inputs_and_maps_connection_failure(self):
        from core_pjt.device_client import DeviceError
        for params in ({'ip': 'bad/path', 'after': '0', 'session_id': 's1'},
                       {'ip': 'pi.local', 'after': '-1', 'session_id': 's1'},
                       {'ip': 'pi.local', 'after': '0', 'session_id': ''}):
            with self.subTest(params=params):
                result = self.call(params)
                self.assertEqual(result, (400, {'error': 'invalid_request'}))
        with patch('core_pjt.device_client.voice_events', side_effect=DeviceError('device_unreachable')):
            result = self.call({'ip': 'pi.local', 'after': '0', 'session_id': 's1'})
        self.assertEqual(result, (502, {'error': 'device_unreachable', 'ip': 'pi.local'}))


if __name__ == '__main__':
    unittest.main()
