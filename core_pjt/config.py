"""프로젝트 위치와 모델 설정. 기본 경로는 현재 터미널 위치와 무관하다."""
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def confidence(value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('conf는 0~1 사이의 유한한 수여야 합니다.')
    return value


@dataclass(frozen=True)
class Settings:
    root: Path = PROJECT_ROOT
    yolo_model: str = 'yolo11n.pt'
    device: str = 'cpu'
    yolo_conf: float = 0.25
    yolo_imgsz: int = 640
    vlm_max_tokens: int = 80
    vlm_max_side: int = 0
    threads: int = min(8, os.cpu_count() or 1)
    vlm_context: int = 4096
    max_image_bytes: int = 10 * 1024 * 1024
    max_image_pixels: int = 16_000_000

    def __post_init__(self):
        object.__setattr__(self, 'root', Path(self.root).resolve())
        confidence(self.yolo_conf)
        for name in ['yolo_imgsz', 'vlm_max_tokens', 'threads', 'vlm_context',
                     'max_image_bytes', 'max_image_pixels']:
            if getattr(self, name) <= 0:
                raise ValueError(f'{name}은 양수여야 합니다.')
        if self.vlm_max_side < 0:
            raise ValueError('vlm_max_side는 0(원본) 또는 양수여야 합니다.')
        if self.device not in {'cpu', 'auto', 'cuda', '0'}:
            raise ValueError('device는 cpu / auto / cuda / 0 중 하나여야 합니다.')

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None):
        env = os.environ if env is None else env
        args = {}
        fields = {
            'CORE_PROJECT_ROOT': ('root', Path),
            'CORE_YOLO_MODEL': ('yolo_model', str),
            'CORE_DEVICE': ('device', str),
            'CORE_YOLO_CONF': ('yolo_conf', float),
            'CORE_YOLO_IMGSZ': ('yolo_imgsz', int),
            'CORE_VLM_MAX_TOKENS': ('vlm_max_tokens', int),
            'CORE_VLM_MAX_SIDE': ('vlm_max_side', int),
            'CORE_THREADS': ('threads', int),
        }
        for key, (field, convert) in fields.items():
            if key in env:
                args[field] = convert(env[key])
        return cls(**args)

    @property
    def yolo_path(self):
        return (self.root / self.yolo_model).resolve()

    @property
    def vlm_path(self):
        return self.root / 'models' / 'Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf'

    @property
    def mmproj_path(self):
        return self.root / 'models' / 'mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf'

    @property
    def llm_path(self):
        return self.root / 'models' / 'Qwen3-4B-Q4_K_M.gguf'

    @property
    def gesture_path(self):
        return self.root / 'models' / 'gesture_recognizer.task'

    @property
    def web_assets_path(self):
        return self.root / 'source' / '2회차_web' / 'mediapipe'

    @property
    def sample_path(self):
        return self.root / 'source' / '2회차_day1' / 'samples' / 'sample.jpg'

    @property
    def output_root(self):
        return self.root / 'artifacts' / 'session01'

    @property
    def dataset_path(self):
        return self.root / 'data' / 'session01-demo' / 'data.yaml'

    def prepare_runtime(self):
        target = self.root / '.runtime' / 'ultralytics'
        target.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault('YOLO_CONFIG_DIR', str(target))


def resolve_device(device: str) -> str:
    import torch
    if device == 'auto':
        return '0' if torch.cuda.is_available() else 'cpu'
    if device in {'cuda', '0'}:
        if not torch.cuda.is_available():
            raise ValueError('CUDA를 사용할 수 없습니다. --device cpu로 실행하세요.')
        return '0'
    return 'cpu'
