import unittest
import io
import json
from unittest.mock import patch

from PIL import Image
from core_pjt.config import Settings
from core_pjt.dashboard import DashboardService
from core_pjt.perception import SPEC_PROMPT, check_vlm, normalize_vlm


async def _run_inline(function, *args):
    return function(*args)


class _ImageRequest:
    async def stream(self):
        buffer = io.BytesIO()
        Image.new('RGB', (8, 8)).save(buffer, 'JPEG')
        yield buffer.getvalue()


class _Backend:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = 0

    def describe(self, image):
        self.calls += 1
        return next(self.results)

    def close(self):
        pass


class Round3VlmTests(unittest.TestCase):
    def test_prompt_requests_multi_sentence_color_and_position(self):
        self.assertIn('2~3문장', SPEC_PROMPT)
        self.assertIn('색', SPEC_PROMPT)
        self.assertIn('위치', SPEC_PROMPT)
        self.assertIn('장애물', SPEC_PROMPT)

    def test_normalization_preserves_two_or_three_sentences(self):
        text = '파란 버스가 오른쪽에 있다. 사람이 가운데에 서 있다, 장애물 없음.'
        self.assertEqual(normalize_vlm(text), text)
        checks = check_vlm(text)
        self.assertTrue(checks['two_or_three_sentences'])
        self.assertFalse(checks['one_sentence'])
        self.assertEqual(checks['max_40_chars'], len(text) <= 40)
        three = '화면 오른쪽에 파란 버스가 있다. 가운데에 사람이 있다. 장애물 없음.'
        self.assertEqual(normalize_vlm(three), three)
        self.assertTrue(check_vlm(three)['two_or_three_sentences'])

    def test_nonconforming_output_is_preserved_and_rejected(self):
        one = '버스가 서 있다, 장애물 없음.'
        four = '버스가 있다. 사람이 있다. 도로가 있다. 장애물 없음.'
        for text in (one, four):
            with self.subTest(text=text):
                self.assertEqual(normalize_vlm(text), text)
                self.assertFalse(check_vlm(text)['two_or_three_sentences'])
        self.assertFalse(check_vlm('버스가 있다. 사람이 있다.')['obstacle_suffix'])

    def test_obstacle_suffix_accepts_korean_spacing_and_sentence_punctuation(self):
        for text in ('버스가 있다. 사람이 있다, 장애물없음!',
                     '버스가 있다. 사람이 있다, 장애물 있음。'):
            with self.subTest(text=text):
                self.assertTrue(check_vlm(text)['obstacle_suffix'])

    def test_dashboard_model_uses_improved_token_budget(self):
        service = DashboardService(Settings())
        self.assertEqual(service.settings.vlm_max_tokens, 150)
        with patch('core_pjt.models.ModelService.describe', return_value='ok') as describe:
            self.assertEqual(service.describe(object()), 'ok')
        self.assertEqual(describe.call_args.args[1:], (SPEC_PROMPT, 150))

    def _request_vlm(self, backend):
        from core_pjt import dashboard_server
        app = dashboard_server.create_app(Settings(), backend)
        endpoint = next(r.endpoint for r in app.routes if getattr(r, 'path', None) == '/api/vlm-describe')
        with patch.object(dashboard_server, 'run_in_threadpool', _run_inline):
            request = endpoint(_ImageRequest())
            with self.assertRaises(StopIteration) as finished:
                request.send(None)
        return finished.exception.value

    def test_endpoint_retries_one_invalid_answer_then_returns_valid_answer(self):
        answer = '파란 버스가 오른쪽에 있다. 사람이 가운데에 서 있다, 장애물 없음.'
        backend = _Backend(['버스가 있다, 장애물 없음.', answer])
        response = self._request_vlm(backend)
        self.assertEqual(backend.calls, 2)
        self.assertEqual(response['description'], answer)
        self.assertTrue(response['format_ok'])
        self.assertFalse(response['checks']['one_sentence'])
        self.assertEqual(response['checks']['max_40_chars'], len(answer) <= 40)

    def test_endpoint_rejects_two_invalid_answers_without_fabrication(self):
        backend = _Backend(['버스가 있다, 장애물 없음.', '버스가 있다, 장애물 없음.'])
        response = self._request_vlm(backend)
        self.assertEqual(backend.calls, 2)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(json.loads(response.body), {'error': 'vlm_failed'})

    def test_endpoint_does_not_retry_a_valid_answer(self):
        answer = '파란 버스가 오른쪽에 있다. 사람이 가운데에 서 있다, 장애물 없음.'
        backend = _Backend([answer])
        response = self._request_vlm(backend)
        self.assertEqual(backend.calls, 1)
        self.assertEqual(response['description'], answer)


if __name__ == '__main__':
    unittest.main()
