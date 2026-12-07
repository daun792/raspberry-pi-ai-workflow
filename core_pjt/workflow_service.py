"""3회차: 공통 인식 서비스 위에 대화 이력을 받는 도구 선택 LLM을 더한다."""
from .dashboard import ContextInputError, DashboardService
from .workflow import SYSTEM_PROMPT


class WorkflowService(DashboardService):
    def answer_tool(self, user_content, history):
        messages = [{'role': 'system', 'content': SYSTEM_PROMPT}, *history,
                    {'role': 'user', 'content': user_content + ' /no_think'}]

        def predict(model):
            # 각 turn의 역할/채팅 템플릿 여유와 출력 토큰을 포함한다.
            estimated = sum(len(model.tokenize(m['content'].encode('utf-8'))) + 16 for m in messages)
            if estimated + 512 > 4096:
                raise ContextInputError('input_too_long')
            result = model.create_chat_completion(messages=messages, max_tokens=384,
                                                  temperature=0.0, seed=42)
            return result['choices'][0]['message']['content'] or ''

        return self.llm.run(predict)
