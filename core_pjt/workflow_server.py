"""F301~F304/F306: stateless 도구 호출 API. 1~2회차 실행 경로는 유지한다."""
import json
import logging
import time

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .config import Settings
from . import device_client
from .dashboard import ContextInputError
from .dashboard_server import create_app as create_dashboard_app
from .integration import build_user_content, compare_sources
from .workflow import apply_rules, parse_tool_call
from .workflow_service import WorkflowService

logger = logging.getLogger(__name__)
LIMITS = {'prompt': 1000, 'yolo_summary': 1000, 'vlm_description': 1000,
          'gesture_direction': 20, 'gesture_text': 300}


def device_message(call):
    """기기 출력에는 칸 수나 시뮬레이터 표현을 넣지 않는다."""
    direction_names = {'up': '위', 'down': '아래', 'left': '왼쪽', 'right': '오른쪽'}
    if call['tool'] == 'move':
        directions = [call['args']['direction']] + [part['direction'] for part in call.get('then', [])]
        if len(directions) > 1:
            return ' → '.join(direction_names[d] for d in directions) + ' 순서로 이동합니다.'
        direction = directions[0]
        suffix = '로' if direction in ('up', 'down') else '으로'
        return f'{direction_names[direction]}{suffix} 이동합니다.'
    if call['tool'] == 'ask':
        guess = call['args'].get('guess')
        if guess in direction_names:
            suffix = '로' if guess in ('up', 'down') else '으로'
            return f'{direction_names[guess]}{suffix} 갈까요?'
        return '어느 쪽으로 갈까요?'
    return call['message']


async def read_payload(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32768:
            raise ValueError('input_too_long')
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError('invalid_json') from None
    if not isinstance(data, dict) or any(not isinstance(data.get(k, ''), str) for k in LIMITS):
        raise ValueError('invalid_json')
    if any(len(data.get(k, '')) > limit for k, limit in LIMITS.items()):
        raise ValueError('input_too_long')
    history = data.get('history', [])
    if not isinstance(history, list):
        raise ValueError('invalid_json')
    if len(history) > 24:
        raise ValueError('input_too_long')
    for turn in history:
        if (not isinstance(turn, dict) or turn.get('role') not in ('user', 'assistant')
                or not isinstance(turn.get('content'), str)):
            raise ValueError('invalid_json')
        if len(turn['content']) > 6000:
            raise ValueError('input_too_long')
    if sum(len(t['content']) for t in history) > 16000:
        raise ValueError('input_too_long')
    data['history'] = [{'role': t['role'], 'content': t['content']} for t in history]
    source = data.get('source', 'text')
    ip = data.get('ip', '')
    if not isinstance(source, str) or not isinstance(ip, str) or source not in ('', 'text', 'device', 'voice'):
        raise ValueError('invalid_request')
    if ip:
        device_client.validate_host(ip)
    elif source in ('device', 'voice'):
        raise ValueError('invalid_request')
    data['prompt'] = data.get('prompt', '').strip()
    if not data['prompt']:
        raise ValueError('empty_prompt')
    return data


def create_app(settings=None, service=None):
    settings = settings or Settings.from_env()
    backend = service if service is not None else WorkflowService(settings)

    async def llm(request: Request):
        try:
            data = await read_payload(request)
        except ValueError as exc:
            return JSONResponse({'error': str(exc)}, status_code=400)
        prompt, history = data['prompt'], data['history']
        gesture = data.get('gesture_direction', 'unknown')
        yolo, vlm = data.get('yolo_summary', ''), data.get('vlm_description', '')
        user_content = build_user_content(prompt, yolo, vlm, gesture, data.get('gesture_text', ''))
        start = time.perf_counter()
        source = data.get('source', 'text')
        ip = data.get('ip', '')
        try:
            if source in ('device', 'voice'):
                raw = await run_in_threadpool(device_client.llm_infer, ip, user_content, history)
            else:
                raw = await run_in_threadpool(backend.answer_tool, user_content, history)
        except ContextInputError:
            return JSONResponse({'error': 'input_too_long'}, status_code=400)
        except device_client.DeviceError:
            return JSONResponse({'error': 'device_llm_unreachable', 'ip': ip}, status_code=502)
        except Exception:
            logger.exception('tool inference failed')
            return JSONResponse({'error': 'llm_failed'}, status_code=500)
        parsed = parse_tool_call(raw)
        call = apply_rules(parsed, prompt, history, gesture,
                           vlm_description=vlm, yolo_summary=yolo)
        if ip:
            call['message'] = device_message(call)
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        logger.info('[tool] %.2f ms prompt=%r parsed=%s final=%s %s', elapsed, prompt,
                    parsed['tool'], call['tool'], call['args'])
        return {**call, 'need_more_info': call['tool'] == 'ask', 'user_content': user_content,
                'parsed': parsed, 'raw_output': raw, 'source_comparison': compare_sources(yolo, vlm),
                'elapsed_ms': elapsed}

    app = create_dashboard_app(settings, backend, index_name='workflow.html', llm_handler=llm)
    app.title = 'AI 코어 프로젝트 3회차 - AI Workflow'
    app.version = '0.3.0'
    return app


app = create_app()
