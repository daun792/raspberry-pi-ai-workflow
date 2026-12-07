import json
import unittest

from core_pjt import workflow
from core_pjt import workflow_server


class SequenceTests(unittest.TestCase):
    def test_parser_preserves_then_array(self):
        call = workflow.parse_tool_call(json.dumps({
            'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
            'then': [{'direction': 'up', 'steps': 1}], 'message': '이동'}))
        self.assertEqual(call['then'], [{'direction': 'up', 'steps': 1}])

    def test_explicit_sequence_is_confirmed_in_user_order(self):
        proposed = {'tool': 'move', 'args': {'direction': 'down', 'steps': 9},
                    'then': [{'direction': 'left', 'steps': 3}]}
        call = workflow.apply_rules(proposed, '오른쪽 2칸 가고 위로 1칸 가', [], 'unknown')
        self.assertEqual(call['args'], {'direction': 'right', 'steps': 2})
        self.assertEqual(call['then'], [{'direction': 'up', 'steps': 1}])
        self.assertIn('2칸', call['message'])
        self.assertIn('1칸', call['message'])
        self.assertTrue(hasattr(workflow_server, 'device_message'))
        self.assertEqual(workflow_server.device_message(call), '오른쪽 → 위 순서로 이동합니다.')

    def test_unsupported_model_sequence_does_not_add_movements(self):
        call = workflow.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
                                    'then': [{'direction': 'up', 'steps': 1}]},
                                   '오른쪽 2칸 가', [], 'unknown')
        self.assertEqual(call['args'], {'direction': 'right', 'steps': 2})
        self.assertNotIn('then', call)

    def test_scene_directions_are_not_added_as_implicit_moves(self):
        call = workflow.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1},
                                    'then': [{'direction': 'up', 'steps': 1}]},
                                   '오른쪽 버스 그리고 위 1칸 가', [], 'unknown')
        self.assertNotIn('then', call)

    def test_multiple_sequence_steps_default_to_one_when_unspecified(self):
        call = workflow.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}},
                                   '오른쪽으로 가고 위로 가고 왼쪽으로 3칸 가', [], 'unknown')
        self.assertEqual(call['args'], {'direction': 'right', 'steps': 1})
        self.assertEqual(call['then'], [{'direction': 'up', 'steps': 1}, {'direction': 'left', 'steps': 3}])

    def test_device_message_for_ask_omits_steps(self):
        call = {'tool': 'ask', 'args': {'steps': 2}, 'message': '어느 쪽으로 2칸 갈까요?'}
        self.assertTrue(hasattr(workflow_server, 'device_message'))
        self.assertEqual(workflow_server.device_message(call), '어느 쪽으로 갈까요?')

    def test_description_and_cancel_do_not_turn_into_sequence(self):
        proposal = {'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
                    'then': [{'direction': 'up', 'steps': 1}]}
        for prompt in ('오른쪽 2칸 가고 위로 1칸 가지 마', '오른쪽으로 가면 위에 뭐가 보여?'):
            with self.subTest(prompt=prompt):
                self.assertEqual(workflow.apply_rules(proposal, prompt, [], 'unknown')['tool'], 'describe')
