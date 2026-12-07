import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import round3_api_verify as verify


class EvidenceCoverageTests(unittest.TestCase):
    def test_unchecked_server_error_contracts_cannot_pass(self):
        expected = {'A3': 'A3-500-manual', 'A4': 'A4-500-manual',
                    'A5': 'A5-500-manual', 'A9': 'A9-invalid-manual'}
        for number, missing in expected.items():
            with self.subTest(number=number):
                self.assertIn(missing, verify.NUMBER_REQUIREMENTS[number])
                self.assertIn(missing, verify.MANUAL_ITEMS)
                rows = [{'id': item, 'status': 'PASS'} for item in verify.NUMBER_REQUIREMENTS[number] if item != missing]
                self.assertEqual(verify.numbered_coverage(rows)[number]['status'], 'SKIP')

    def test_manual_evidence_is_copied_into_result_with_hash_and_original_reference(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            original = directory / 'physical result.txt'
            original.write_bytes('OLED RIGHT 확인'.encode('utf-8'))
            source_hash = hashlib.sha256(original.read_bytes()).hexdigest()
            manual = directory / 'manual.json'
            manual.write_text(json.dumps({'version': 1, 'observations': [{
                'id': 'D3-physical', 'status': 'PASS', 'observer': '다은',
                'observed_at': '2026-11-22T20:00:00+09:00',
                'description': 'OLED 방향 표시를 직접 확인함', 'evidence': original.name}]}, ensure_ascii=False), encoding='utf-8')
            output = directory / 'result'
            with (patch.object(verify, 'run_baseline', return_value=True),
                  patch.object(verify, 'run_error_contracts')):
                code = verify.main(['--quick', '--manual-evidence', str(manual), '--output', str(output)])
            result = json.loads((output / 'round3-results.json').read_text(encoding='utf-8'))
            row = next(item for item in result['results'] if item['id'] == 'D3-physical')
            self.assertEqual(code, 0)
            self.assertEqual(row['source'], 'manual')
            self.assertEqual(row['evidence']['path'], original.name)
            self.assertEqual(row['evidence']['sha256'], source_hash)
            relative = Path(row['evidence']['copy'])
            self.assertFalse(relative.is_absolute())
            self.assertTrue((output / relative).resolve().is_relative_to(output.resolve()))
            self.assertEqual(hashlib.sha256((output / relative).read_bytes()).hexdigest(), source_hash)
            self.assertEqual(original.read_bytes(), (output / relative).read_bytes())

    def test_changed_evidence_cannot_be_silently_copied(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            evidence = directory / 'observation.txt'
            evidence.write_text('원본', encoding='utf-8')
            manual = directory / 'manual.json'
            manual.write_text(json.dumps({'version': 1, 'observations': [{
                'id': 'D3-physical', 'status': 'PASS', 'observer': '확인자',
                'observed_at': '2026-11-22T20:00:00+09:00',
                'description': 'OLED 확인', 'evidence': evidence.name}]}, ensure_ascii=False), encoding='utf-8')
            observations = verify.load_manual_observations(manual)
            rows = []
            verify.manual_checks(rows, observations)
            evidence.write_text('변경됨', encoding='utf-8')
            output = directory / 'result'
            output.mkdir()
            copier = getattr(verify, 'archive_manual_evidence', None)
            self.assertTrue(callable(copier), '수동 근거 복사 기능이 필요합니다')
            with self.assertRaises(ValueError):
                copier(rows, manual, output)
            self.assertEqual(evidence.read_text(encoding='utf-8'), '변경됨')

    def test_existing_conflicting_copy_is_never_overwritten(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = directory / 'source.txt'
            source.write_text('원본 근거', encoding='utf-8')
            manual = directory / 'manual.json'
            manual.write_text(json.dumps({'version': 1, 'observations': [{
                'id': 'D3-physical', 'status': 'PASS', 'observer': '확인자',
                'observed_at': '2026-11-22T20:00:00+09:00',
                'description': 'OLED 확인', 'evidence': source.name}]}, ensure_ascii=False), encoding='utf-8')
            rows = []
            verify.manual_checks(rows, verify.load_manual_observations(manual))
            output = directory / 'result'
            output.mkdir()
            copies = output / 'manual_evidence'
            copies.mkdir()
            name = hashlib.sha256(source.read_bytes()).hexdigest() + '.bin'
            conflicting = copies / name
            conflicting.write_bytes(b'do-not-overwrite')
            with self.assertRaises(ValueError):
                verify.archive_manual_evidence(rows, manual, output)
            self.assertEqual(conflicting.read_bytes(), b'do-not-overwrite')


if __name__ == '__main__':
    unittest.main()
