import io
import json
import unittest

from core_pjt.device_server import create_server


class FakeHardware:
    def __init__(self):
        self.blinks = []
        self.messages = []
        self.frame = b'\xff\xd8image\xff\xd9'

    def blink(self, pin):
        self.blinks.append(pin)

    def show_text(self, text):
        self.messages.append(text)
        return 'shown'

    def next_frame(self, previous):
        if previous is not None:
            raise BrokenPipeError()
        return self.frame

    def close(self):
        pass


class FakeVoice:
    def __init__(self):
        self.messages = None

    def get_voice(self):
        return {'seq': 2, 'text': '아래'}

    def infer(self, messages):
        self.messages = messages
        return '{"tool":"ask","args":{},"message":"어느 쪽인가요?"}'

    def stop(self):
        pass


class OpenBytesIO(io.BytesIO):
    def close(self):
        pass


class FakeConnection:
    def __init__(self, request):
        self.reader = OpenBytesIO(request)
        self.writer = OpenBytesIO()

    def makefile(self, mode, *args, **kwargs):
        return self.reader if mode == 'rb' else self.writer

    def sendall(self, data):
        self.writer.write(data)


class DeviceHTTPTests(unittest.TestCase):
    def setUp(self):
        self.hardware = FakeHardware()
        self.voice = FakeVoice()
        self.server = create_server('127.0.0.1', 0, self.hardware, self.voice)

    def tearDown(self):
        self.server.server_close()

    def request(self, path, method='GET', body=None):
        body = body or b''
        request = (f'{method} {path} HTTP/1.1\r\nHost: localhost\r\n'
                   f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode('ascii') + body
        connection = FakeConnection(request)
        self.server.RequestHandlerClass(connection, ('127.0.0.1', 12345), self.server)
        header, content = connection.writer.getvalue().split(b'\r\n\r\n', 1)
        status = int(header.split(b'\r\n', 1)[0].split()[1])
        return status, header, content

    def get_json(self, path):
        status, _, content = self.request(path)
        return status, json.loads(content)

    def test_led_accepts_only_expected_pins(self):
        self.assertEqual(self.get_json('/gpio-blink?pin=17'), (200, {'ok': True}))
        self.assertEqual(self.get_json('/gpio-blink?pin=27'), (200, {'ok': True}))
        self.assertEqual(self.get_json('/gpio-blink?pin=23')[0], 400)
        self.assertEqual(self.hardware.blinks, [17, 27])

    def test_oled_fails_soft_if_unavailable(self):
        self.hardware.show_text = lambda text: 'unavailable'
        self.assertEqual(self.get_json('/oled-display?text=LEFT'), (200, {'ok': True, 'oled': 'unavailable'}))
        self.assertEqual(self.get_json('/oled-display?text=')[0], 400)

    def test_mjpeg_stream_sends_jpeg_boundary_and_frame(self):
        status, header, content = self.request('/stream.mjpg')
        self.assertEqual(status, 200)
        self.assertIn(b'boundary=FRAME', header)
        self.assertTrue(content.startswith(b'--FRAME\r\nContent-Type: image/jpeg\r\n'))
        self.assertIn(self.hardware.frame, content)

    def test_hardware_failure_is_json_and_does_not_stop_server(self):
        def fail(pin):
            raise RuntimeError('missing gpio')
        self.hardware.blink = fail
        self.assertEqual(self.get_json('/gpio-blink?pin=17'), (503, {'error': 'gpio_unavailable'}))
        self.assertEqual(self.get_json('/voice-text'), (200, {'seq': 2, 'text': '아래'}))

    def test_voice_and_llm_extension(self):
        self.assertEqual(self.get_json('/voice-text'), (200, {'seq': 2, 'text': '아래'}))
        body = json.dumps({'user_content': '방향 알려줘', 'history': []}).encode('utf-8')
        status, _, response = self.request('/llm-infer', 'POST', body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response)['tool'], 'ask')
        self.assertEqual(self.voice.messages[-1]['content'], '방향 알려줘')

    def test_llm_response_preserves_chained_movements(self):
        model_result = {'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
                        'message': '이동', 'then': [{'direction': 'up', 'steps': 1}]}
        self.voice.infer = lambda messages: json.dumps(model_result)
        body = json.dumps({'user_content': '오른쪽 2칸 가고 위로 1칸'}).encode('utf-8')
        status, _, response = self.request('/llm-infer', 'POST', body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response), model_result)

    def test_voice_failure_does_not_disable_device_llm(self):
        def fail_voice():
            raise RuntimeError('no PTT')
        self.voice.get_voice = fail_voice
        self.assertEqual(self.get_json('/voice-text'), (503, {'error': 'voice_unavailable'}))
        body = json.dumps({'user_content': '안녕'}).encode('utf-8')
        status, _, response = self.request('/llm-infer', 'POST', body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response)['tool'], 'ask')

    def test_camera_unavailability_returns_503(self):
        def fail_camera(previous):
            raise RuntimeError('no camera')
        self.hardware.next_frame = fail_camera
        self.assertEqual(self.get_json('/stream.mjpg'), (503, {'error': 'camera_unavailable'}))

    def test_invalid_llm_input_returns_400(self):
        self.assertEqual(self.request('/llm-infer', 'POST', b'{}')[0], 400)

    def test_llm_invalid_json_returns_specific_error(self):
        for body in (b'{', b'[]', b'{"history":"bad","user_content":"hello"}'):
            with self.subTest(body=body):
                status, _, content = self.request('/llm-infer', 'POST', body)
                self.assertEqual((status, json.loads(content)), (400, {'error': 'invalid_json'}))

    def test_llm_empty_content_returns_specific_error(self):
        for body in (b'{}', b'{"user_content":""}', b'{"user_content":"   "}'):
            with self.subTest(body=body):
                status, _, content = self.request('/llm-infer', 'POST', body)
                self.assertEqual((status, json.loads(content)), (400, {'error': 'empty_user_content'}))

    def test_llm_failed_inference_returns_500(self):
        def fail(messages):
            raise RuntimeError('inference failed')
        self.voice.infer = fail
        status, _, content = self.request('/llm-infer', 'POST', b'{"user_content":"hello"}')
        self.assertEqual((status, json.loads(content)), (500, {'error': 'inference_failed'}))


if __name__ == '__main__':
    unittest.main()
