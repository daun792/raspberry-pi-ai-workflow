import importlib
import io
import os
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from tests.helpers import temporary_directory


class CoreTests(unittest.TestCase):
    def module(self, name):
        try:
            return importlib.import_module('core_pjt.' + name)
        except ModuleNotFoundError:
            self.fail(f'공통 구현이 아직 없습니다: {name}')

    def test_empty_and_truncated_images_are_rejected(self):
        m = self.module('imaging')
        buf = io.BytesIO()
        Image.new('RGB', (100, 50)).save(buf, 'JPEG')
        for value in [b'', b'not an image', buf.getvalue()[:60]]:
            with self.subTest(value=value[:10]), self.assertRaises(m.ImageInputError):
                m.decode_image(value)

    def test_invalid_image_is_rejected_when_ultralytics_heif_plugin_is_missing(self):
        # Ultralytics patches Pillow globally, so isolate it from other tests.
        # Prevent its optional HEIF decoder installation from accessing the network.
        script = '''
import sys
from unittest.mock import patch
from ultralytics.utils import patches, checks
from core_pjt.imaging import decode_image, ImageInputError
with (patch.dict(sys.modules, {'pi_heif': None}),
      patch.object(checks, 'check_requirements'),
      patch.object(patches, '_pil_plugins_registered', False)):
    try:
        decode_image(b'not an image')
    except ImageInputError:
        pass
    else:
        raise AssertionError('Invalid image was accepted')
'''
        with temporary_directory() as tmp:
            env = dict(os.environ, YOLO_CONFIG_DIR=str(tmp))
            result = subprocess.run([sys.executable, '-c', script], env=env,
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_palette_image_becomes_rgb_and_size_limit_is_enforced(self):
        m = self.module('imaging')
        buf = io.BytesIO()
        Image.new('P', (100, 50)).save(buf, 'PNG')
        image = m.decode_image(buf.getvalue())
        self.assertEqual((image.mode, image.size), ('RGB', (100, 50)))
        self.assertEqual(m.resize_image(image, 40).size, (40, 20))
        with self.assertRaises(m.ImageInputError):
            m.decode_image(buf.getvalue(), max_pixels=100)

    def test_environment_settings_reject_invalid_threshold_and_token_count(self):
        m = self.module('config')
        for values in [{'CORE_YOLO_CONF': 'nan'}, {'CORE_YOLO_CONF': '1.1'},
                       {'CORE_VLM_MAX_TOKENS': '0'}, {'CORE_VLM_MAX_SIDE': '-1'}]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                m.Settings.from_env(values)

    def test_paths_are_resolved_against_project_instead_of_cwd(self):
        m = self.module('config')
        with temporary_directory() as tmp:
            settings = m.Settings.from_env({'CORE_PROJECT_ROOT': tmp, 'CORE_YOLO_MODEL': 'custom.pt'})
            self.assertEqual(settings.yolo_path, Path(tmp).resolve() / 'custom.pt')

    def test_concurrent_first_requests_load_once_and_serialize_inference(self):
        m = self.module('models')
        loads = []
        active = []
        state_lock = threading.Lock()

        def factory():
            time.sleep(0.01)
            loads.append(object())
            return loads[-1]

        lazy = m.LazyModel(factory)

        def infer(model, number):
            with state_lock:
                active.append(number)
                self.assertEqual(len(active), 1)
            time.sleep(0.002)
            with state_lock:
                active.remove(number)
            return model, number

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda n: lazy.run(infer, n), range(8)))
        self.assertEqual(len(loads), 1)
        self.assertEqual({id(item[0]) for item in results}, {id(loads[0])})
        self.assertEqual([item[1] for item in results], list(range(8)))

    def test_failed_model_initialization_can_be_retried(self):
        m = self.module('models')
        attempts = []

        def factory():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError('temporary failure')
            return 'loaded'

        lazy = m.LazyModel(factory)
        with self.assertRaises(RuntimeError):
            lazy.get()
        self.assertFalse(lazy.loaded)
        self.assertEqual(lazy.get(), 'loaded')

    def test_new_records_preserve_previous_csv_and_mark_failed_runs(self):
        m = self.module('records')
        import json
        with temporary_directory() as tmp:
            with m.RunRecord('yolo', {'runs': 10}, Path(tmp)) as first:
                first.csv('measurement.csv', [{'value': 10}])
            original = (first.path / 'measurement.csv').read_bytes()
            with self.assertRaises(ValueError):
                with m.RunRecord('yolo', {}, Path(tmp)) as second:
                    raise ValueError('bad input')
            self.assertNotEqual(first.path, second.path)
            self.assertEqual((first.path / 'measurement.csv').read_bytes(), original)
            self.assertEqual(json.loads((first.path / 'manifest.json').read_text('utf-8'))['status'], 'completed')
            self.assertEqual(json.loads((second.path / 'manifest.json').read_text('utf-8'))['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
