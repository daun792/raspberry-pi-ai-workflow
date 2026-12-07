import importlib
import unittest


class TextTests(unittest.TestCase):
    def setUp(self):
        self.p = importlib.import_module('core_pjt.perception')

    def test_summary_sorts_ties_and_filters_optional_noise(self):
        items = [{'label': label, 'confidence': score} for label, score in
                 [('person', .9), ('car', .9), ('person', .8), ('car', .8), ('tie', .9), ('bus', .2)]]
        self.assertEqual(self.p.summarize_objects(items, .5, total=True, exclude={'tie'}),
                         '총 4개 (car 2개, person 2개)')
        self.assertEqual(self.p.summarize_objects([]), '인식된 객체 없음')

    def test_normalize_preserves_all_sentences_and_has_no_old_40_character_limit(self):
        text = self.p.normalize_vlm(': 버스가 서 있다.\n장애물 있음.')
        self.assertEqual(text, '버스가 서 있다. 장애물 있음.')
        long = '화면 오른쪽에 파란 버스와 사람이 서 있다. ' * 2 + '장애물 없음.'
        self.assertEqual(self.p.normalize_vlm(long), long)
        self.assertTrue(self.p.vlm_format_ok(self.p.check_vlm(long)))
        self.assertTrue(self.p.vlm_format_ok(self.p.check_vlm(text)))

    def test_check_rejects_foreign_language_missing_suffix_and_wrong_sentence_count(self):
        for text in ['道路가 보인다. 사람이 있다, 장애물 있음.', '사람이 서 있다. 버스가 있다.',
                     '버스다, 장애물 없음.', '버스다. 사람이 있다. 나무가 있다. 장애물 없음.']:
            self.assertFalse(self.p.vlm_format_ok(self.p.check_vlm(text)), text)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('core_pjt.integration')

    def test_json_extracts_real_object_ignoring_think_fences_and_braces_in_strings(self):
        raw = '<think>추론 {}</think> 잡글 ```json\n{"objects":"person 4개","obstacle":"false","direction":"오른쪽","summary":"문자 { 포함}"}\n``` 끝 {}'
        result = self.m.parse_llm_output(raw)
        self.assertTrue(result['ok'])
        self.assertFalse(result['obstacle'])
        self.assertEqual(result['direction'], 'right')
        self.assertEqual(result['objects'], 'person 4개')

    def test_truncated_or_wrong_shape_outputs_have_fixed_safe_types(self):
        keys = {'ok', 'objects', 'obstacle', 'direction', 'summary'}
        for raw in ['<think>비공개 추론 {"direction":"up"}', '{"summary":"잘린', '[]', '{}',
                    '{"objects":[],"obstacle":{},"direction":"sideways","summary":null}']:
            result = self.m.parse_llm_output(raw)
            self.assertEqual(set(result), keys)
            self.assertFalse(result['ok'])
            self.assertEqual(result['direction'], 'none')
            self.assertIs(type(result['obstacle']), bool)
            self.assertIsInstance(result['summary'], str)
            self.assertNotIn('비공개', result['summary'])

    def test_conflict_requires_explicit_counts_and_preserves_original_quote(self):
        for vlm, expected in [('두 사람이 서 있다.', True), ('사람 4명이 있다.', False),
                              ('남성이 서 있다.', False), ('다섯 명의 사람이 있다.', True)]:
            result = self.m.compare_sources('person 4개, bus 1개', vlm)
            self.assertEqual(result['conflict'], expected, vlm)
            self.assertEqual(result['vlm_quote'], vlm)
        text = self.m.build_user_content('몇 명?', 'person 4개', '두 사람이 있다.', 'up',
                                         'Victory, 가리키는 방향: 위, 손가락 2개')
        for block in ['[YOLO 객체 인식]', '[VLM 장면 설명]', '[손 제스처]', '[출처 비교]', '[사용자 질문]']:
            self.assertIn(block, text)
        self.assertIn('손가락 2개', text)

    def test_compound_korean_counts_are_not_parsed_as_suffix_units(self):
        for text, want in [('열두 명의 사람이 있다.', 12), ('스물한 사람이 있다.', 21),
                           ('사람 열한 명이 보인다.', 11), ('대한 사람이 있다.', None)]:
            result = self.m.compare_sources('person 2개', text)
            self.assertEqual(result['vlm_people'], want, text)

    def test_truncated_enclosing_json_does_not_promote_nested_answer(self):
        answer = '{"objects":"person 1개","obstacle":false,"direction":"up","summary":"위다."}'
        for raw in ['{"response":' + answer, '[' + answer + ']', '{"response":' + answer + '}']:
            self.assertFalse(self.m.parse_llm_output(raw)['ok'], raw)


if __name__ == '__main__':
    unittest.main()
