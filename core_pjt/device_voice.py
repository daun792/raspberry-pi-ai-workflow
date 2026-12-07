"""Raspberry Pi PTT/STT and on-device LLM support.

DeviceVoice is independent of the HTTP server: start/stop manage the PTT
watcher, get_voice returns its latest result, and infer returns model JSON.
Hardware and llama_cpp imports are delayed until they are actually needed.
"""
import json
import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path

logger = logging.getLogger(__name__)
VOICE_EVENT_MAX_BYTES = 128 * 1024
VOICE_PAGE_BYTES = 512 * 1024

TOOL_SCHEMA = {
    'type': 'object',
    'properties': {
        'tool': {'type': 'string', 'enum': ['move', 'describe', 'ask']},
        'args': {'type': 'object', 'properties': {
            'direction': {'type': 'string', 'enum': ['up', 'down', 'left', 'right']},
            'guess': {'type': 'string', 'enum': ['up', 'down', 'left', 'right']},
            'steps': {'type': 'integer', 'minimum': 1, 'maximum': 10},
        }},
        'then': {'type': 'array', 'items': {
            'type': 'object', 'properties': {
                'direction': {'type': 'string', 'enum': ['up', 'down', 'left', 'right']},
                'steps': {'type': 'integer', 'minimum': 1, 'maximum': 10},
            },
            'required': ['direction', 'steps'],
        }},
        'message': {'type': 'string'},
    },
    'required': ['tool', 'args', 'message'],
}


def clean_whisper_output(text):
    lines = []
    for line in text.splitlines():
        value = line.strip()
        if not value or (value.startswith('[') and value.endswith(']')) or (value.startswith('(') and value.endswith(')')):
            continue
        lines.append(value)
    return ' '.join(' '.join(lines).split())


class DeviceVoice:
    def __init__(self, model_path=None, model_factory=None):
        self.pin = int(os.getenv('DEVICE_PTT_PIN', '23'))
        self.alsa_device = os.getenv('DEVICE_ALSA_DEVICE', 'plughw:CARD=sndrpigooglevoi,DEV=0')
        self.whisper_bin = Path(os.getenv('DEVICE_WHISPER_BIN', str(Path.home() / 'whisper.cpp/build/bin/whisper-cli'))).expanduser()
        self.whisper_model = Path(os.getenv('DEVICE_WHISPER_MODEL', str(Path.home() / 'whisper.cpp/models/ggml-base.bin'))).expanduser()
        self.model_path = Path(model_path or os.getenv('DEVICE_LLM_MODEL', str(Path.home() / 'models/Qwen3-1.7B-Q4_K_M.gguf'))).expanduser()
        self._model_factory = model_factory
        self._model = None
        self._infer_lock = threading.Lock()
        self._lock = threading.Lock()
        self._state = {'seq': 0, 'text': ''}
        # Independent consumers keep their own cursor; reading never removes
        # an event. A bounded history also keeps prolonged outages bounded.
        self._events = deque(maxlen=128)
        self._session_id = uuid.uuid4().hex
        self._error = None
        self._active = False
        self._stop = threading.Event()
        self._button = None
        self._watcher = None
        self._worker = None
        self._recording = None
        self._jobs = queue.Queue()

    def start(self):
        if self._active:
            return
        if self._worker is not None and self._worker.is_alive():
            raise RuntimeError('previous STT worker is still stopping')
        if not self.whisper_bin.is_file() or not self.whisper_model.is_file():
            raise RuntimeError('whisper executable or model is missing')
        if not shutil.which('arecord'):
            raise RuntimeError('arecord executable is missing')
        try:
            from gpiozero import InputDevice
            button = InputDevice(self.pin, pull_up=True)
        except Exception as exc:
            raise RuntimeError('PTT GPIO unavailable') from exc
        self._stop.clear()
        self._button = button
        self._jobs = queue.Queue()
        with self._lock:
            self._active = True
            self._error = None
        self._worker = threading.Thread(target=self._work, daemon=True, name='ptt-stt')
        self._watcher = threading.Thread(target=self._watch_button, daemon=True, name='ptt-button')
        self._worker.start()
        self._watcher.start()

    def stop(self):
        if not self._active:
            return
        self._stop.set()
        if self._watcher:
            self._watcher.join(timeout=2)
        self._discard_recording()
        self._jobs.put(None)
        if self._worker:
            self._worker.join(timeout=2)
        if self._button:
            self._button.close()
            self._button = None
        with self._lock:
            self._active = False

    def _set_error(self, exc):
        with self._lock:
            self._error = str(exc)
        logger.error('PTT/STT failed: %s', exc)

    def _snapshot(self):
        with self._lock:
            return dict(self._state)

    def get_voice(self):
        with self._lock:
            if self._error:
                raise RuntimeError(self._error)
            if not self._active:
                raise RuntimeError('PTT voice service is not active')
            return {**self._state, 'session_id': self._session_id}

    def get_voice_events(self, after, session_id):
        """Read a bounded, non-consuming slice of this session's STT results."""
        if (type(after) is not int or after < 0 or after > 9007199254740991
                or not isinstance(session_id, str) or not session_id
                or len(session_id) > 128 or session_id != session_id.strip()):
            raise ValueError('invalid_request')
        with self._lock:
            if self._error:
                raise RuntimeError(self._error)
            if not self._active:
                raise RuntimeError('PTT voice service is not active')
            current = self._state['seq']
            if session_id != self._session_id or after > current:
                return {'session_id': self._session_id, 'seq': current,
                        'events': [], 'overflow': False, 'reset': True, 'has_more': False}
            oldest = self._events[0]['seq'] if self._events else current + 1
            pending = [event for event in self._events if event['seq'] > after]
            # Budget measured on JSON bytes rather than character count. The
            # margin covers the response keys and even a fully escaped session ID.
            budget = VOICE_PAGE_BYTES - 4096
            page, used = [], 0
            for event in pending:
                size = len(json.dumps(event, ensure_ascii=False).encode('utf-8')) + 2
                if used + size > budget:
                    break
                page.append(dict(event))
                used += size
            return {'session_id': self._session_id, 'seq': current,
                    'events': page, 'overflow': after < oldest - 1, 'reset': False,
                    'has_more': len(page) < len(pending)}

    def _watch_button(self):
        pressed = False
        stable = 0
        try:
            while not self._stop.wait(0.02):
                is_pressed = bool(self._button.is_active)
                stable = stable + 1 if is_pressed != pressed else 0
                if stable >= 2:
                    pressed = is_pressed
                    stable = 0
                    if pressed:
                        self._start_recording()
                    else:
                        self._stop_recording()
        except Exception as exc:
            self._set_error(exc)
        finally:
            self._discard_recording()

    def _start_recording(self):
        if self._recording is not None:
            return
        fd, path = tempfile.mkstemp(prefix='ptt_', suffix='.wav')
        os.close(fd)
        cmd = ['arecord', '-D', self.alsa_device, '-f', 'S16_LE', '-r', '16000', '-c', '1', path]
        try:
            process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            Path(path).unlink(missing_ok=True)
            raise RuntimeError('arecord failed to start') from exc
        self._recording = (process, path, time.monotonic())

    @staticmethod
    def _finish_process(process):
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _discard_recording(self):
        record, self._recording = self._recording, None
        if record:
            process, path, _ = record
            try:
                if process.poll() is None:
                    self._finish_process(process)
            finally:
                Path(path).unlink(missing_ok=True)

    def _stop_recording(self):
        record, self._recording = self._recording, None
        if not record:
            return
        process, path, started = record
        duration = time.monotonic() - started
        if process.poll() is not None:
            Path(path).unlink(missing_ok=True)
            raise RuntimeError('arecord exited before the button was released')
        try:
            self._finish_process(process)
        except Exception:
            Path(path).unlink(missing_ok=True)
            raise
        if duration < 0.5:
            Path(path).unlink(missing_ok=True)
            return
        self._jobs.put(path)

    def _work(self):
        while True:
            path = self._jobs.get()
            if path is None:
                return
            self._transcribe(path)

    def _transcribe(self, path):
        try:
            text = self._run_whisper(path)
            with self._lock:
                self._state = {'seq': self._state['seq'] + 1, 'text': text}
                event = dict(self._state)
                # Never truncate speech into a potentially different command.
                # D4 still exposes the complete latest text as before.
                if (len(text) > VOICE_EVENT_MAX_BYTES or
                        len(json.dumps(event, ensure_ascii=False).encode('utf-8')) > VOICE_EVENT_MAX_BYTES):
                    event = {'seq': event['seq'], 'text': '', 'too_large': True}
                self._events.append(event)
                self._error = None
        except Exception as exc:
            self._set_error(exc)
        finally:
            Path(path).unlink(missing_ok=True)

    def _run_whisper(self, path):
        cmd = [str(self.whisper_bin), '-m', str(self.whisper_model), '-l', 'ko', '-nt', '-f', path]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError('whisper execution failed') from exc
        if result.returncode:
            raise RuntimeError(f'whisper failed with exit code {result.returncode}')
        return clean_whisper_output(result.stdout)

    def infer(self, messages):
        if not isinstance(messages, list) or not messages or not all(
            isinstance(m, dict) and m.get('role') in ('system', 'user', 'assistant') and isinstance(m.get('content'), str)
            for m in messages
        ) or messages[-1]['role'] != 'user':
            raise ValueError('invalid messages')
        if not self.model_path.is_file():
            raise RuntimeError('LLM model file is missing')
        prepared = [dict(m) for m in messages]
        if not prepared[-1]['content'].rstrip().endswith('/no_think'):
            prepared[-1]['content'] += ' /no_think'
        with self._infer_lock:
            try:
                if self._model is None:
                    if self._model_factory:
                        self._model = self._model_factory(str(self.model_path))
                    else:
                        from llama_cpp import Llama
                        self._model = Llama(model_path=str(self.model_path), n_ctx=4096, verbose=False)
                result = self._model.create_chat_completion(
                    messages=prepared, max_tokens=300, temperature=0,
                    response_format={'type': 'json_object', 'schema': TOOL_SCHEMA},
                )
                raw = result['choices'][0]['message']['content']
                if not isinstance(raw, str) or not isinstance(json.loads(raw), dict):
                    raise ValueError('invalid model JSON')
                return raw
            except Exception as exc:
                raise RuntimeError('on-device LLM inference failed') from exc
