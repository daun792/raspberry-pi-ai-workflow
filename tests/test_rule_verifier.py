import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core_pjt.workflow import parse_tool_call
from scripts import round3_api_verify as verify


class RuleVerifierTests(unittest.TestCase):
    def test_real_local_parser_passes_boundary_cases(self):
        runner = getattr(verify, 'run_local_rule_contracts', None)
        self.assertTrue(callable(runner), 'R1/R2 경계 조건 검증기가 필요합니다')
        rows = []
        runner(rows, parser=parse_tool_call)
        self.assertEqual({row['id'] for row in rows}, {
            'R1-malformed-json-local', 'R1-unknown-tool-local',
            'R2-invalid-direction-local', 'R2-step-bounds-local'})
        self.assertTrue(all(row['status'] == 'PASS' for row in rows), rows)
        self.assertTrue(all('로컬' in row['detail'] for row in rows), rows)

    def test_broken_parser_cannot_pass_boundary_cases(self):
        runner = getattr(verify, 'run_local_rule_contracts', None)
        self.assertTrue(callable(runner), 'R1/R2 경계 조건 검증기가 필요합니다')
        rows = []
        runner(rows, parser=lambda raw: {'tool': 'move', 'args': {'direction': 'sideways', 'steps': 999}})
        self.assertTrue(all(row['status'] == 'FAIL' for row in rows), rows)

    def test_boolean_step_cannot_be_mistaken_for_integer_one(self):
        def broken(raw):
            result = parse_tool_call(raw)
            if 'true' in raw:
                result['args']['steps'] = True
            return result
        rows = []
        verify.run_local_rule_contracts(rows, parser=broken)
        self.assertEqual(next(row for row in rows if row['id'] == 'R2-step-bounds-local')['status'], 'FAIL')

    def test_official_rule_coverage_requires_boundary_checks(self):
        rows = [{'id': 'baseline:R1', 'status': 'PASS'}, {'id': 'baseline:R2', 'status': 'PASS'}]
        coverage = verify.numbered_coverage(rows)
        self.assertEqual(coverage['R1']['status'], 'SKIP')
        self.assertEqual(coverage['R2']['status'], 'SKIP')
        verify.run_local_rule_contracts(rows, parser=parse_tool_call)
        coverage = verify.numbered_coverage(rows)
        # Local parser checks cannot establish which version the live server loaded.
        self.assertEqual(coverage['R1']['status'], 'SKIP')
        self.assertEqual(coverage['R2']['status'], 'SKIP')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'server-restart.txt').write_text('검사한 소스로 PC 서버를 재시작함', encoding='utf-8')
            manual = root / 'manual.json'
            manual.write_text(json.dumps({'version': 1, 'observations': [{
                'id': 'R1-R2-server-version-manual', 'status': 'PASS', 'observer': '확인자',
                'observed_at': '2026-11-22T20:00:00+09:00',
                'description': '검사 대상 PC 서버가 동일 소스로 재시작됨을 확인',
                'evidence': 'server-restart.txt'}]}, ensure_ascii=False), encoding='utf-8')
            output = root / 'output'
            output.mkdir()
            verify.manual_checks(rows, verify.load_manual_observations(manual))
            verify.archive_manual_evidence(rows, manual, output)
            coverage = verify.numbered_coverage(rows)
            self.assertEqual(coverage['R1']['status'], 'PASS')
            self.assertEqual(coverage['R2']['status'], 'PASS')

    def test_full_mode_runs_local_rules_while_quick_mode_skips_them(self):
        with TemporaryDirectory() as tmp:
            with (patch.object(verify, 'run_baseline', return_value=True),
                  patch.object(verify, 'run_error_contracts'),
                  patch.object(verify, 'run_device'),
                  patch.object(verify, 'run_local_rule_contracts') as rules):
                code = verify.main(['--device', '172.30.1.98', '--output', str(Path(tmp) / 'full')])
                self.assertEqual(code, 0)
                rules.assert_called_once()
                rules.reset_mock()
                code = verify.main(['--quick', '--output', str(Path(tmp) / 'quick')])
                self.assertEqual(code, 0)
                rules.assert_not_called()


if __name__ == '__main__':
    unittest.main()
