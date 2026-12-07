import importlib
import math
import unittest
from types import SimpleNamespace


def hand():
    points = [SimpleNamespace(x=.5, y=.75) for _ in range(21)]
    for tip, pip, x in [(8, 6, .45), (12, 10, .55)]:
        points[tip] = SimpleNamespace(x=x, y=.15)
        points[pip] = SimpleNamespace(x=x, y=.45)
    for tip, pip in [(16, 14), (20, 18)]:
        points[tip] = SimpleNamespace(x=.5, y=.7)
        points[pip] = SimpleNamespace(x=.5, y=.5)
    points[17] = SimpleNamespace(x=.7, y=.65)
    points[3] = SimpleNamespace(x=.3, y=.65)
    points[4] = SimpleNamespace(x=.5, y=.65)
    return points


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('core_pjt.gesture')

    def test_direction_uses_pixel_aspect_and_mirrors_horizontal_only(self):
        points = hand()
        points[0] = SimpleNamespace(x=.2, y=.5)
        points[8] = SimpleNamespace(x=.5, y=.1)
        self.assertEqual(self.m.classify_direction(points, 1000, 200), 'right')
        self.assertEqual(self.m.classify_direction(points, 1000, 200, True), 'left')
        self.assertEqual(self.m.classify_direction(points, 200, 1000, True), 'up')

    def test_short_vector_and_missing_or_nonfinite_landmarks_are_unknown(self):
        points = hand()
        points[8] = points[0]
        for value in [points, [], [SimpleNamespace(x=math.nan, y=0)] * 21]:
            self.assertEqual(self.m.classify_direction(value, 640, 480), 'unknown')
        self.assertEqual(self.m.gesture_text(None, 'unknown'), '손 없음')

    def test_finger_count_survives_rotation_with_different_image_aspect(self):
        original = hand()
        self.assertEqual(self.m.count_fingers(original, 800, 400), 2)
        for angle in [90, 180, 270]:
            rad = math.radians(angle)
            width, height = (400, 800) if angle in [90, 270] else (800, 400)
            rotated = []
            for p in original:
                x, y = (p.x - .5) * 800, (p.y - .5) * 400
                rotated.append(SimpleNamespace(x=(x*math.cos(rad)-y*math.sin(rad))/width+.5,
                                               y=(x*math.sin(rad)+y*math.cos(rad))/height+.5))
            self.assertEqual(self.m.count_fingers(rotated, width, height), 2)
        self.assertEqual(self.m.gesture_text('Victory', 'up', 2),
                         'Victory, 가리키는 방향: 위, 손가락 2개')


if __name__ == '__main__':
    unittest.main()
