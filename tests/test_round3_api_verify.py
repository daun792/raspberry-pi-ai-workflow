import unittest
import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import round3_api_verify as verify


class VerifyTests(unittest.TestCase):
    def test_manual_template_lists_all_required_items_without_claiming_pass(self):
        with TemporaryDirectory() as tmp:
            template = Path(tmp) / 'manual.json'
            with (patch.object(verify, 'run_baseline') as baseline,
                  patch.object(verify, 'run_device') as device):
                try:
                    code = verify.main(['--write-manual-template', str(template)])
                except SystemExit as exc:
                    self.fail(f'수동 관찰 양식 생성 기능이 없습니다: {exc}')
            self.assertEqual(code, 0)
            payload = json.loads(template.read_text(encoding='utf-8'))
            self.assertEqual(payload['version'], 1)
            self.assertEqual({item['id'] for item in payload['observations']}, set(verify.MANUAL_ITEMS))
            self.assertTrue(all(item['status'] == '' for item in payload['observations']))
            self.assertEqual(verify.load_manual_observations(template), {})
            baseline.assert_not_called()
            device.assert_not_called()

    def test_manual_observation_requires_real_evidence_and_preserves_provenance(self):
        with TemporaryDirectory() as tmp:
            evidence = Path(tmp) / 'observation.txt'
            evidence.write_text('2026-11-22: LEFT와 RIGHT가 각각 세 번 점멸함', encoding='utf-8')
            record = Path(tmp) / 'manual.json'
            record.write_text(json.dumps({'version': 1, 'observations': [{
                'id': 'D2-physical', 'status': 'PASS', 'observer': '직접 확인자',
                'observed_at': '2026-11-22T20:00:00+09:00',
                'description': '좌우 LED의 세 번 점멸을 확인함', 'evidence': 'observation.txt'}]}, ensure_ascii=False), encoding='utf-8')
            loader = getattr(verify, 'load_manual_observations', None)
            self.assertTrue(callable(loader), '수동 관찰 근거를 검증하는 기능이 필요합니다')
            observations = loader(record)
            rows = []
            verify.manual_checks(rows, observations)
            row = next(row for row in rows if row['id'] == 'D2-physical')
            self.assertEqual(row['status'], 'PASS')
            self.assertEqual(row['source'], 'manual')
            self.assertEqual(row['evidence']['sha256'], hashlib.sha256(evidence.read_bytes()).hexdigest())
            self.assertTrue(any(r['id'] == 'D3-physical' and r['status'] == 'SKIP' for r in rows))

    def test_manual_observation_rejects_missing_evidence_and_missing_provenance(self):
        loader = getattr(verify, 'load_manual_observations', None)
        self.assertTrue(callable(loader), '수동 관찰 근거를 검증하는 기능이 필요합니다')
        with TemporaryDirectory() as tmp:
            record = Path(tmp) / 'manual.json'
            cases = [
                {'id': 'D2-physical', 'status': 'PASS', 'observer': '확인자',
                 'observed_at': '2026-11-22T20:00:00+09:00', 'description': '좌우 LED 점멸 확인', 'evidence': 'missing.txt'},
                {'id': 'D2-physical', 'status': 'PASS', 'observer': '',
                 'observed_at': '2026-11-22T20:00:00+09:00', 'description': '좌우 LED 점멸 확인', 'evidence': 'exists.txt'},
                {'id': 'D2-physical', 'status': 'PASS', 'observer': '확인자',
                 'observed_at': '2026-11-22', 'description': '좌우 LED 점멸 확인', 'evidence': 'exists.txt'},
            ]
            (Path(tmp) / 'exists.txt').write_text('직접 관찰한 결과 기록', encoding='utf-8')
            for item in cases:
                with self.subTest(item=item):
                    record.write_text(json.dumps({'version': 1, 'observations': [item]}, ensure_ascii=False), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        loader(record)

    def test_numbered_coverage_never_treats_partial_or_missing_results_as_complete(self):
        aggregate = getattr(verify, 'numbered_coverage', None)
        self.assertTrue(callable(aggregate), '명세 번호별 검증 범위 집계가 필요합니다')
        rows = [{'id': 'A1-A5-baseline', 'status': 'PASS', 'baseline_mode': 'quick', 'source': 'automatic'}]
        result = aggregate(rows)
        self.assertEqual(set(result), {*(f'A{i}' for i in range(1, 10)), *(f'D{i}' for i in range(1, 6)), *(f'R{i}' for i in range(1, 11))})
        self.assertEqual(result['A4']['status'], 'SKIP')
        self.assertEqual(result['D2']['status'], 'SKIP')
        self.assertFalse(verify.is_complete(rows))

    def test_numbered_coverage_does_not_treat_partial_runs_as_complete(self):
        coverage = verify.numbered_coverage([])
        self.assertEqual(set(coverage), {*(f'A{i}' for i in range(1, 10)),
                                         *(f'D{i}' for i in range(1, 6)),
                                         *(f'R{i}' for i in range(1, 11))})
        self.assertTrue(all(item['status'] == 'SKIP' for item in coverage.values()))
        self.assertFalse(verify.is_complete([{'id': 'A7-400', 'status': 'PASS'}]))

    def test_numbered_coverage_requires_each_subcheck_and_preserves_failure(self):
        rows = [{'id': 'A6-stream', 'status': 'PASS'}, {'id': 'A6-400', 'status': 'PASS'}]
        self.assertEqual(verify.numbered_coverage(rows)['A6']['status'], 'SKIP')
        rows.append({'id': 'A6-502', 'status': 'FAIL'})
        self.assertEqual(verify.numbered_coverage(rows)['A6']['status'], 'FAIL')
        rows[-1]['status'] = 'PASS'
        self.assertEqual(verify.numbered_coverage(rows)['A6']['status'], 'PASS')

    def test_numbered_coverage_labels_manual_and_rejects_bare_physical_pass(self):
        rows = [{'id': 'D3-response', 'status': 'PASS'}, {'id': 'D3-empty-text', 'status': 'PASS'},
                {'id': 'D3-physical', 'status': 'PASS'}]
        self.assertEqual(verify.numbered_coverage(rows)['D3']['status'], 'SKIP')
        rows[-1]['source'] = 'manual'
        rows[-1]['evidence'] = {'path': 'physical.txt', 'sha256': 'a' * 64}
        self.assertEqual(verify.numbered_coverage(rows)['D3']['status'], 'SKIP')
        rows[-1]['observation'] = {'id': 'D3-physical', 'status': 'PASS', 'observer': '확인자',
            'observed_at': '2026-11-22T20:00:00+09:00', 'description': '네 방향을 확인함',
            'evidence': 'physical.txt', 'evidence_sha256': 'a' * 64}
        self.assertEqual(verify.numbered_coverage(rows)['D3']['status'], 'SKIP')
        rows[-1]['evidence']['copy'] = 'manual_evidence/' + 'a' * 64 + '.bin'
        item = verify.numbered_coverage(rows)['D3']
        self.assertEqual(item['status'], 'PASS')
        self.assertEqual(item['verification'], 'automatic+manual')

    def test_completion_requires_every_number_and_scenarios(self):
        all_ids = {item for required in verify.NUMBER_REQUIREMENTS.values() for item in required}
        all_ids.update(verify.MANUAL_ITEMS)
        rows = [{'id': item, 'status': 'PASS'} for item in all_ids]
        # Physical and feature checks require explicit human provenance and an
        # evidence digest; a bare PASS must never imply physical verification.
        self.assertFalse(verify.is_complete(rows))
        for row in rows:
            if row['id'] in verify.MANUAL_ITEMS:
                row['source'] = 'manual'
                row['evidence'] = {'path': 'physical.txt', 'sha256': 'a' * 64,
                    'copy': 'manual_evidence/' + 'a' * 64 + '.bin'}
                row['observation'] = {'id': row['id'], 'status': 'PASS', 'observer': '확인자',
                    'observed_at': '2026-11-22T20:00:00+09:00', 'description': '실제로 확인함',
                    'evidence': 'physical.txt', 'evidence_sha256': 'a' * 64}
        self.assertTrue(verify.is_complete(rows))
        self.assertFalse(verify.is_complete([row for row in rows if row['id'] != 'D3-physical']))
        rows.append({'id': 'D3-response', 'status': 'FAIL'})
        self.assertFalse(verify.is_complete(rows))

    def test_full_run_only_completes_with_all_auto_and_verified_manual_evidence(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'observed.txt').write_text('실기기 관찰 결과를 각각 확인한 기록', encoding='utf-8')
            manual_file = directory / 'manual.json'
            observations = [{'id': item, 'status': 'PASS', 'observer': '확인자',
                'observed_at': '2026-11-22T20:00:00+09:00', 'description': title,
                'evidence': 'observed.txt'} for item, title in verify.MANUAL_ITEMS.items()]
            manual_file.write_text(json.dumps({'version': 1, 'observations': observations}, ensure_ascii=False), encoding='utf-8')
            output = directory / 'result'
            def complete_auto(url, output_path, quick, rows):
                automatic = {item for required in verify.NUMBER_REQUIREMENTS.values() for item in required}
                for item in automatic - set(verify.MANUAL_ITEMS):
                    verify.add(rows, item, item, True, '모의 자동 검사')
                return True
            with (patch.object(verify, 'run_baseline', side_effect=complete_auto),
                  patch.object(verify, 'run_error_contracts'), patch.object(verify, 'run_device')):
                code = verify.main(['--device', '172.30.1.98', '--manual-evidence', str(manual_file), '--output', str(output)])
            result = json.loads((output / 'round3-results.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 0)
            self.assertTrue(result['all_requirements_verified'])
            self.assertTrue(all(value['status'] == 'PASS' for value in result['coverage_by_number'].values()))
            self.assertEqual(next(row for row in result['results'] if row['id'] == 'D3-physical')['source'], 'manual')

    def test_manual_attestations_are_explicit_labeled_and_do_not_override_errors(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'observations.json'
            (Path(tmp) / 'evidence.txt').write_text('실물 관찰 기록', encoding='utf-8')
            path.write_text(json.dumps({'version': 1, 'observations': [{'id': 'D3-physical', 'status': 'PASS',
                'observer': 'tester', 'observed_at': '2026-11-22T20:00:00+09:00',
                'description': 'OLED에서 네 방향 표시를 확인', 'evidence': 'evidence.txt'}]}, ensure_ascii=False), encoding='utf-8')
            observations = verify.load_manual_observations(path)
            rows = [{'id': 'D3-response', 'status': 'FAIL'}, {'id': 'D3-empty-text', 'status': 'PASS'}]
            verify.manual_checks(rows, observations)
            item = next(row for row in rows if row['id'] == 'D3-physical')
            self.assertEqual(item['status'], 'PASS')
            self.assertEqual(item['source'], 'manual')
            self.assertIn('evidence.txt', item['detail'])
            self.assertEqual(verify.numbered_coverage(rows)['D3']['status'], 'FAIL')

    def test_manual_attestations_reject_unidentified_unsubstantiated_or_duplicate_entries(self):
        good = {'id': 'D3-physical', 'status': 'PASS', 'observer': 'tester',
                'observed_at': '2026-11-22T20:00:00+09:00', 'description': '네 방향 출력 확인',
                'evidence': 'evidence.txt'}
        variants = [[dict(good, observer='')], [dict(good, evidence='')],
                    [dict(good, observed_at='not-a-date')], [dict(good, id='A6-502')],
                    [good, good]]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'observations.json'
            (Path(tmp) / 'evidence.txt').write_text('실물 관찰 기록', encoding='utf-8')
            for checks in variants:
                with self.subTest(checks=checks):
                    path.write_text(json.dumps({'version': 1, 'observations': checks}, ensure_ascii=False), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        verify.load_manual_observations(path)

    def test_baseline_a4_requires_two_or_three_sentences_and_obstacle_result(self):
        valid = getattr(verify.baseline, 'a4_description_valid', None)
        self.assertTrue(callable(valid), 'A4 형식 검사 함수가 필요합니다')
        self.assertTrue(valid('복도에 사람이 있습니다. 의자가 있습니다. 장애물 있음.'))
        self.assertTrue(valid('차가 서 있습니다. 장애물 없음.'))
        for description in ('', '복도에 사람이 있습니다, 장애물 있음.',
                            '첫 문장입니다. 둘째 문장입니다.',
                            '하나. 둘. 셋. 넷. 장애물 있음.',
                            '사람이 있습니다. 장애물 있을 수도 있습니다.', None):
            with self.subTest(description=description):
                self.assertFalse(valid(description))

    def test_device_error_contracts_check_status_and_error_without_hardware_actions(self):
        self.assertTrue(hasattr(verify, 'run_device_error_contracts'))
        calls = []
        def fake_request(url, path, **kwargs):
            calls.append((url, path, kwargs))
            if path == '/llm-infer':
                error = 'invalid_json' if kwargs.get('body') else 'empty_user_content'
            else:
                error = 'invalid_request'
            return 400, {'error': error}, b'', ''
        rows = []
        with patch.object(verify, 'request', side_effect=fake_request):
            verify.run_device_error_contracts('172.30.1.98', rows)
        self.assertEqual({x['id'] for x in rows}, {'D2-invalid-pin', 'D3-empty-text', 'D5-invalid-json', 'D5-empty-content'})
        self.assertTrue(all(x['status'] == 'PASS' for x in rows))
        self.assertTrue(all(url == 'http://172.30.1.98:8080' for url, _, _ in calls))
        self.assertFalse(any(path in ('/gpio-blink?pin=17', '/gpio-blink?pin=27') or path.startswith('/oled-display?text=LEFT') for _, path, _ in calls))
        with patch.object(verify, 'request', return_value=(200, {'ok': True}, b'', '')):
            rows = []
            verify.run_device_error_contracts('172.30.1.98', rows)
            self.assertTrue(all(x['status'] == 'FAIL' for x in rows))

    def test_device_contracts_only_saves_incomplete_result_without_other_checks(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / 'result'
            def contracts(ip, rows):
                verify.add(rows, 'D2-invalid-pin', 'invalid pin', True)
            with (patch.object(verify, 'run_device_error_contracts', side_effect=contracts, create=True) as run,
                  patch.object(verify, 'run_baseline') as baseline,
                  patch.object(verify, 'run_error_contracts') as errors,
                  patch.object(verify, 'run_device') as device,
                  patch.object(verify, 'run_api_scenarios') as scenarios):
                try:
                    code = verify.main(['--device', '172.30.1.98', '--device-contracts-only', '--output', str(output)])
                except SystemExit as exc:
                    self.fail(f'device-contracts-only is unavailable: {exc}')
            result = json.loads((output / 'round3-results.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 0)
            self.assertEqual(result['scope'], 'device-contracts')
            self.assertFalse(result['all_requirements_verified'])
            self.assertTrue(any(row['status'] == 'SKIP' for row in result['results']))
            baseline.assert_not_called()
            errors.assert_not_called()
            device.assert_not_called()
            scenarios.assert_not_called()
            run.assert_called_once()

    def test_device_contracts_only_rejects_missing_device_and_other_modes(self):
        for args in (['--device-contracts-only'],
                     ['--device-contracts-only', '--device', '172.30.1.98', '--quick'],
                     ['--device-contracts-only', '--device', '172.30.1.98', '--scenarios-only']):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                verify.main(args)
            self.assertEqual(error.exception.code, 2)
    def test_device_api_scenarios_check_comparison_history_and_sequence(self):
        calls = []
        def fake_request(url, path, **kwargs):
            data = kwargs['payload']
            calls.append(data)
            if data['prompt'] == '오른쪽으로 2칸 가고 위로 1칸 가':
                obj = {'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
                       'then': [{'direction': 'up', 'steps': 1}], 'message': '오른쪽 → 위 순서로 이동합니다.', 'need_more_info': False}
            else:
                direction = {'오른쪽으로 2칸 가': 'right', '왼쪽': 'left', '응': 'up'}[data['prompt']]
                prior = json.loads(data['history'][-1]['content']) if data['history'] else {}
                steps = 1 if data['prompt'] == '왼쪽' and 'steps' not in prior.get('args', {}) else 2
                obj = {'tool': 'move', 'args': {'direction': direction, 'steps': steps},
                       'message': '이동합니다.', 'need_more_info': False}
            return 200, obj, b'', ''
        rows = []
        with patch.object(verify, 'request', side_effect=fake_request):
            verify.run_api_scenarios('http://pc', '172.30.1.98', rows)
        self.assertEqual({row['id'] for row in rows}, {'R9-source-comparison', 'R5-direction', 'R5-guess', 'R5-empty-args', 'R5-guess-correction', 'R8-then'})
        self.assertTrue(all(row['status'] == 'PASS' for row in rows), rows)
        self.assertEqual({call['source'] for call in calls if call['prompt'] == '오른쪽으로 2칸 가'}, {'device', 'voice'})
        self.assertTrue(any(call['history'] and call['prompt'] == '응' for call in calls))
        self.assertTrue(all(row['status'] == 'SKIP' for row in self._manual_rows()))

    def _manual_rows(self):
        rows = []
        verify.manual_checks(rows)
        return rows

    def test_device_api_scenarios_reject_incorrect_rules(self):
        def wrong(url, path, **kwargs):
            return 200, {'tool': 'move', 'args': {'direction': 'right', 'steps': 1},
                         'message': '오른쪽으로 1칸 이동합니다.', 'need_more_info': False}, b'', ''
        rows = []
        with patch.object(verify, 'request', side_effect=wrong):
            verify.run_api_scenarios('http://pc', '172.30.1.98', rows)
        self.assertTrue(all(row['status'] == 'FAIL' for row in rows), rows)
        self.assertTrue(all(row['detail'] for row in rows))

    def test_device_scenarios_reject_extra_moves_and_wrong_sequence_message(self):
        def wrong(url, path, **kwargs):
            prompt = kwargs['payload']['prompt']
            result = {'tool': 'move', 'args': {'direction': 'right', 'steps': 2},
                      'then': [{'direction': 'up', 'steps': 1}],
                      'message': '위 → 오른쪽 순서로 이동합니다.', 'need_more_info': False}
            if prompt in ('왼쪽', '응'):
                result['args']['direction'] = 'left' if prompt == '왼쪽' else 'up'
            return 200, result, b'', ''
        rows = []
        with patch.object(verify, 'request', side_effect=wrong):
            verify.run_api_scenarios('http://pc', '172.30.1.98', rows)
        self.assertTrue(all(row['status'] == 'FAIL' for row in rows), rows)

    def test_expected_ask_allows_only_a_valid_optional_guess(self):
        match = verify.baseline.expected_match
        self.assertTrue(match({'tool': 'ask', 'args': {'steps': 2}}, 'ask', {'steps': 2}))
        self.assertTrue(match({'tool': 'ask', 'args': {'steps': 2, 'guess': 'down'}}, 'ask', {'steps': 2}))
        self.assertFalse(match({'tool': 'ask', 'args': {'steps': 2, 'guess': 'bad'}}, 'ask', {'steps': 2}))
        self.assertFalse(match({'tool': 'ask', 'args': {'steps': 3, 'guess': 'down'}}, 'ask', {'steps': 2}))
        self.assertFalse(match({'tool': 'ask', 'args': {'steps': 2, 'guess': 'down', 'extra': 1}}, 'ask', {'steps': 2}))
        self.assertFalse(match({'tool': 'move', 'args': {'steps': 2, 'guess': 'down'}}, 'ask', {'steps': 2}))

    def test_baseline_accepts_valid_ask_guess_only_as_direction(self):
        args_valid = verify.baseline.args_valid
        for args in ({}, {'steps': 2}, {'guess': 'right'}, {'steps': 2, 'guess': 'left'}):
            with self.subTest(args=args):
                self.assertTrue(args_valid('ask', args))
        for args in ({'guess': 'diagonal'}, {'guess': 3}, {'guess': None},
                     {'steps': True, 'guess': 'up'}, {'guess': 'left', 'extra': 1}):
            with self.subTest(args=args):
                self.assertFalse(args_valid('ask', args))

    def test_quick_runs_error_contracts_and_no_device_actions(self):
        calls = []
        def fake_request(url, path, **kwargs):
            calls.append((url, path, kwargs))
            if '192.0.2.1' in path or (kwargs.get('payload') or {}).get('ip') == '192.0.2.1':
                error = ('camera_unreachable' if path.startswith('/api/camera-stream') else
                         'device_llm_unreachable' if path == '/api/llm-answer' else 'device_unreachable')
                return 502, {'error': error}, b'', ''
            return 400, {'error': 'invalid_request'}, b'', ''
        rows = []
        with patch.object(verify, 'request', side_effect=fake_request):
            verify.run_error_contracts('http://127.0.0.1:8034', rows)
        self.assertTrue(rows)
        self.assertTrue(all(row['status'] == 'PASS' for row in rows))
        self.assertTrue(any(row['id'].startswith('A9') for row in rows))
        self.assertTrue(all(url == 'http://127.0.0.1:8034' for url, _, _ in calls))
        self.assertFalse(any('/gpio-blink' in path or '/oled-display?' in path for _, path, _ in calls))

    def test_camera_or_gpio_success_does_not_claim_physical_observation(self):
        rows = []
        verify.manual_checks(rows)
        self.assertTrue(any(row['id'] == 'D2-physical' and row['status'] == 'SKIP' for row in rows))
        self.assertTrue(any(row['id'] == 'D3-physical' and row['status'] == 'SKIP' for row in rows))
        self.assertTrue(any(row['id'] == 'F302' and row['status'] == 'SKIP' for row in rows))
        self.assertFalse(verify.is_complete(rows))

    def test_result_status_and_exit_code_are_separate_from_completeness(self):
        rows = []
        verify.add(rows, 'A7-400', 'bad request', True, 'HTTP 400')
        verify.add(rows, 'D2-physical', 'physical', None, 'manual')
        self.assertEqual(verify.exit_code(rows), 0)
        self.assertFalse(verify.is_complete(rows))
        verify.add(rows, 'A8-400', 'bad request', False, 'HTTP 200')
        self.assertEqual(verify.exit_code(rows), 1)

    def test_device_voice_response_requires_expected_types(self):
        self.assertTrue(verify.voice_valid({'seq': 0, 'text': ''}))
        for obj in ({'seq': True, 'text': ''}, {'seq': -1, 'text': ''}, {'seq': 0, 'text': 0}, []):
            self.assertFalse(verify.voice_valid(obj))

    def test_host_input_is_ipv4_only(self):
        self.assertEqual(verify.device_url('172.30.1.98'), 'http://172.30.1.98:8080')
        for ip in ('http://example.com', 'localhost:8080', '256.1.1.1'):
            with self.assertRaises(ValueError):
                verify.device_url(ip)

    def test_quick_main_saves_incomplete_evidence_without_device_requests(self):
        def errors(url, rows):
            verify.add(rows, 'A7-400', 'bad request', True)
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / 'result'
            with (patch.object(verify, 'run_baseline', return_value=True),
                  patch.object(verify, 'run_error_contracts', side_effect=errors),
                  patch.object(verify, 'run_device') as device):
                code = verify.main(['--quick', '--output', str(output)])
            result = json.loads((output / 'round3-results.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 0)
            self.assertFalse(result['all_requirements_verified'])
            self.assertTrue(any(row['status'] == 'SKIP' for row in result['results']))
            device.assert_not_called()

    def test_scenarios_only_runs_no_baseline_or_physical_actions(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / 'result'
            def scenarios(url, ip, rows):
                verify.add(rows, 'R5-direction', '합성 이력', True)
            with (patch.object(verify, 'run_baseline') as baseline,
                  patch.object(verify, 'run_error_contracts') as errors,
                  patch.object(verify, 'run_device') as device,
                  patch.object(verify, 'run_api_scenarios', side_effect=scenarios) as run):
                code = verify.main(['--device', '172.30.1.98', '--scenarios-only', '--output', str(output)])
            result = json.loads((output / 'round3-results.json').read_text(encoding='utf-8'))
            self.assertEqual(code, 0)
            self.assertEqual(result['scope'], 'device-scenarios')
            self.assertFalse(result['all_requirements_verified'])
            self.assertTrue(any(row['id'] == 'F301' and row['status'] == 'SKIP' for row in result['results']))
            baseline.assert_not_called()
            errors.assert_not_called()
            device.assert_not_called()
            run.assert_called_once()

    def test_scenarios_only_requires_device_and_rejects_quick(self):
        with self.assertRaises(SystemExit) as missing:
            verify.main(['--scenarios-only'])
        self.assertEqual(missing.exception.code, 2)
        with self.assertRaises(SystemExit) as conflict:
            verify.main(['--scenarios-only', '--device', '172.30.1.98', '--quick'])
        self.assertEqual(conflict.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
