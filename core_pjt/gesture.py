"""F202/F205: 이미지 제스처와 픽셀 거리 기반 방향/손가락 개수."""
import math

from .integration import DIRECTION_KO
from .models import LazyModel


def _valid(points):
    return len(points) == 21 and all(math.isfinite(p.x) and math.isfinite(p.y) for p in points)


def classify_direction(landmarks, width, height, mirror=False):
    if not _valid(landmarks) or width <= 0 or height <= 0:
        return 'unknown'
    dx = (landmarks[8].x - landmarks[0].x) * width
    dy = (landmarks[8].y - landmarks[0].y) * height
    if math.hypot(dx, dy) < min(width, height) * .08:
        return 'unknown'
    if abs(dx) > abs(dy):
        return 'right' if (dx > 0) != bool(mirror) else 'left'
    return 'down' if dy > 0 else 'up'


def count_fingers(landmarks, width=1, height=1):
    if not _valid(landmarks) or width <= 0 or height <= 0:
        raise ValueError('유한한 랜드마크 21점과 양수 이미지 크기가 필요합니다.')

    def distance(a, b):
        return math.hypot((landmarks[a].x-landmarks[b].x)*width,
                          (landmarks[a].y-landmarks[b].y)*height)
    return sum(distance(tip, 0) > distance(pip, 0) for tip, pip in [(8, 6), (12, 10), (16, 14), (20, 18)]) + int(
        distance(4, 17) > distance(3, 17))


def gesture_text(category, direction, fingers=None):
    if category is None:
        return '손 없음'
    text = f'{category}, 가리키는 방향: {DIRECTION_KO.get(direction, "인식 불가")}'
    return text + (f', 손가락 {fingers}개' if fingers is not None else '')


class GestureService:
    def __init__(self, model_path):
        self.model_path = model_path
        self.model = LazyModel(self._load)

    def _load(self):
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision
        return vision.GestureRecognizer.create_from_options(vision.GestureRecognizerOptions(
            base_options=python.BaseOptions(model_asset_buffer=self.model_path.read_bytes()),
            running_mode=vision.RunningMode.IMAGE, num_hands=1))

    def recognize(self, image, mirror=False):
        import mediapipe as mp
        import numpy as np
        result = self.model.run(lambda model: model.recognize(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image.convert('RGB')))))
        hands = []
        for index, points in enumerate(result.hand_landmarks):
            category = result.gestures[index][0] if result.gestures[index] else None
            handedness = result.handedness[index][0] if result.handedness[index] else None
            direction = classify_direction(points, image.width, image.height, mirror)
            fingers = count_fingers(points, image.width, image.height)
            name = category.category_name if category else 'None'
            hands.append({'category': name, 'score': category.score if category else 0.0,
                          'handedness': handedness.category_name if handedness else 'unknown',
                          'landmarks': [{'x': p.x, 'y': p.y, 'z': p.z} for p in points],
                          'direction': direction, 'finger_count': fingers,
                          'text': gesture_text(name, direction, fingers)})
        return {'hands': hands, 'text': hands[0]['text'] if hands else '손 없음',
                'direction': hands[0]['direction'] if hands else 'unknown', 'mirror': mirror}

    def close(self):
        self.model.close()
