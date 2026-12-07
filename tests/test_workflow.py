import importlib
import json
import unittest


def history_pair(prompt='저쪽으로 2칸 가', tool='ask', args=None):
    return [
        {'role': 'user', 'content': prompt},
        {'role': 'assistant', 'content': json.dumps({
            'tool': tool, 'args': {'steps': 2} if args is None else args,
            'message': '어느 쪽으로 갈까요?'}, ensure_ascii=False)},
    ]


class WorkflowTests(unittest.TestCase):
    def module(self):
        try:
            return importlib.import_module('core_pjt.workflow')
        except ModuleNotFoundError:
            self.fail('Task1 workflow 구현이 아직 없습니다.')

    def assert_call(self, call, tool, args):
        self.assertEqual(call['tool'], tool)
        self.assertEqual(call['args'], args)
        self.assertIsInstance(call['message'], str)
        self.assertTrue(call['message'].strip())

    def test_direction_without_evidence_becomes_confirmation_with_guess(self):
        m = self.module()
        proposed = m.parse_tool_call('{"tool":"move","args":{"direction":"right","steps":2}}')
        result = m.apply_rules(proposed, '저쪽으로 2칸 가', [], 'unknown')
        self.assert_call(result, 'ask', {'steps': 2, 'guess': 'right'})
        self.assertIn('오른쪽', result['message'])

    def test_explicit_ask_guess_survives_parsing_and_confirmation(self):
        m = self.module()
        parsed = m.parse_tool_call('{"tool":"ask","args":{"steps":2,"guess":"left"}}')
        self.assert_call(parsed, 'ask', {'steps': 2, 'guess': 'left'})
        result = m.apply_rules(parsed, '저쪽으로 2칸 가', [], 'unknown')
        self.assert_call(result, 'ask', {'steps': 2, 'guess': 'left'})

    def test_yes_confirms_only_the_immediately_pending_guess(self):
        m = self.module()
        history = history_pair(args={'steps': 2, 'guess': 'right'})
        for model_tool in ('describe', 'ask', 'move'):
            with self.subTest(model_tool=model_tool):
                result = m.apply_rules({'tool': model_tool, 'args': {}, 'message': '답변'}, '응', history, 'unknown')
                self.assert_call(result, 'move', {'direction': 'right', 'steps': 2})
        history += history_pair('취소', 'describe', {})
        result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'}, '응', history, 'unknown')
        self.assert_call(result, 'describe', {})

    def test_no_does_not_confirm_the_proposed_direction(self):
        m = self.module()
        history = history_pair(args={'steps': 2, 'guess': 'right'})
        for tool in ('describe', 'ask', 'move'):
            with self.subTest(tool=tool):
                result = m.apply_rules({'tool': tool, 'args': {'direction': 'right'}, 'message': '답변'}, '아니', history, 'right')
                self.assertNotEqual(result['tool'], 'move')

    def test_stale_or_invalid_guess_cannot_be_confirmed(self):
        m = self.module()
        cases = [history_pair(args={'steps': 2, 'guess': 'diagonal'}),
                 history_pair(args={'steps': 2, 'guess': 'right'}) + [{'role': 'user', 'content': '다른 질문'}]]
        for history in cases:
            with self.subTest(history=history):
                result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'}, '응', history, 'unknown')
                self.assertNotEqual(result['tool'], 'move')

    def test_guess_without_explicit_steps_defaults_to_one(self):
        result = self.module().apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'}, '네',
                                           history_pair(args={'guess': 'up'}), 'unknown')
        self.assert_call(result, 'move', {'direction': 'up', 'steps': 1})

    def test_direction_reply_resumes_an_ask_without_explicit_steps(self):
        m = self.module()
        for args in ({}, {'guess': 'right'}):
            with self.subTest(args=args):
                result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'},
                                       '왼쪽', history_pair(args=args), 'unknown')
                self.assert_call(result, 'move', {'direction': 'left', 'steps': 1})

    def test_explicit_reply_keeps_active_ask_steps_even_if_model_describes(self):
        result = self.module().apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'},
                                           '왼쪽', history_pair(args={'steps': 2}), 'unknown')
        self.assert_call(result, 'move', {'direction': 'left', 'steps': 2})

    def test_non_immediate_ask_does_not_resume_or_supply_steps(self):
        m = self.module()
        history = history_pair(args={'steps': 2}) + [{'role': 'user', 'content': '다른 질문'}]
        self.assertIsNone(m.pending_steps(history))
        result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'},
                               '왼쪽', history, 'unknown')
        self.assert_call(result, 'describe', {})

    def test_parser_reads_fenced_json_after_thinking_and_normalizes_direction(self):
        raw = '<think>검토</think>\n```json\n{"tool":"move","args":{"direction":"오른쪽","steps":"3"},"message":"이동"}\n```'
        self.assert_call(self.module().parse_tool_call(raw), 'move', {'direction': 'right', 'steps': 3})

    def test_parser_does_not_promote_nested_move_from_truncated_outer_json(self):
        m = self.module()
        for raw in ['{"wrapper": {"tool":"move","args":{"direction":"up","steps":2}}',
                    '[{"tool":"move","args":{"direction":"up","steps":2}}',
                    '{broken {"tool":"move","args":{"direction":"up","steps":2}}',
                    '{"tool":"move","args":{"direction":"right","steps":2}']:
            with self.subTest(raw=raw):
                self.assert_call(m.parse_tool_call(raw), 'describe', {})

    def test_parser_rejects_missing_unknown_and_multiple_tools(self):
        m = self.module()
        for raw in ['', None, 'null', '[]', '{"tool":"fly"}', '{"args":{}}',
                    '{"tool":"describe"} {"tool":"move","args":{"direction":"up"}}']:
            with self.subTest(raw=raw):
                self.assert_call(m.parse_tool_call(raw), 'describe', {})

    def test_parser_missing_move_direction_asks_and_preserves_known_steps(self):
        self.assert_call(self.module().parse_tool_call(
            '{"tool":"move","args":{"steps":4},"message":"앞으로 이동합니다"}'),
            'ask', {'steps': 4})

    def test_parser_preserves_ask_steps_but_removes_other_args(self):
        self.assert_call(self.module().parse_tool_call(
            '{"tool":"ask","args":{"steps":3,"direction":"left"}}'), 'ask', {'steps': 3})

    def test_parser_steps_are_safe_bounded_integers(self):
        m = self.module()
        cases = [(0, 1), (-2, 1), (11, 10), ('99999999999999999999999999', 10),
                 ('9' * 5000, 10), (True, 1), (False, 1), (None, 1),
                 (float('nan'), 1), (float('inf'), 1), (-float('inf'), 1),
                 (3.9, 3), ('bad', 1), ([], 1), ({}, 1)]
        for value, want in cases:
            with self.subTest(value=str(value)[:40]):
                result = m.parse_tool_call(json.dumps({'tool': 'move', 'args': {'direction': 'up', 'steps': value}}))
                self.assertEqual(result['args'], {'direction': 'up', 'steps': want})
                self.assertIs(type(result['args']['steps']), int)

    def test_parser_handles_huge_numeric_literal_without_crashing(self):
        raw = '{"tool":"move","args":{"direction":"up","steps":' + '9' * 5000 + '}}'
        self.assert_call(self.module().parse_tool_call(raw), 'move', {'direction': 'up', 'steps': 10})

    def test_direction_words_have_boundaries(self):
        m = self.module()
        for text, want in [('위 2칸 가', 'up'), ('위', 'up'), ('아래로 한 칸만 가줘', 'down'),
                           ('왼쪽으로, 5칸 이동.', 'left'), ('오른쪽으로 가', 'right'),
                           ('버스 위치로 가', None), ('위험해', None), ('밑줄을 그어', None),
                           ('bright', None), ('앞으로 2칸 가', None)]:
            with self.subTest(text=text):
                self.assertEqual(m.said_direction(text), want)

    def test_negated_direction_does_not_win(self):
        m = self.module()
        self.assertEqual(m.said_direction('왼쪽 말고 오른쪽으로 2칸 가'), 'right')
        self.assertIsNone(m.said_direction('왼쪽 말고 가'))

    def test_steps_read_korean_and_numeric_counts_and_clip(self):
        m = self.module()
        for text, want in [('두 칸 가', 2), ('아래로 한 칸만 가줘', 1), ('왼쪽으로, 5칸 이동.', 5),
                           ('세 칸', 3), ('10칸', 10), ('999999999999999999999칸', 10),
                           ('0칸', 1), ('-3칸', 1), ('앞에 3명 있어', None), ('왼쪽', None)]:
            with self.subTest(text=text):
                self.assertEqual(m.said_steps(text), want)

    def test_direction_evidence_ignores_model_and_perception_blocks(self):
        m = self.module()
        prompt = '[YOLO 객체 인식] person 3개\n[VLM 장면 설명] 오른쪽에 버스\n[손 제스처] 위\n[사용자 질문] 저쪽으로 가'
        self.assertFalse(m.has_direction_evidence(prompt, [], 'unknown'))
        self.assertTrue(m.has_direction_evidence(prompt, [], 'left'))
        self.assertTrue(m.has_direction_evidence('아래', [], 'unknown'))

    def test_move_without_evidence_becomes_ask_and_keeps_prompt_steps(self):
        m = self.module()
        result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '오른쪽으로 이동합니다'}, '저쪽으로 2칸 가', [], 'unknown')
        self.assert_call(result, 'ask', {'steps': 2, 'guess': 'right'})
        self.assertIn('오른쪽', result['message'])

    def test_current_direction_wins_over_previous_hand_and_model(self):
        m = self.module()
        result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '오른쪽'}, '아래로 3칸 가', history_pair('왼쪽으로 가'), 'up')
        self.assert_call(result, 'move', {'direction': 'down', 'steps': 3})
        self.assertIn('아래', result['message'])
        self.assertIn('3칸', result['message'])

    def test_previous_question_direction_wins_over_hand_and_model(self):
        result = self.module().apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '오른쪽'}, '그쪽으로 4칸 가', history_pair('왼쪽으로 가'), 'up')
        self.assert_call(result, 'move', {'direction': 'left', 'steps': 4})

    def test_hand_direction_wins_over_invented_model_direction(self):
        result = self.module().apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '오른쪽'}, '이쪽으로 2칸 가', [], 'up')
        self.assert_call(result, 'move', {'direction': 'up', 'steps': 2})

    def test_previous_direction_uses_latest_user_only(self):
        m = self.module()
        history = history_pair('오른쪽으로 가', 'move', {'direction': 'right', 'steps': 1}) + history_pair('저쪽으로 2칸 가')
        self.assertFalse(m.has_direction_evidence('그쪽', history, 'unknown'))
        result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '오른쪽'}, '그쪽', history, 'unknown')
        self.assert_call(result, 'ask', {'steps': 2, 'guess': 'right'})

    def test_previous_direction_ignores_vlm_and_assistant_proposal(self):
        m = self.module()
        history = history_pair('[VLM 장면 설명] 오른쪽에 버스\n[사용자 질문] 저쪽으로 2칸 가')
        history[-1]['content'] = '{"tool":"ask","args":{"steps":2},"message":"왼쪽으로 갈까요?"}'
        self.assertFalse(m.has_direction_evidence('그쪽', history, 'unknown'))

    def test_pending_steps_only_uses_last_assistant_ask(self):
        m = self.module()
        history = history_pair()
        self.assertEqual(m.pending_steps(history), 2)
        history += history_pair('왼쪽', 'move', {'direction': 'left', 'steps': 2})
        self.assertIsNone(m.pending_steps(history))
        history += history_pair('뭐가 보여?', 'describe', {})
        self.assertIsNone(m.pending_steps(history))

    def test_pending_steps_does_not_accept_truncated_or_unknown_assistant(self):
        m = self.module()
        for value in ['{broken', '{"tool":"move","args":{"steps":2}}', '{"tool":"ask","args":{}}']:
            with self.subTest(value=value):
                self.assertIsNone(m.pending_steps([{'role': 'assistant', 'content': value}]))

    def test_pending_direction_reply_moves_even_when_model_describes(self):
        m = self.module()
        for tool in ['describe', 'ask', 'move']:
            with self.subTest(tool=tool):
                result = m.apply_rules({'tool': tool, 'args': {'direction': 'right', 'steps': 1}, 'message': '답변'}, '왼쪽', history_pair(), 'unknown')
                self.assert_call(result, 'move', {'direction': 'left', 'steps': 2})

    def test_pending_polite_direction_reply_preserves_steps(self):
        m = self.module()
        for prompt, direction in [('오른쪽이요', 'right'), ('오른쪽으로요', 'right'),
                                  ('왼쪽이에요', 'left'), ('위로요', 'up'), ('아래입니다', 'down')]:
            with self.subTest(prompt=prompt):
                self.assertEqual(m.said_direction(prompt), direction)
                result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '답변'}, prompt, history_pair(), 'unknown')
                self.assert_call(result, 'move', {'direction': direction, 'steps': 2})

    def test_polite_suffix_does_not_make_direction_substrings_evidence(self):
        m = self.module()
        for prompt in ['위치요', '위험이요', '밑줄이에요']:
            with self.subTest(prompt=prompt):
                self.assertIsNone(m.said_direction(prompt))

    def test_pending_new_explicit_steps_override_remembered_count(self):
        result = self.module().apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 1}, 'message': '답변'}, '아래로 4칸 가', history_pair(), 'unknown')
        self.assert_call(result, 'move', {'direction': 'down', 'steps': 4})

    def test_new_description_question_does_not_resume_pending_movement(self):
        m = self.module()
        for prompt in ['왼쪽에 뭐가 있어?', '사람이 몇 명이야?', '위에 있는 물체를 설명해줘']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'up', 'steps': 2}, 'message': '이동합니다'}, prompt, history_pair(), 'up')
                self.assert_call(result, 'describe', {})
                self.assertNotIn('이동합니다', result['message'])

    def test_visible_object_movement_without_direction_is_ask(self):
        m = self.module()
        for prompt in ['보이는 버스 쪽으로 2칸 가', '보이는 버스 쪽으로 2칸 이동해',
                       '앞에 있어 보이는 버스 쪽으로 2칸 가']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'}, prompt, [], 'unknown')
                self.assert_call(result, 'ask', {'steps': 2, 'guess': 'right'})

    def test_description_guard_keeps_explicit_movement_and_model_intent(self):
        m = self.module()
        prompt = '보이는 버스 쪽으로 2칸 가'
        result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'}, prompt, [], 'up')
        self.assert_call(result, 'move', {'direction': 'up', 'steps': 2})
        result = m.apply_rules({'tool': 'describe', 'args': {}, 'message': '버스가 있습니다.'}, prompt, [], 'up')
        self.assert_call(result, 'describe', {})

    def test_show_suffix_after_movement_imperative_keeps_move(self):
        m = self.module()
        for prompt in ['오른쪽으로 2칸 가 보여줘', '오른쪽으로 2칸 가 보여 주세요']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'}, prompt, [], 'unknown')
                self.assert_call(result, 'move', {'direction': 'right', 'steps': 2})

    def test_conditional_movement_scene_question_stays_description(self):
        result = self.module().apply_rules(
            {'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'},
            '오른쪽으로 가면 뭐가 있어?', history_pair(), 'right')
        self.assert_call(result, 'describe', {})

    def test_cancellation_does_not_resume_pending_movement(self):
        m = self.module()
        for prompt in ['취소', '왼쪽으로 가지 마', '이동하지 마', '그만', '멈춰']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'left', 'steps': 2}, 'message': '이동'}, prompt, history_pair(), 'left')
                self.assert_call(result, 'describe', {})

    def test_stop_line_noun_does_not_cancel_explicit_movement(self):
        result = self.module().apply_rules(
            {'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'},
            '정지선 쪽으로 오른쪽 2칸 가', [], 'unknown')
        self.assert_call(result, 'move', {'direction': 'right', 'steps': 2})

    def test_real_stop_and_cancel_commands_still_stop(self):
        m = self.module()
        for prompt in ['취소', '취소해줘', '정지', '정지해줘', '정지해 주세요', '중지해주세요', '멈춰줘']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'right', 'steps': 2}, 'message': '이동'}, prompt, history_pair(), 'right')
                self.assert_call(result, 'describe', {})

    def test_polite_negative_movement_requests_do_not_move(self):
        m = self.module()
        for prompt in ['왼쪽으로 가지 말아줘', '위로 이동하지 말아 줘', '아래로 움직이지 말아줘']:
            with self.subTest(prompt=prompt):
                result = m.apply_rules({'tool': 'move', 'args': {'direction': 'left', 'steps': 2}, 'message': '이동'}, prompt, history_pair(), 'left')
                self.assert_call(result, 'describe', {})

    def test_completed_move_does_not_reuse_old_pending_count(self):
        history = history_pair() + history_pair('왼쪽', 'move', {'direction': 'left', 'steps': 2})
        result = self.module().apply_rules({'tool': 'move', 'args': {'direction': 'down', 'steps': 2}, 'message': '이동'}, '아래로 가', history, 'unknown')
        self.assert_call(result, 'move', {'direction': 'down', 'steps': 1})

    def test_unknown_direction_without_count_ignores_hallucinated_steps(self):
        m = self.module()
        for tool in ['move', 'ask']:
            with self.subTest(tool=tool):
                result = m.apply_rules({'tool': tool, 'args': {'direction': 'right', 'steps': 8}, 'message': '이동'}, '저쪽으로 가', [], 'unknown')
                expected = {'steps': 1, 'guess': 'right'} if tool == 'move' else {'steps': 1}
                self.assert_call(result, 'ask', expected)

    def test_current_count_and_active_pending_override_hallucinated_steps(self):
        m = self.module()
        call = {'tool': 'move', 'args': {'direction': 'right', 'steps': 8}, 'message': '이동'}
        self.assert_call(m.apply_rules(call, '아래로 3칸 가', history_pair(), 'unknown'),
                         'move', {'direction': 'down', 'steps': 3})
        self.assert_call(m.apply_rules(call, '아래', history_pair(), 'unknown'),
                         'move', {'direction': 'down', 'steps': 2})

    def test_ask_with_known_direction_can_be_resolved(self):
        result = self.module().apply_rules({'tool': 'ask', 'args': {'steps': 1}, 'message': '방향?'}, '이쪽으로 2칸 이동해', [], 'up')
        self.assert_call(result, 'move', {'direction': 'up', 'steps': 2})

    def test_count_description_uses_detector_result(self):
        result = self.module().apply_rules(
            {'tool': 'describe', 'args': {}, 'message': '사람이 3명 있습니다.'},
            '사람이 몇 명이야?', history_pair(), 'unknown', yolo_summary='person 1개')
        self.assert_call(result, 'describe', {})
        self.assertIn('person 1개', result['message'])
        self.assertNotIn('3명', result['message'])


if __name__ == '__main__':
    unittest.main()
