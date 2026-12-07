"""3회차 부분 통합 검증. --quick은 PC 오류 계약, --device는 실기기 요청을 추가한다.

실행 예: python scripts/round3_api_verify.py --url http://127.0.0.1:8034 --quick
         python scripts/round3_api_verify.py --url http://127.0.0.1:8034 --device 172.30.1.98
         python scripts/round3_api_verify.py --url http://127.0.0.1:8034 --device 172.30.1.98 --scenarios-only
         python scripts/round3_api_verify.py --device 172.30.1.98 --device-contracts-only
         python scripts/round3_api_verify.py --write-manual-template manual-observations.json

--device 실행 시 LED가 여러 차례 점멸하고 OLED가 변경된다. 음성·화면·LED 실물 확인은
자동 PASS 처리하지 않는다. --quick은 전체 검증이 아니다. 근거 JSON을 새 폴더에 저장한다.
R1/R2의 로컬 파서 검사는 실행 중 서버의 코드 버전 일치를 보장하지 않으므로,
해당 서버가 검사한 소스로 재시작됐다는 별도 수동 확인 근거가 있어야 번호 PASS가 된다.
종료 코드 0은 실행한 검사에 FAIL이 없다는 뜻이며 SKIP이 있어도 0이다. 전체 충족이 아니다.
코드 1은 실행한 검사 FAIL, 코드 2는 검증 중단을 뜻한다.
"""
import argparse
import hashlib
import importlib.util
import ipaddress
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

if __package__:
    from . import session03_api_verify as baseline
else:
    import session03_api_verify as baseline

UNREACHABLE = '192.0.2.1'  # 문서 예시 주소: 일반적인 사설망에 할당하지 않는다.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# Each official item is complete only when all listed subchecks are present.
# In particular, a successful HTTP response alone does not establish that a
# physical display, LED, microphone, or browser scenario worked.
NUMBER_REQUIREMENTS = {
    'A1': ('baseline:A1',), 'A2': ('baseline:A2',),
    'A3': ('baseline:A3', 'A3-500-manual'), 'A4': ('baseline:A4', 'A4-two-three', 'A4-500-manual'),
    'A5': ('baseline:A5', 'A5-device', 'A5-voice', 'A5-502', 'A5-500-manual'),
    'A6': ('A6-stream', 'A6-400', 'A6-502'),
    'A7': ('A7-right', 'A7-left', 'A7-400', 'A7-502'),
    'A8': ('A8-left', 'A8-right', 'A8-up', 'A8-down', 'A8-400', 'A8-502'),
    'A9': ('A9-response', 'A9-400', 'A9-502', 'A9-invalid-manual'),
    'D1': ('D1-stream', 'D1-physical'),
    'D2': ('D2-17', 'D2-27', 'D2-invalid-pin', 'D2-physical'),
    'D3': ('D3-response', 'D3-empty-text', 'D3-physical'),
    'D4': ('D4-response', 'D4-speech'),
    'D5': ('D5-format', 'D5-invalid-json', 'D5-empty-content', 'D5-failure-manual'),
    'R1': ('baseline:R1', 'R1-malformed-json-local', 'R1-unknown-tool-local', 'R1-R2-server-version-manual'),
    'R2': ('baseline:R2', 'R2-invalid-direction-local', 'R2-step-bounds-local', 'R1-R2-server-version-manual'),
    'R3': ('baseline:R3',), 'R4': ('baseline:R4',),
    'R5': ('baseline:R5', 'R5-direction', 'R5-guess', 'R5-empty-args', 'R5-guess-correction'),
    'R6': ('R6-manual', 'A5-502', 'A6-502', 'A7-502', 'A8-502', 'A9-502'),
    'R7': ('R7-manual',), 'R8': ('R8-manual', 'R8-then'),
    'R9': ('R9-manual', 'R9-source-comparison'),
    'R10': ('R10-manual', 'A5-device', 'A5-voice', 'R8-then'),
}

MANUAL_ITEMS = {
    'R1-R2-server-version-manual': '실행 중 PC 서버를 검증 대상 로컬 소스로 재시작했음을 확인',
    'A3-500-manual': 'YOLO 추론 실패 시 500 yolo_failed 응답 확인',
    'A4-500-manual': 'VLM 추론 실패 시 500 vlm_failed 응답 확인',
    'A5-500-manual': 'PC LLM 추론 실패 시 500 llm_failed 응답 확인',
    'A9-invalid-manual': '잘못된 음성 응답에서 502 invalid_device_response 확인',
    'D1-physical': '실제 카메라 영상과 대시보드 스냅샷 확인',
    'D2-physical': '좌우 LED 점멸 직접 확인',
    'D3-physical': 'OLED 네 방향 표시 직접 확인',
    'D4-speech': 'PTT 발화와 STT 텍스트 확인',
    'D5-failure-manual': '기기 LLM 추론 실패 시 500 오류 응답 확인',
    'F101': '기존 API·도구·규칙과 2~3문장 설명·제안·연속 이동 확인',
    'F102': '카메라·LED·OLED 기기 서버 및 출력 독립성 확인',
    'F103': '기기 등록·영상 중계·탭별 도구 호출과 이력 분리 확인',
    'F104': '네 방향 OLED·좌우 LED 및 연속 출력 확인',
    'F201': 'PTT 녹음과 인식·seq·무음·최신값 확인',
    'F202': '음성 자동 입력·전송·처리 중 대기·장애 표시 확인',
    'F203': '기기 LLM 스키마·추론·응답 및 모델 로딩 확인',
    'F204': '기기 텍스트와 음성에 공통 규칙 적용 및 오류 격리 확인',
    'F301': '텍스트·음성 move/describe/ask와 연속 이동 전체 시나리오',
    'F302': '음성 되묻기와 후속 답변 시나리오',
    'F303': '화면의 연결·처리 상태 및 장애 후 history 보존',
    'R6-manual': '기기 장애 격리와 OLED 실패 동작 관찰',
    'R7-manual': '기기별 대화 이력 관리와 완료 후 초기화 관찰',
    'R8-manual': '방향별 OLED·LED와 연속 출력 순서 관찰',
    'R9-manual': '텍스트·실제 음성의 동일한 도구 및 규칙 비교',
    'R10-manual': '로컬과 기기 응답 문구 및 도구 인자 비교',
}


def add(rows, item_id, title, result, detail=''):
    status = 'SKIP' if result is None else ('PASS' if result else 'FAIL')
    row = {'id': item_id, 'title': title, 'status': status, 'detail': detail}
    rows.append(row)
    print(f'[{status}] {item_id}: {title}' + (f' - {detail}' if detail else ''), flush=True)


def exit_code(rows):
    return 1 if any(row['status'] == 'FAIL' for row in rows) else 0


def _manual_row_has_provenance(row):
    evidence, observation = row.get('evidence'), row.get('observation')
    if row.get('source') != 'manual' or not isinstance(evidence, dict) or not isinstance(observation, dict):
        return False
    digest = evidence.get('sha256')
    if (not isinstance(digest, str) or len(digest) != 64
            or any(char not in '0123456789abcdef' for char in digest)):
        return False
    return (observation.get('id') == row.get('id') and observation.get('status') == row.get('status')
            and evidence.get('path') == observation.get('evidence')
            and evidence.get('copy') == 'manual_evidence/' + digest + '.bin'
            and digest == observation.get('evidence_sha256')
            and all(isinstance(observation.get(key), str) and observation[key].strip()
                    for key in ('observer', 'observed_at', 'description', 'evidence')))


def numbered_coverage(rows):
    """Conservative A/D/R coverage: missing subchecks remain SKIP."""
    by_id = {}
    for row in rows:
        status = row.get('status')
        if row.get('id') in MANUAL_ITEMS and status == 'PASS' and not _manual_row_has_provenance(row):
            status = 'SKIP'
        by_id.setdefault(row.get('id'), []).append(status)
    result = {}
    for number, required in NUMBER_REQUIREMENTS.items():
        statuses = [status for item in required for status in by_id.get(item, [])]
        if 'FAIL' in statuses:
            status = 'FAIL'
        elif any(not by_id.get(item) or any(s != 'PASS' for s in by_id[item]) for item in required):
            status = 'SKIP'
        else:
            status = 'PASS'
        has_manual = any(item in MANUAL_ITEMS for item in required)
        has_auto = any(item not in MANUAL_ITEMS for item in required)
        verification = 'automatic+manual' if has_manual and has_auto else ('manual' if has_manual else 'automatic')
        result[number] = {'status': status, 'verification': verification, 'required_checks': list(required)}
    return result


def is_complete(rows):
    coverage = numbered_coverage(rows)
    if not all(item['status'] == 'PASS' for item in coverage.values()):
        return False
    # Every physical observation and F101-F303 sign-off must have separate,
    # explicit human provenance. HTTP success cannot stand in for observation.
    for scenario in MANUAL_ITEMS:
        matches = [row for row in rows if row.get('id') == scenario]
        if not matches or any(row.get('status') != 'PASS' or not _manual_row_has_provenance(row) for row in matches):
            return False
    return not any(row.get('status') == 'FAIL' for row in rows)


def load_manual_observations(path):
    """Load explicit human observations; they are labeled, not verified by code."""
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError('수동 확인 기록을 읽을 수 없습니다.') from exc
    checks = payload.get('observations') if isinstance(payload, dict) and payload.get('version') == 1 else None
    if not isinstance(checks, list):
        raise ValueError('수동 확인 기록에는 version: 1과 observations 배열이 필요합니다.')
    observations = {}
    seen = set()
    for item in checks:
        if not isinstance(item, dict) or item.get('id') not in MANUAL_ITEMS:
            raise ValueError('알 수 없는 수동 확인 항목입니다.')
        item_id = item['id']
        if item_id in seen:
            raise ValueError('수동 확인 항목이 중복되었습니다.')
        seen.add(item_id)
        if all(item.get(key, '') == '' for key in ('status', 'observer', 'observed_at', 'description', 'evidence')):
            continue
        if item.get('status') not in ('PASS', 'FAIL'):
            raise ValueError('수동 확인 항목이 중복되었거나 상태가 올바르지 않습니다.')
        if any(not isinstance(item.get(k), str) or not item[k].strip()
               for k in ('observer', 'observed_at', 'description', 'evidence')):
            raise ValueError('수동 확인에는 확인자·시각·설명·근거가 필요합니다.')
        try:
            timestamp = datetime.fromisoformat(item['observed_at'].replace('Z', '+00:00'))
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError('timezone required')
        except ValueError as exc:
            raise ValueError('수동 확인 시각은 시간대를 포함한 ISO 형식이어야 합니다.') from exc
        reference = Path(item['evidence'])
        if not reference.is_absolute():
            reference = Path(path).resolve().parent / reference
        try:
            reference = reference.resolve(strict=True)
            if not reference.is_file() or reference == Path(path).resolve() or reference.stat().st_size == 0:
                raise ValueError('확인 기록과 다른 비어 있지 않은 근거 파일이 필요합니다.')
            digest = hashlib.sha256()
            with reference.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
        except OSError as exc:
            raise ValueError('수동 확인 근거 파일을 읽을 수 없습니다.') from exc
        observations[item_id] = {**item, 'evidence_sha256': digest.hexdigest()}
    return observations


def device_url(ip):
    parsed = ipaddress.ip_address(ip)
    if parsed.version != 4 or parsed.is_unspecified or parsed.is_multicast:
        raise ValueError('기기 주소는 IPv4 주소여야 합니다.')
    return f'http://{parsed}:8080'


def request(url, path, *, payload=None, body=None, timeout=8, stream=False):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else body
    headers = {'Content-Type': 'application/json'} if payload is not None else {}
    req = urllib.request.Request(url.rstrip('/') + path, data=data, headers=headers)
    try:
        try:
            response = OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            content_type = response.headers.get('Content-Type', '')
            raw = response.read(512 if stream else 1024 * 1024)
            status = response.status
        try:
            result = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError, RecursionError):
            result = None
        return status, result, raw, content_type
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return None, None, b'', f'{type(exc).__name__}: {exc}'


def http_check(rows, item_id, title, url, path, expected_status, expected_error=None, **kwargs):
    status, body, raw, info = request(url, path, **kwargs)
    valid = status == expected_status and (expected_error is None or
            isinstance(body, dict) and body.get('error') == expected_error)
    add(rows, item_id, title, valid, f'HTTP {status}; response={body!r}' if status is not None else info)
    return status, body, raw, info


def run_error_contracts(url, rows):
    for item, path, payload in (
        ('A6-400', '/api/camera-stream?ip=bad%2Fhost', None),
        ('A7-400', '/api/robot-signal', {'ip': '127.0.0.1', 'direction': 'up'}),
        ('A8-400', '/api/oled-display', {'ip': '127.0.0.1', 'direction': 'diagonal'}),
        ('A9-400', '/api/voice-poll?ip=bad%2Fhost', None),
    ):
        http_check(rows, item, '잘못된 요청', url, path, 400, 'invalid_request', payload=payload)
    for item, path, error, payload in (
        ('A6-502', '/api/camera-stream?ip=' + UNREACHABLE, 'camera_unreachable', None),
        ('A7-502', '/api/robot-signal', 'device_unreachable', {'ip': UNREACHABLE, 'direction': 'right'}),
        ('A8-502', '/api/oled-display', 'device_unreachable', {'ip': UNREACHABLE, 'direction': 'right'}),
        ('A9-502', '/api/voice-poll?ip=' + UNREACHABLE, 'device_unreachable', None),
        ('A5-502', '/api/llm-answer', 'device_llm_unreachable',
         {'prompt': '앞에 뭐가 있어?', 'source': 'device', 'ip': UNREACHABLE}),
    ):
        http_check(rows, item, '연결할 수 없는 기기', url, path, 502, error, payload=payload, timeout=15)


def run_device_error_contracts(ip, rows):
    """기기의 잘못된 입력만 확인한다. GPIO·OLED 정상 동작과 모델은 호출하지 않는다."""
    device = device_url(ip)
    http_check(rows, 'D2-invalid-pin', '기기 LED 잘못된 핀', device,
               '/gpio-blink?pin=999', 400, 'invalid_request')
    http_check(rows, 'D3-empty-text', '기기 OLED 빈 글자', device,
               '/oled-display?text=', 400, 'invalid_request')
    http_check(rows, 'D5-invalid-json', '기기 LLM 잘못된 JSON', device,
               '/llm-infer', 400, 'invalid_json', body=b'{')
    http_check(rows, 'D5-empty-content', '기기 LLM 빈 내용', device,
               '/llm-infer', 400, 'empty_user_content', payload={'user_content': '', 'history': []})


def voice_valid(body):
    return (isinstance(body, dict) and type(body.get('seq')) is int and body['seq'] >= 0
            and isinstance(body.get('text'), str))


def run_local_rule_contracts(rows, parser=None):
    """R1/R2 경계를 현재 제출된 파서로 검사한다. 서버에 로드된 버전은 별도다."""
    cases = (
        ('R1-malformed-json-local', '깨진 JSON의 describe 대체', [
            ('{"tool":', 'describe', {})]),
        ('R1-unknown-tool-local', '알 수 없는 tool의 describe 대체', [
            ('{"tool":"unknown","args":{}}', 'describe', {})]),
        ('R2-invalid-direction-local', '잘못된 방향의 ask 대체', [
            ('{"tool":"move","args":{"direction":"sideways","steps":2}}', 'ask', {'steps': 2})]),
        ('R2-step-bounds-local', '잘못된 칸 수의 정수 범위 보정', [
            ('{"tool":"move","args":{"direction":"right","steps":-5}}', 'move', {'direction': 'right', 'steps': 1}),
            ('{"tool":"move","args":{"direction":"right","steps":999}}', 'move', {'direction': 'right', 'steps': 10}),
            ('{"tool":"move","args":{"direction":"right","steps":true}}', 'move', {'direction': 'right', 'steps': 1}),
            ('{"tool":"move","args":{"direction":"right","steps":"bad"}}', 'move', {'direction': 'right', 'steps': 1})]),
    )
    if parser is None:
        try:
            path = Path(__file__).resolve().parents[1] / 'core_pjt' / 'workflow.py'
            spec = importlib.util.spec_from_file_location('_round3_local_workflow', path)
            if spec is None or spec.loader is None:
                raise ImportError('workflow.py loader unavailable')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            parser = module.parse_tool_call
        except Exception as exc:
            for item, title, _ in cases:
                add(rows, item, title, None, f'로컬 단위 검사 불가: {type(exc).__name__}: {exc}')
            return
    for item, title, inputs in cases:
        try:
            results = [parser(raw) for raw, _, _ in inputs]
            ok = all(isinstance(result, dict) and result.get('tool') == expected_tool
                     and result.get('args') == expected_args
                     and ('steps' not in expected_args or type(result['args'].get('steps')) is int)
                     for result, (_, expected_tool, expected_args) in zip(results, inputs))
            add(rows, item, title, ok, '로컬 파서 단위 검사 (실행 중인 서버 버전과 별개)')
        except Exception as exc:
            add(rows, item, title, False, f'로컬 파서 예외: {type(exc).__name__}: {exc}')


def run_api_scenarios(url, ip, rows):
    """기기 LLM/API에 전달한 합성 입력만 확인한다. 실제 발화·화면·출력은 별도다."""
    print('추가 API 시나리오: voice는 API 출처 값이며 실제 PTT 발화가 아닙니다. '
          '모델 응답은 실행마다 달라질 수 있으므로 결과는 해당 실행의 관측값입니다.', flush=True)

    def ask_api(prompt, source='device', history=None):
        status, body, _, detail = request(url, '/api/llm-answer', payload={
            'ip': ip, 'source': source, 'prompt': prompt, 'history': history or []}, timeout=150)
        return status, body, detail

    def move_matches(result, direction, steps, then=None):
        status, data, _ = result
        return (status == 200 and isinstance(data, dict) and data.get('tool') == 'move'
                and data.get('args') == {'direction': direction, 'steps': steps}
                and data.get('need_more_info') is False and isinstance(data.get('message'), str)
                and '칸' not in data['message']
                and (data.get('then') in (None, []) if then is None else data.get('then') == then))

    def describe(result):
        status, body, detail = result
        return f'HTTP {status}; response={body!r}' if status is not None else detail

    text_result = ask_api('오른쪽으로 2칸 가', source='device')
    voice_result = ask_api('오른쪽으로 2칸 가', source='voice')
    matched = (move_matches(text_result, 'right', 2) and move_matches(voice_result, 'right', 2)
               and text_result[1].get('args') == voice_result[1].get('args')
               and text_result[1].get('then') == voice_result[1].get('then'))
    add(rows, 'R9-source-comparison', '동일 입력의 device/voice API 비교', matched,
        f'device: {describe(text_result)}; voice: {describe(voice_result)}; 실제 PTT 미검사')

    def previous_ask(guess=None):
        args = {'steps': 2}
        if guess:
            args['guess'] = guess
        return [{'role': 'user', 'content': '저쪽으로 2칸 가'},
                {'role': 'assistant', 'content': json.dumps({'tool': 'ask', 'args': args,
                                                            'message': '어느 쪽으로 갈까요?'}, ensure_ascii=False)}]

    direction = ask_api('왼쪽', source='voice', history=previous_ask())
    add(rows, 'R5-direction', '합성 되묻기 이력과 방향 답변', move_matches(direction, 'left', 2),
        describe(direction) + '; 합성 이력·API 입력')
    guess = ask_api('응', source='voice', history=previous_ask('up'))
    add(rows, 'R5-guess', '합성 방향 제안과 승인 답변', move_matches(guess, 'up', 2),
        describe(guess) + '; 합성 이력·API 입력')
    def prior_without_steps(guess=None):
        args = {'guess': guess} if guess else {}
        return [{'role': 'user', 'content': '저쪽으로 가'},
                {'role': 'assistant', 'content': json.dumps({'tool': 'ask', 'args': args,
                                                            'message': '어느 쪽으로 갈까요?'}, ensure_ascii=False)}]
    empty_args = ask_api('왼쪽', source='voice', history=prior_without_steps())
    add(rows, 'R5-empty-args', '칸 수 없는 되묻기의 방향 답변', move_matches(empty_args, 'left', 1),
        describe(empty_args) + '; 합성 이력·API 입력')
    correction = ask_api('왼쪽', source='voice', history=prior_without_steps('right'))
    add(rows, 'R5-guess-correction', '칸 수 없는 제안에 다른 방향 답변', move_matches(correction, 'left', 1),
        describe(correction) + '; 합성 이력·API 입력')
    sequence = ask_api('오른쪽으로 2칸 가고 위로 1칸 가')
    message = sequence[1].get('message', '') if isinstance(sequence[1], dict) else ''
    message = message if isinstance(message, str) else ''
    ordered = '오른쪽' in message and '위' in message and message.index('오른쪽') < message.index('위')
    add(rows, 'R8-then', '연속 이동 API 응답',
        move_matches(sequence, 'right', 2, [{'direction': 'up', 'steps': 1}]) and ordered,
        describe(sequence) + '; 실제 OLED/LED 순서 미검사')


def run_device(url, ip, rows):
    device = device_url(ip)
    run_device_error_contracts(ip, rows)
    print('실기기 시험: 좌우 LED가 깜빡이고 OLED 표시가 바뀝니다.', flush=True)
    for item, endpoint, base in (('D1-stream', '/stream.mjpg', device),
                                  ('A6-stream', '/api/camera-stream?ip=' + ip, url)):
        status, _, raw, ctype = request(base, endpoint, stream=True, timeout=15)
        add(rows, item, 'MJPEG 스트림 응답 시작',
            status == 200 and 'multipart/x-mixed-replace' in ctype and b'\xff\xd8' in raw,
            f'HTTP {status}; {ctype}; 첫 데이터 {len(raw)} bytes')
    for pin in (17, 27):
        status, body, _, _ = request(device, f'/gpio-blink?pin={pin}', timeout=15)
        add(rows, f'D2-{pin}', '기기 LED 요청 응답', status == 200 and isinstance(body, dict) and body.get('ok') is True,
            f'HTTP {status}; {body!r}')
    status, body, _, _ = request(device, '/oled-display?text=LEFT', timeout=15)
    add(rows, 'D3-response', 'OLED 요청 응답', status == 200 and isinstance(body, dict) and body.get('ok') is True,
        f'HTTP {status}; {body!r}')
    for direction in ('right', 'left'):
        status, body, _, _ = request(url, '/api/robot-signal', payload={'ip': ip, 'direction': direction}, timeout=15)
        add(rows, 'A7-' + direction, 'PC에서 LED 요청', status == 200 and isinstance(body, dict) and body.get('ok') is True,
            f'HTTP {status}; {body!r}')
    for direction in ('left', 'right', 'up', 'down'):
        status, body, _, _ = request(url, '/api/oled-display', payload={'ip': ip, 'direction': direction}, timeout=15)
        add(rows, 'A8-' + direction, 'PC에서 OLED 요청', status == 200 and isinstance(body, dict) and body.get('ok') is True,
            f'HTTP {status}; {body!r}')
    for item, endpoint, base in (('D4-response', '/voice-text', device),
                                  ('A9-response', '/api/voice-poll?ip=' + ip, url)):
        status, body, _, _ = request(base, endpoint, timeout=15)
        add(rows, item, '음성 최신 결과 형식', status == 200 and voice_valid(body), f'HTTP {status}; {body!r}')
    status, body, _, _ = request(device, '/llm-infer', payload={'user_content': '오른쪽으로 2칸 가', 'history': []}, timeout=150)
    ok = (status == 200 and isinstance(body, dict) and body.get('tool') in ('move', 'describe', 'ask')
          and isinstance(body.get('args'), dict) and isinstance(body.get('message'), str))
    add(rows, 'D5-format', '기기 LLM 응답 형식', ok, f'HTTP {status}; {body!r}')
    for source in ('device', 'voice'):
        status, body, _, _ = request(url, '/api/llm-answer', payload={'ip': ip, 'source': source,
                                      'prompt': '오른쪽으로 2칸 가', 'history': []}, timeout=150)
        ok = (status == 200 and isinstance(body, dict) and body.get('tool') == 'move'
              and body.get('args') == {'direction': 'right', 'steps': 2}
              and isinstance(body.get('message'), str) and '2칸' not in body['message'])
        add(rows, 'A5-' + source, '기기 LLM 및 방향 이동 규칙', ok, f'HTTP {status}; {body!r}')
    run_api_scenarios(url, ip, rows)


def manual_checks(rows, observations=None):
    observations = observations or {}
    for item, title in MANUAL_ITEMS.items():
        observed = observations.get(item)
        if observed is None:
            add(rows, item, title, None, '별도 실물 또는 화면 확인 필요')
            continue
        detail = (f"수동 확인: {observed['observer']} / {observed['observed_at']} / "
                  f"{observed['description']} / 근거: {observed['evidence']}")
        add(rows, item, title, observed['status'] == 'PASS', detail)
        # Preserve the complete human attestation so a reader can distinguish it
        # from an automated measurement. This is not a cryptographic proof.
        rows[-1]['source'] = 'manual'
        rows[-1]['observation'] = observed
        rows[-1]['evidence'] = {'path': observed['evidence'], 'sha256': observed['evidence_sha256']}


def archive_manual_evidence(rows, manual_file, output):
    """명시된 실물 관찰 근거를 결과 폴더에 보관하고 해시를 재검증한다."""
    manual_rows = [row for row in rows if row.get('source') == 'manual']
    if not manual_rows:
        return
    root = Path(output).resolve(strict=True)
    evidence_dir = root / 'manual_evidence'
    if evidence_dir.is_symlink():
        raise ValueError('수동 근거 폴더는 심볼릭 링크일 수 없습니다.')
    evidence_dir.mkdir(exist_ok=True)
    evidence_dir = evidence_dir.resolve(strict=True)
    if not evidence_dir.is_relative_to(root):
        raise ValueError('수동 근거 저장 경로가 결과 폴더 밖입니다.')

    def digest_file(path):
        result = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                result.update(block)
        return result.hexdigest()

    for row in manual_rows:
        observation = row['observation']
        source = Path(observation['evidence'])
        if not source.is_absolute():
            source = Path(manual_file).resolve().parent / source
        try:
            source = source.resolve(strict=True)
            expected = observation['evidence_sha256']
            if digest_file(source) != expected:
                raise ValueError('수동 확인 이후 근거 파일이 변경되었습니다.')
            destination = evidence_dir / (expected + '.bin')
            if destination.is_symlink():
                raise ValueError('수동 근거 사본은 심볼릭 링크일 수 없습니다.')
            created = False
            try:
                with source.open('rb') as src, destination.open('xb') as dst:
                    created = True
                    for block in iter(lambda: src.read(1024 * 1024), b''):
                        dst.write(block)
            except FileExistsError:
                if not destination.is_file():
                    raise ValueError('수동 근거 사본 경로가 파일이 아닙니다.')
            if digest_file(destination) != expected or digest_file(source) != expected:
                if created:
                    destination.unlink(missing_ok=True)
                raise ValueError('수동 근거 복사본이 원본과 다릅니다.')
            row['evidence']['copy'] = 'manual_evidence/' + destination.name
        except OSError as exc:
            raise ValueError('수동 확인 근거를 결과 폴더에 보관할 수 없습니다.') from exc


def run_baseline(url, output, quick, rows):
    status, _, _, info = request(url, '/', timeout=5)
    if status is None:
        add(rows, 'A1-A5-baseline', '기존 검증기 서버 연결', False, info)
        return False
    path = output / 'baseline'
    path.mkdir()
    evidence = baseline.Evidence(path, url, quick)
    try:
        baseline.run_quick(evidence)
        if all(record['response']['status_code'] is None for record in evidence.records):
            add(rows, 'A1-A5-baseline', '기존 검증기 서버 연결', False, 'PC 서버에 연결할 수 없습니다.')
            return False
        baseline.run_input_regressions(evidence)
        if not quick:
            baseline.run_models(evidence)
        ok = baseline.summarize(evidence)
        add(rows, 'A1-A5-baseline', '2회차 API 검증기' + (' 빠른 검사' if quick else ' 전체 검사'), ok,
            f'상세 증거: {path}')
        # Number-level rows in a quick run stay unverified, even when all of its
        # subset checks pass. A failed subcheck is always retained as FAIL.
        for number in (*(f'A{i}' for i in range(1, 6)), *(f'R{i}' for i in range(1, 6))):
            checks = [check for check in evidence.checks
                      if check.get('item_id') == number or
                      number == 'A5' and str(check.get('item_id', '')).startswith('A5-')]
            passed = all(check.get('passed') is True for check in checks)
            status = False if checks and not passed else (True if checks and not quick else None)
            add(rows, 'baseline:' + number, '기존 검증 세부 항목', status,
                f'{sum(check.get("passed") is True for check in checks)}/{len(checks)}; '
                + ('빠른 검사는 부분 범위' if quick else '전체 기존 검사 범위'))
        a4 = next((record for record in evidence.records if record.get('case_id') == 'A4-sample'), None)
        if not quick and a4 is not None:
            description = baseline.json_object(a4).get('description')
            add(rows, 'A4-two-three', '장면 설명 2~3문장 및 장애물 상태',
                baseline.a4_description_valid(description), 'A4 제공 샘플의 실제 API 응답')
        return True
    finally:
        evidence.log_file.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
        epilog='R1/R2는 로컬 파서 검사 외에도 실행 중 PC 서버가 동일 소스로 재시작됐다는 수동 근거가 필요합니다. '
               '종료 코드 0은 실행한 검사에 FAIL이 없다는 뜻이며 SKIP은 전체 PASS가 아닙니다.')
    parser.add_argument('--url', default='http://127.0.0.1:8034')
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--device', metavar='IP', help='실제 Pi IPv4 주소. LED/OLED 동작 발생')
    parser.add_argument('--scenarios-only', action='store_true', help='--device와 함께 합성 API 시나리오만 검사; 실물 출력 생략')
    parser.add_argument('--device-contracts-only', action='store_true', help='--device와 함께 기기 오류 응답만 검사; 실물 출력 생략')
    parser.add_argument('--manual-evidence', type=Path,
                        help='확인자·시간·관찰 내용·실제 근거 파일을 기재한 수동 확인 JSON')
    parser.add_argument('--write-manual-template', type=Path,
                        help='빈 수동 확인 양식 생성 (기존 파일을 덮어쓰지 않음)')
    parser.add_argument('--output', type=Path, help='새 결과 폴더 (기본: output/round3-날짜시간)')
    args = parser.parse_args(argv)
    if args.write_manual_template:
        if args.quick or args.device or args.scenarios_only or args.device_contracts_only or args.manual_evidence or args.output:
            parser.error('--write-manual-template은 다른 검사 옵션과 함께 사용할 수 없습니다.')
        template = {'version': 1, 'observations': [
            {'id': item, 'title': title, 'status': '', 'observer': '', 'observed_at': '',
             'description': '', 'evidence': ''} for item, title in MANUAL_ITEMS.items()]}
        try:
            with args.write_manual_template.open('x', encoding='utf-8') as stream:
                json.dump(template, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
        except (OSError, ValueError) as exc:
            parser.error(f'수동 확인 양식을 새 파일로 만들 수 없습니다: {exc}')
        print(f'빈 양식: {args.write_manual_template} (확인한 항목만 작성하세요. 빈 항목은 PASS가 아닙니다.)', flush=True)
        return 0
    if args.quick and args.device:
        parser.error('--quick과 --device는 함께 사용할 수 없습니다.')
    if args.scenarios_only and (not args.device or args.quick):
        parser.error('--scenarios-only는 --device IP와 함께 사용하며 --quick과 함께 쓸 수 없습니다.')
    if args.device_contracts_only and (not args.device or args.quick or args.scenarios_only):
        parser.error('--device-contracts-only는 --device IP와 함께 단독으로 사용해야 합니다.')
    if args.device:
        try:
            device_url(args.device)
        except ValueError as exc:
            parser.error(str(exc))
    try:
        observations = load_manual_observations(args.manual_evidence) if args.manual_evidence else {}
    except ValueError as exc:
        parser.error(str(exc))
    output = args.output or Path('output') / ('round3-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error('기존 결과를 덮어쓰지 않습니다. 새 --output을 지정하세요.')
    rows = []
    try:
        if args.device_contracts_only:
            add(rows, 'A1-A5-baseline', '2회차 API 기존 검사', None, '기기 오류 응답 부분 검사에서 생략')
            add(rows, 'D1-D5-http', '기기 정상 동작 HTTP 검사', None, '기기 오류 응답 부분 검사에서 생략')
            run_device_error_contracts(args.device, rows)
        elif args.scenarios_only:
            add(rows, 'A1-A5-baseline', '2회차 API 기존 검사', None, '시나리오 부분 검사에서 생략')
            add(rows, 'D1-D5-http', '기기 기본 HTTP 및 LED/OLED 요청', None, '시나리오 부분 검사에서 생략')
            run_api_scenarios(args.url, args.device, rows)
        else:
            connected = run_baseline(args.url, output, args.quick, rows)
            if connected:
                if not args.quick:
                    run_local_rule_contracts(rows)
                run_error_contracts(args.url, rows)
                if args.device:
                    run_device(args.url, args.device, rows)
        manual_checks(rows, observations)
        if observations:
            archive_manual_evidence(rows, args.manual_evidence, output)
        if not args.device:
            add(rows, 'D1-D5', '기기 HTTP 검사', None, '--device IP 옵션이 없습니다.')
        coverage = numbered_coverage(rows)
        complete = is_complete(rows)
        print('번호별 결과 (수동 관찰은 수동 확인으로 표시):', flush=True)
        for number, item in coverage.items():
            label = {'automatic': '자동', 'manual': '수동', 'automatic+manual': '자동+수동'}[item['verification']]
            print(f'[{item["status"]}] {number} ({label})', flush=True)
        result = {'scope': 'device-contracts' if args.device_contracts_only else ('device-scenarios' if args.scenarios_only else ('quick' if args.quick else ('device' if args.device else 'without-device'))),
                  'all_requirements_verified': complete, 'coverage_by_number': coverage, 'results': rows}
        (output / 'round3-results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        if complete:
            print(f'결과: {output}; 자동 검사와 명시된 수동 확인을 포함해 필수 항목 통과.', flush=True)
        else:
            print(f'결과: {output}; SKIP 또는 미구현 검사가 있어 전체 요구사항 PASS가 아닙니다.', flush=True)
        print('종료 코드 0은 실행한 검사에 FAIL이 없다는 뜻이며 SKIP은 포함되지 않습니다.', flush=True)
        return exit_code(rows)
    except Exception as exc:
        print(f'검증 중단: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(main())
