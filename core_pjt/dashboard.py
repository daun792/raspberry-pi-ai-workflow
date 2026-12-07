"""2회차 모델 서비스. 1회차 기본 설정/서버를 바꾸지 않고 확장한다."""
from dataclasses import replace

from .gesture import GestureService
from .integration import SYSTEM_PROMPT
from .models import LazyModel, ModelService
from .perception import SPEC_PROMPT


class ContextInputError(ValueError):
    pass


class DashboardService(ModelService):
    def __init__(self, settings):
        super().__init__(replace(settings, vlm_max_side=448, vlm_max_tokens=150))
        self.llm = LazyModel(self._load_llm)
        self.gesture = GestureService(settings.gesture_path)

    def _load_llm(self):
        if not self.settings.llm_path.is_file():
            raise FileNotFoundError('Qwen3-4B 가중치가 없습니다.')
        from llama_cpp import Llama
        return Llama(model_path=str(self.settings.llm_path), n_ctx=4096,
                     n_threads=self.settings.threads, n_gpu_layers=0, seed=42, verbose=False)

    def describe(self, image):
        return super().describe(image, SPEC_PROMPT, self.settings.vlm_max_tokens)

    def recognize_gesture(self, image, mirror=False):
        return self.gesture.recognize(image, mirror)

    def answer(self, user_content):
        def predict(model):
            # 채팅 템플릿/응답에 여유를 두어 context 초과를 추론 전에 거부한다.
            if len(model.tokenize((SYSTEM_PROMPT + user_content).encode('utf-8'))) + 600 > 4096:
                raise ContextInputError('input_too_long')
            result = model.create_chat_completion(messages=[
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': user_content + ' /no_think'},
            ], max_tokens=384, temperature=0.0, seed=42)
            return result['choices'][0]['message']['content'] or ''
        return self.llm.run(predict)

    def status(self):
        return {**super().status(), 'llm_loaded': self.llm.loaded,
                'gesture_loaded': self.gesture.model.loaded, 'vlm_max_side': 448,
                'vlm_max_tokens': self.settings.vlm_max_tokens}

    def close(self):
        super().close()
        self.llm.close()
        self.gesture.close()
