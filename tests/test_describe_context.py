import unittest

from core_pjt.workflow import apply_rules


class DescriptionContextTests(unittest.TestCase):
    def test_description_overrides_model_move_with_observation(self):
        result = apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                             '앞에 뭐가 보여?', [], 'unknown',
                             vlm_description='사람이 보입니다.', yolo_summary='person 1개')
        self.assertEqual(result['tool'], 'describe')
        self.assertEqual(result['args'], {})
        self.assertIn('사람이 보입니다.', result['message'])
        self.assertIn('장면 분석', result['message'])
        self.assertIn('person 1개', result['message'])
        self.assertIn('객체 인식', result['message'])

    def test_count_question_uses_object_detector_not_vlm_count(self):
        result = apply_rules({'tool': 'ask', 'args': {}}, '사람이 몇 명이야?', [], 'unknown',
                             vlm_description='사람이 두 명 있습니다.', yolo_summary='person 1개')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('person 1개', result['message'])
        self.assertNotIn('두 명', result['message'])

    def test_placeholder_describe_uses_available_vlm(self):
        result = apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'},
                             '앞에 뭐가 보여?', [], 'unknown', vlm_description='컵이 보입니다.')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('컵이 보입니다.', result['message'])

    def test_meaningful_describe_is_grounded_in_sources(self):
        result = apply_rules({'tool': 'describe', 'args': {}, 'message': '컵이 보입니다.'},
                             '앞에 뭐가 보여?', [], 'unknown', vlm_description='물체가 있습니다.')
        self.assertIn('물체가 있습니다.', result['message'])
        self.assertIn('객체 인식 결과 없음', result['message'])

    def test_yolo_overrides_model_describe_for_count_question(self):
        result = apply_rules({'tool': 'describe', 'args': {}, 'message': '사람이 두 명 있습니다.'},
                             '사람이 몇 명이야?', [], 'unknown',
                             vlm_description='사람이 두 명 있습니다.', yolo_summary='person 1개')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('person 1개', result['message'])
        self.assertNotIn('두 명', result['message'])

    def test_animal_and_vehicle_count_do_not_move(self):
        for prompt in ['고양이가 몇 마리야?', '자동차가 몇 대야?']:
            with self.subTest(prompt=prompt):
                result = apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                                     prompt, [], 'unknown', yolo_summary='cat 2개, car 1개')
                self.assertEqual(result['tool'], 'describe')
                self.assertIn('cat 2개, car 1개', result['message'])

    def test_count_with_missing_yolo_does_not_invent_count(self):
        result = apply_rules({'tool': 'describe', 'args': {}, 'message': '사람이 두 명 있습니다.'},
                             '사람이 몇 명이야?', [], 'unknown',
                             vlm_description='사람이 두 명 있습니다.', yolo_summary='')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('개수를 확인할 수 없습니다', result['message'])
        self.assertNotIn('두 명', result['message'])

    def test_scene_labels_object_and_vlm_and_marks_obstacle_as_estimate(self):
        result = apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'},
                             '앞에 뭐가 보여?', [], 'unknown',
                             vlm_description='TV가 보입니다, 장애물 없음.', yolo_summary='person 1개')
        self.assertIn('person 1개', result['message'])
        self.assertIn('TV가 보입니다, 장애물 없음.', result['message'])
        self.assertIn('객체 인식', result['message'])
        self.assertIn('장면 분석', result['message'])
        self.assertIn('장애물 유무는 추정', result['message'])

    def test_missing_observations_do_not_claim_any_scene(self):
        result = apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                             '앞에 뭐가 보여?', [], 'unknown')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('설명할 수 없', result['message'])

    def test_stop_takes_priority_over_scene_context(self):
        result = apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                             '정지해줘', [], 'unknown', vlm_description='사람이 있습니다.')
        self.assertEqual(result['tool'], 'describe')
        self.assertIn('취소', result['message'])

    def test_explicit_movement_is_not_replaced_by_scene_context(self):
        result = apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                             '오른쪽으로 2칸 가', [], 'unknown', vlm_description='사람이 있습니다.')
        self.assertEqual(result['tool'], 'move')
        self.assertEqual(result['args'], {'direction': 'right', 'steps': 2})


if __name__ == '__main__':
    unittest.main()
