import unittest
from core_pjt.workflow import apply_rules

class MotionSafetyTests(unittest.TestCase):
    def test_negated_motion_is_not_executed(self):
        for prompt in ('오른쪽으로 가지 않도록 해', '오른쪽으로 가지 않게 해줘', '오른쪽으로 가지 말아줘'):
            with self.subTest(prompt=prompt):
                result = apply_rules({'tool':'move','args':{'direction':'right','steps':2}}, prompt, [], 'unknown')
                self.assertNotEqual(result['tool'], 'move')

    def test_cancelled_prior_direction_is_not_reused(self):
        history = [{'role':'user','content':'왼쪽으로 가지 마'}, {'role':'assistant','content':'{"tool":"describe","args":{},"message":"취소"}'}]
        result = apply_rules({'tool':'ask','args':{}}, '저쪽으로 2칸 가', history, 'unknown')
        self.assertEqual(result['tool'], 'ask')

if __name__ == '__main__':
    unittest.main()
