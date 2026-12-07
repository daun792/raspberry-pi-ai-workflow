import unittest

from core_pjt.perception import check_vlm, normalize_vlm, vlm_format_ok
from scripts.session03_api_verify import a4_description_valid


class A4VerifierAlignmentTests(unittest.TestCase):
    def test_english_or_line_breaks_cannot_create_false_success(self):
        for text in (
            'A blue bus is here. A man is standing. 장애물 없음.',
            '복도에 사람이\n서 있다, 장애물 없음.',
            'バスがある. 사람이 있다, 장애물 없음.',
        ):
            with self.subTest(text=text):
                self.assertFalse(a4_description_valid(text))

    def test_valid_korean_descriptions_and_app_rules_agree(self):
        texts = (
            '파란 버스가 오른쪽에 있다. 사람이 가운데에 서 있다, 장애물 없음.',
            '화면 오른쪽에 버스가 있다. 가운데에 사람이 있다. 장애물 있음.',
            '버스가 있다. 사람이 있다, 장애물없음!',
            '버스가 서 있다, 장애물 없음.',
            'A blue bus is here. A man is standing. 장애물 없음.',
            '복도에 사람이\n서 있다, 장애물 없음.',
            '버스가 있다. 사람이 있다.',
        )
        for text in texts:
            with self.subTest(text=text):
                expected = vlm_format_ok(check_vlm(normalize_vlm(text)))
                self.assertEqual(a4_description_valid(text), expected)

    def test_non_string_is_invalid(self):
        for value in (None, {}, [], 5):
            with self.subTest(value=value):
                self.assertFalse(a4_description_valid(value))


if __name__ == '__main__':
    unittest.main()
