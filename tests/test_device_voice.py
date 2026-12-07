import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_pjt.device_voice import DeviceVoice, clean_whisper_output


class FakeProcess:
    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return None


class DeviceVoiceTests(unittest.TestCase):
    def test_short_recording_does_not_publish_or_call_whisper(self):
        service = DeviceVoice()
        with patch('core_pjt.device_voice.subprocess.Popen', return_value=FakeProcess()), \
             patch.object(service, '_transcribe') as transcribe, \
             patch('core_pjt.device_voice.time.monotonic', side_effect=[10, 10.49]):
            service._start_recording()
            service._stop_recording()
        self.assertEqual({'seq': 0, 'text': ''}, service._snapshot())
        transcribe.assert_not_called()

    def test_successful_transcription_publishes_atomic_snapshot(self):
        service = DeviceVoice()
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
            path = f.name
        with patch.object(service, '_run_whisper', return_value='오른쪽으로 가'):
            service._transcribe(path)
        self.assertEqual({'seq': 1, 'text': '오른쪽으로 가'}, service._snapshot())
        self.assertFalse(Path(path).exists())

    def test_empty_transcription_replaces_previous_voice_and_advances_sequence(self):
        service = DeviceVoice()
        service._active = True
        outputs = ['오른쪽으로 가', clean_whisper_output('[BLANK_AUDIO]'), '왼쪽']
        expected = [
            {'seq': 1, 'text': '오른쪽으로 가'},
            {'seq': 2, 'text': ''},
            {'seq': 3, 'text': '왼쪽'},
        ]
        with patch.object(service, '_run_whisper', side_effect=outputs):
            for snapshot in expected:
                with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
                    path = f.name
                service._transcribe(path)
                self.assertEqual(snapshot, service._snapshot())
                self.assertEqual(snapshot, {k: service.get_voice()[k] for k in ('seq', 'text')})
                self.assertEqual(snapshot, {k: service.get_voice()[k] for k in ('seq', 'text')})

    def test_half_second_recording_is_queued_for_transcription(self):
        service = DeviceVoice()
        with patch('core_pjt.device_voice.subprocess.Popen', return_value=FakeProcess()), \
             patch('core_pjt.device_voice.time.monotonic', side_effect=[10, 10.5]):
            service._start_recording()
            service._stop_recording()
        path = Path(service._jobs.get_nowait())
        self.assertTrue(path.exists())
        path.unlink()

    def test_recorder_exiting_early_is_reported(self):
        service = DeviceVoice()
        process = FakeProcess()
        process.poll = lambda: 1
        with patch('core_pjt.device_voice.subprocess.Popen', return_value=process), \
             patch('core_pjt.device_voice.time.monotonic', side_effect=[10, 11]):
            service._start_recording()
            with self.assertRaisesRegex(RuntimeError, 'arecord exited'):
                service._stop_recording()
        self.assertEqual({'seq': 0, 'text': ''}, service._snapshot())

    def test_whisper_failure_does_not_publish_success(self):
        service = DeviceVoice()
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
            path = f.name
        with patch.object(service, '_run_whisper', side_effect=RuntimeError('STT failed')):
            service._transcribe(path)
        self.assertEqual({'seq': 0, 'text': ''}, service._snapshot())
        with self.assertRaisesRegex(RuntimeError, 'STT failed'):
            service.get_voice()
        self.assertFalse(Path(path).exists())

    def test_get_voice_rejects_inactive_service(self):
        with self.assertRaises(RuntimeError):
            DeviceVoice().get_voice()

    def test_voice_session_is_stable_per_instance_and_changes_after_restart(self):
        first, restarted = DeviceVoice(), DeviceVoice()
        first._active = restarted._active = True
        initial = first.get_voice()
        self.assertEqual(0, initial['seq'])
        self.assertEqual('', initial['text'])
        self.assertTrue(initial['session_id'])
        self.assertEqual(initial['session_id'], first.get_voice()['session_id'])
        self.assertNotEqual(initial['session_id'], restarted.get_voice()['session_id'])

    def test_stopping_unstarted_service_does_not_queue_stale_stop(self):
        service = DeviceVoice()
        service.stop()
        self.assertTrue(service._jobs.empty())

    def test_cannot_restart_while_prior_stt_worker_is_still_stopping(self):
        service = DeviceVoice()
        class RunningWorker:
            def is_alive(self):
                return True
        service._worker = RunningWorker()
        with self.assertRaisesRegex(RuntimeError, 'still stopping'):
            service.start()

    def test_model_missing_is_explicit_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = DeviceVoice(model_path=Path(tmp) / 'missing.gguf')
            with self.assertRaisesRegex(RuntimeError, 'model'):
                service.infer([{'role': 'user', 'content': 'hello'}])

    def test_inference_returns_model_json_and_adds_no_think(self):
        class FakeModel:
            def create_chat_completion(self, **kwargs):
                self.kwargs = kwargs
                return {'choices': [{'message': {'content': json.dumps({'tool': 'ask', 'args': {}, 'message': '방향?'})}}]}

        with tempfile.NamedTemporaryFile(suffix='.gguf') as f:
            model = FakeModel()
            service = DeviceVoice(model_path=Path(f.name), model_factory=lambda path: model)
            result = json.loads(service.infer([{'role': 'user', 'content': '어디로?'}]))
        self.assertEqual('ask', result['tool'])
        self.assertTrue(model.kwargs['messages'][-1]['content'].endswith(' /no_think'))
        self.assertEqual('json_object', model.kwargs['response_format']['type'])

    def test_inference_schema_permits_direction_guess(self):
        from core_pjt.device_voice import TOOL_SCHEMA
        guess = TOOL_SCHEMA['properties']['args']['properties'].get('guess')
        self.assertEqual({'type': 'string', 'enum': ['up', 'down', 'left', 'right']}, guess)

    def test_inference_schema_permits_chained_movements(self):
        from core_pjt.device_voice import TOOL_SCHEMA
        then = TOOL_SCHEMA['properties'].get('then')
        self.assertEqual('array', then and then.get('type'))
        item = then['items']
        self.assertEqual('object', item['type'])
        self.assertEqual({'direction', 'steps'}, set(item['required']))
        self.assertEqual(['up', 'down', 'left', 'right'], item['properties']['direction']['enum'])
        self.assertEqual((1, 10), (item['properties']['steps']['minimum'], item['properties']['steps']['maximum']))

    def test_whisper_filters_non_speech(self):
        self.assertEqual('안녕 세상', clean_whisper_output('[BLANK_AUDIO]\n안녕\n(음악)\n 세상\n'))


if __name__ == '__main__':
    unittest.main()
