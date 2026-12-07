"""초기화와 추론에 각각 락을 적용한 공통 모델 서비스."""
import threading
import time
from collections import Counter

from .config import Settings, confidence, resolve_device
from .imaging import resize_image, to_data_url

DEFAULT_PROMPT = '이 이미지에 무엇이 보이는지 한국어로 간결하게 설명해줘.'


class LazyModel:
    def __init__(self, factory):
        self.factory = factory
        self._model = None
        self._init_lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self.load_ms = 0.0

    @property
    def loaded(self):
        return self._model is not None

    def get(self):
        if self._model is None:
            with self._init_lock:
                if self._model is None:
                    start = time.perf_counter()
                    model = self.factory()
                    self.load_ms = (time.perf_counter() - start) * 1000
                    self._model = model
        return self._model

    def run(self, operation, *args, **kwargs):
        with self._inference_lock:
            return operation(self.get(), *args, **kwargs)

    def close(self):
        with self._inference_lock, self._init_lock:
            if self._model is not None:
                close = getattr(self._model, 'close', None)
                if callable(close):
                    close()
                self._model = None


def summarize(detections: list[dict]) -> str:
    counts = Counter(item['label'] for item in detections)
    return ', '.join(f'{label} {count}개' for label, count in counts.most_common()) or '인식된 객체 없음'


class ModelService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._device = settings.device
        self.yolo = LazyModel(self._load_yolo)
        self.vlm = LazyModel(self._load_vlm)

    def _load_yolo(self):
        if not self.settings.yolo_path.is_file():
            raise FileNotFoundError(f'YOLO 가중치가 없습니다: {self.settings.yolo_path}')
        self.settings.prepare_runtime()
        import torch
        from ultralytics import YOLO
        torch.set_num_threads(self.settings.threads)
        self._device = resolve_device(self.settings.device)
        model = YOLO(str(self.settings.yolo_path))
        model.to('cuda:0' if self._device == '0' else 'cpu')
        return model

    def _load_vlm(self):
        for path in [self.settings.vlm_path, self.settings.mmproj_path]:
            if not path.is_file():
                raise FileNotFoundError(f'VLM 가중치가 없습니다: {path}')
        from llama_cpp import Llama
        from llama_cpp.llama_chat_format import Qwen25VLChatHandler
        handler = Qwen25VLChatHandler(clip_model_path=str(self.settings.mmproj_path), verbose=False)
        return Llama(model_path=str(self.settings.vlm_path), chat_handler=handler,
                     n_ctx=self.settings.vlm_context, n_threads=self.settings.threads,
                     n_gpu_layers=0, seed=42, verbose=False)

    def detect(self, image, conf: float | None = None) -> list[dict]:
        threshold = confidence(self.settings.yolo_conf if conf is None else conf)

        def predict(model):
            result = model.predict(image, conf=threshold, imgsz=self.settings.yolo_imgsz,
                                   device=self._device, verbose=False)[0]
            return [{'class_id': int(box.cls.item()), 'label': model.names[int(box.cls.item())],
                     'confidence': float(box.conf.item()),
                     'box': [float(v) for v in box.xyxy[0].tolist()]} for box in result.boxes]
        return self.yolo.run(predict)

    def describe(self, image, prompt: str = DEFAULT_PROMPT, max_tokens: int | None = None) -> str:
        tokens = self.settings.vlm_max_tokens if max_tokens is None else max_tokens
        if tokens <= 0 or not prompt.strip():
            raise ValueError('프롬프트와 양수 max_tokens가 필요합니다.')
        data_url = to_data_url(resize_image(image, self.settings.vlm_max_side))

        def predict(model):
            result = model.create_chat_completion(messages=[{'role': 'user', 'content': [
                {'type': 'image_url', 'image_url': {'url': data_url}},
                {'type': 'text', 'text': prompt},
            ]}], max_tokens=tokens, temperature=0.0, seed=42)
            return (result['choices'][0]['message']['content'] or '').strip()
        return self.vlm.run(predict)

    def status(self):
        return {'status': 'ok', 'device': self._device,
                'yolo_loaded': self.yolo.loaded, 'vlm_loaded': self.vlm.loaded}

    def close(self):
        self.yolo.close()
        self.vlm.close()
