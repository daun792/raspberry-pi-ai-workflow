"""Raspberry Pi device endpoints D1-D6.

The HTTP layer is usable without Raspberry Pi packages; hardware is opened only
on demand. Camera, LED, OLED and voice failures are isolated from one another.
"""
import argparse
import io
import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Condition, Lock
from urllib.parse import parse_qs, urlsplit

from .workflow import SYSTEM_PROMPT

log = logging.getLogger(__name__)
MAX_BODY = 32_768


class FrameOutput(io.BufferedIOBase):
    def __init__(self):
        self.condition = Condition()
        self.frame = None

    def write(self, data):
        with self.condition:
            self.frame = bytes(data)
            self.condition.notify_all()
        return len(data)

    def next_frame(self, previous, timeout=10):
        with self.condition:
            if not self.condition.wait_for(lambda: self.frame is not None and self.frame is not previous, timeout):
                raise RuntimeError('camera frame timeout')
            return self.frame


class PiHardware:
    def __init__(self, fps=15):
        self.fps = fps
        self.camera = None
        self.output = FrameOutput()
        self.camera_lock = Lock()
        self.gpio_lock = Lock()
        self.oled_lock = Lock()
        self.leds = {}
        self.oled = None

    def _start_camera(self):
        with self.camera_lock:
            if self.camera is not None:
                return
            camera = None
            try:
                from picamera2 import Picamera2
                from picamera2.encoders import JpegEncoder
                from picamera2.outputs import FileOutput
                camera = Picamera2()
                duration = int(1_000_000 / self.fps)
                config = camera.create_video_configuration(
                    main={'size': (640, 480)},
                    controls={'FrameDurationLimits': (duration, duration)})
                camera.configure(config)
                camera.start_recording(JpegEncoder(), FileOutput(self.output))
                self.camera = camera
            except Exception:
                if camera is not None:
                    camera.close()
                raise

    def next_frame(self, previous):
        self._start_camera()
        return self.output.next_frame(previous)

    def blink(self, pin):
        from gpiozero import LED
        with self.gpio_lock:
            if pin not in self.leds:
                self.leds[pin] = LED(pin)
            led = self.leds[pin]
            try:
                for _ in range(3):
                    led.on()
                    time.sleep(0.3)
                    led.off()
                    time.sleep(0.3)
            finally:
                led.off()

    def show_text(self, text):
        try:
            from luma.core.interface.serial import spi
            from luma.oled.device import ssd1306
            from PIL import Image, ImageDraw, ImageFont
            with self.oled_lock:
                if self.oled is None:
                    serial = spi(port=0, device=0, gpio_DC=25, gpio_RST=22)
                    self.oled = ssd1306(serial, width=128, height=64, rotate=2)
                image = Image.new('1', (128, 64), 0)
                draw = ImageDraw.Draw(image)
                font = ImageFont.load_default()
                for size in range(40, 7, -2):
                    try:
                        candidate = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', size)
                    except OSError:
                        break
                    box = draw.textbbox((0, 0), text, font=candidate)
                    if box[2] - box[0] <= 120 and box[3] - box[1] <= 56:
                        font = candidate
                        break
                box = draw.textbbox((0, 0), text, font=font)
                x = (128 - box[2] + box[0]) // 2 - box[0]
                y = (64 - box[3] + box[1]) // 2 - box[1]
                draw.text((x, y), text, font=font, fill=1)
                self.oled.display(image)
            return 'shown'
        except Exception:
            log.exception('OLED unavailable')
            return 'unavailable'

    def close(self):
        with self.camera_lock:
            if self.camera is not None:
                try:
                    self.camera.stop_recording()
                finally:
                    self.camera.close()
                    self.camera = None
        with self.gpio_lock:
            for led in self.leds.values():
                led.close()
            self.leds.clear()
        with self.oled_lock:
            if self.oled is not None:
                self.oled.clear()


def create_server(host='0.0.0.0', port=8080, hardware=None, voice=None):
    hardware = hardware if hardware is not None else PiHardware()

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, payload, status=200):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == '/stream.mjpg':
                try:
                    frame = hardware.next_frame(None)
                except Exception:
                    log.exception('camera unavailable')
                    self.send_json({'error': 'camera_unavailable'}, 503)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=FRAME')
                self.send_header('Cache-Control', 'no-cache, private')
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b'--FRAME\r\nContent-Type: image/jpeg\r\n')
                        self.wfile.write(f'Content-Length: {len(frame)}\r\n\r\n'.encode('ascii'))
                        self.wfile.write(frame + b'\r\n')
                        frame = hardware.next_frame(frame)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                except Exception:
                    log.exception('camera stream ended')
                return
            if parsed.path == '/gpio-blink':
                pins = query.get('pin', [])
                if len(pins) != 1 or pins[0] not in ('17', '27'):
                    self.send_json({'error': 'invalid_request'}, 400)
                    return
                try:
                    hardware.blink(int(pins[0]))
                except Exception:
                    log.exception('GPIO unavailable')
                    self.send_json({'error': 'gpio_unavailable'}, 503)
                    return
                self.send_json({'ok': True})
                return
            if parsed.path == '/oled-display':
                values = query.get('text', [])
                text = values[0].strip() if len(values) == 1 else ''
                if not text or len(text) > 16:
                    self.send_json({'error': 'invalid_request'}, 400)
                    return
                try:
                    result = hardware.show_text(text)
                except Exception:
                    log.exception('OLED unavailable')
                    result = 'unavailable'
                self.send_json({'ok': True, 'oled': result})
                return
            if parsed.path == '/voice-text':
                try:
                    if voice is None:
                        raise RuntimeError('voice not configured')
                    self.send_json(voice.get_voice())
                except Exception:
                    log.exception('voice unavailable')
                    self.send_json({'error': 'voice_unavailable'}, 503)
                return
            if parsed.path == '/voice-events':
                cursors = query.get('after', [])
                sessions = query.get('session_id', [])
                if (len(cursors) != 1 or len(sessions) != 1 or not cursors[0].isascii()
                        or not cursors[0].isdigit() or len(cursors[0]) > 16
                        or not sessions[0] or len(sessions[0]) > 128
                        or sessions[0] != sessions[0].strip()):
                    self.send_json({'error': 'invalid_request'}, 400)
                    return
                try:
                    if voice is None:
                        raise RuntimeError('voice not configured')
                    self.send_json(voice.get_voice_events(int(cursors[0]), sessions[0]))
                except ValueError:
                    self.send_json({'error': 'invalid_request'}, 400)
                except Exception:
                    log.exception('voice events unavailable')
                    self.send_json({'error': 'voice_unavailable'}, 503)
                return
            self.send_json({'error': 'not_found'}, 404)

        def do_POST(self):
            if urlsplit(self.path).path != '/llm-infer':
                self.send_json({'error': 'not_found'}, 404)
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= MAX_BODY:
                    raise ValueError('invalid size')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('invalid object')
                content, history = data.get('user_content', ''), data.get('history', [])
                if not isinstance(content, str) or len(content) > 16000:
                    raise ValueError('invalid content')
                if not isinstance(history, list) or len(history) > 24:
                    raise ValueError('invalid history')
                if any(not isinstance(t, dict) or t.get('role') not in ('user', 'assistant')
                       or not isinstance(t.get('content'), str) or len(t['content']) > 6000 for t in history):
                    raise ValueError('invalid history')
            except (ValueError, UnicodeDecodeError, RecursionError):
                self.send_json({'error': 'invalid_json'}, 400)
                return
            if not content.strip():
                self.send_json({'error': 'empty_user_content'}, 400)
                return
            messages = ([{'role': 'system', 'content': SYSTEM_PROMPT}]
                        + [{'role': t['role'], 'content': t['content']} for t in history]
                        + [{'role': 'user', 'content': content}])
            try:
                if voice is None:
                    raise RuntimeError('LLM not configured')
                result = json.loads(voice.infer(messages))
                if (not isinstance(result, dict) or result.get('tool') not in ('move', 'describe', 'ask')
                        or not isinstance(result.get('args'), dict) or not isinstance(result.get('message'), str)):
                    raise ValueError('invalid model output')
                response = {key: result[key] for key in ('tool', 'args', 'message')}
                if isinstance(result.get('then'), list):
                    response['then'] = result['then']
                self.send_json(response)
            except Exception:
                log.exception('LLM unavailable')
                self.send_json({'error': 'inference_failed'}, 500)

        def log_message(self, format, *args):
            log.info(format, *args)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description='Raspberry Pi D1-D5 device server')
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--fps', type=int, choices=range(1, 31), default=15)
    args = parser.parse_args()
    from .device_voice import DeviceVoice
    hardware = PiHardware(args.fps)
    voice = DeviceVoice()
    try:
        voice.start()
    except Exception:
        log.exception('Voice input unavailable; other device services remain available')
    server = create_server(args.host, args.port, hardware, voice)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        voice.stop()
        hardware.close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    main()
