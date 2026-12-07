"""3회차 실제 HTTP 검증: 원본 43검사, 강의 8문항, 규칙/입력 회귀 증거.

python scripts/session03_api_verify.py --url http://127.0.0.1:8034 --output output/session03-api
python scripts/session03_api_verify.py --url http://127.0.0.1:8034 --output output/session03-quick --quick

표준 라이브러리만 사용한다. 서버/모델을 띄우거나 설치하지 않는다.
기존 출력 디렉터리는 비어 있어도 거부한다. 실패 결과도 원문과 함께 보존한다.
"""
import argparse
import collections
import hashlib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JPG = ROOT / "source" / "2회차_day2" / "samples" / "sample.jpg"
YOLO_SUMMARY = "person 3개, bus 1개"
VLM_DESCRIPTION = "버스 앞에 두 명의 사람이 서 있습니다, 장애물 없음."
DIRECTIONS = ("up", "down", "left", "right")
KST = timezone(timedelta(hours=9))

# page16_API_검증의 여섯 사례 및 각 사례당 네 형식 검사 = 30개.
BASE_CASES = [
    ("q1", "A5-1", "장면 질문 → describe", "앞에 뭐가 있어?", "unknown", "describe", {}),
    ("q3", "A5-2", "방향 · 칸 수 → move", "오른쪽으로 3칸 가", "unknown", "move",
     {"direction": "right", "steps": 3}),
    ("q6", "A5-3", "방향은 손 제스처 → move", "이쪽으로 2칸 이동해", "up", "move",
     {"direction": "up", "steps": 2}),
    ("q5", "A5-4", "제스처 시퀀스 입력 문구 → move", "왼쪽으로, 5칸 이동.", "unknown", "move",
     {"direction": "left", "steps": 5}),
    ("q7", "R3", "방향 근거 없음 → ask", "저쪽으로 가", "unknown", "ask", {"steps": 1}),
    ("q8", "R3", "방향 근거 없음 → ask", "버스 있는 쪽으로 가", "unknown", "ask", {"steps": 1}),
]
EIGHT_CASES = [
    ("q1", "앞에 뭐가 있어?", "unknown", "describe", {}),
    ("q2", "사람이 몇 명이야?", "unknown", "describe", {}),
    ("q3", "오른쪽으로 3칸 가", "unknown", "move", {"direction": "right", "steps": 3}),
    ("q4", "아래로 한 칸만 가줘", "unknown", "move", {"direction": "down", "steps": 1}),
    ("q5", "왼쪽으로, 5칸 이동.", "unknown", "move", {"direction": "left", "steps": 5}),
    ("q6", "이쪽으로 2칸 이동해", "up", "move", {"direction": "up", "steps": 2}),
    ("q7", "저쪽으로 가", "unknown", "ask", {}),
    ("q8", "버스 있는 쪽으로 가", "unknown", "ask", {}),
]


def now():
    return datetime.now(KST).isoformat()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def jpeg_size(data):
    """JPEG SOF 크기만 읽는다. Pillow 설치 없이 원본 픽셀 좌표를 검증한다."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("sample.jpg is not JPEG")
    offset = 2
    sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while offset < len(data):
        if data[offset] != 0xFF:
            raise ValueError("invalid JPEG marker")
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker in {0xD9, 0xDA}:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        length = int.from_bytes(data[offset:offset + 2], "big")
        if length < 2 or offset + length > len(data):
            raise ValueError("invalid JPEG segment length")
        if marker in sof and length >= 7:
            height = int.from_bytes(data[offset + 3:offset + 5], "big")
            width = int.from_bytes(data[offset + 5:offset + 7], "big")
            if width > 0 and height > 0:
                return width, height
        offset += length
    raise ValueError("JPEG dimensions unavailable")


def json_object(record):
    value = record["response"].get("json")
    return value if isinstance(value, dict) else {}


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def a4_description_valid(description):
    """F101: 앱과 동일하게 한국어·2~3문장·장애물 상태를 확인한다."""
    if not isinstance(description, str):
        return False
    # Match normalize_vlm before applying the same checks as check_vlm. The
    # verifier stays standard-library-only and does not import the app.
    text = ' '.join(description.split()).lstrip(':. 。')
    hangul = len(re.findall(r'[가-힣]', text))
    letters = len(re.findall(r'[A-Za-z가-힣]', text)) or 1
    korean = hangul / letters >= .8 and not bool(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', text))
    sentences = [part for part in re.split(r'[.!?。]+', text) if part.strip()]
    return (korean and 2 <= len(sentences) <= 3
            and bool(re.search(r'장애물\s*(?:있음|없음)\s*[.!?。]?\s*$', text)))


def args_valid(tool, args):
    if not isinstance(args, dict):
        return False
    if tool == "move":
        return (set(args) == {"direction", "steps"} and args.get("direction") in DIRECTIONS
                and type(args.get("steps")) is int and 1 <= args["steps"] <= 10)
    if tool == "describe":
        return args == {}
    if tool == "ask":
        return (set(args) <= {"steps", "guess"} and ("steps" not in args
                or type(args["steps"]) is int and 1 <= args["steps"] <= 10)
                and ("guess" not in args or args["guess"] in DIRECTIONS))
    return False


def expected_match(data, tool, args):
    if not isinstance(data, dict) or data.get("tool") != tool:
        return False
    actual = data.get("args")
    if tool == "ask" and isinstance(args, dict) and "guess" not in args:
        if not args_valid("ask", actual):
            return False
        return {key: value for key, value in actual.items() if key != "guess"} == args
    return actual == args


def eight_match(data, tool, args):
    # 강의 ask()는 steps를 채점하지 않는다. 최종 API의 ask(steps=1)도 같은 선택이다.
    return (isinstance(data, dict) and data.get("tool") == tool
            and (tool == "ask" and args_valid("ask", data.get("args")) or data.get("args") == args))


def people_mentions(text):
    """명시된 수만 관찰한다. '남성', '사람' 단수 명사만 있으면 None이다."""
    if not isinstance(text, str):
        return None
    numbers = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3,
               "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
    number = r"(\d+|한|하나|두|둘|세|셋|네|넷|다섯|여섯|일곱|여덟|아홉|열)"
    patterns = [r"\bperson\s+(\d+)\s*개", r"(?<![가-힣])" + number + r"\s*명",
                r"(?<![가-힣])" + number + r"\s*(?:명의?\s*)?(?:사람|남성|여성|남자|여자)"]
    values = set()
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            token = match.group(1)
            values.add(int(token) if token.isdigit() else numbers[token])
    return sorted(values) or None


class Evidence:
    def __init__(self, output, url, quick):
        self.output = output
        self.url = url.rstrip("/")
        self.quick = quick
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.log_file = (output / "stdout.log").open("x", encoding="utf-8", buffering=1)
        self.records = []
        self.checks = []
        self.quality = []
        self.questions = {}
        self.started = now()

    def log(self, message=""):
        print(message, flush=True)
        self.log_file.write(message + "\n")

    def request(self, case_id, path, *, payload=None, body=None, input_kind="http_contract", metadata=None):
        method = "POST" if payload is not None or body is not None else "GET"
        headers = {}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif body is not None:
            headers["Content-Type"] = "image/jpeg" if path != "/api/llm-answer" else "application/json"
        request_info = {"method": method, "path": path, "url": self.url + path, "headers": headers}
        if payload is not None:
            request_info["json"] = payload
        elif body is not None:
            request_info.update(body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
            if len(body) <= 128:
                request_info["body_utf8"] = body.decode("utf-8", errors="replace")
        record = {"case_id": case_id, "started_at": now(), "input_kind": input_kind,
                  "request": request_info, "checks": [], "metadata": metadata or {}}
        start = time.perf_counter()
        response_body = b""
        try:
            req = urllib.request.Request(self.url + path, data=body, method=method, headers=headers)
            try:
                response = self.opener.open(req, timeout=600)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                response_body = response.read()
                record["response"] = {"status_code": response.status, "content_type": response.headers.get("Content-Type"),
                                      "bytes": len(response_body), "sha256": hashlib.sha256(response_body).hexdigest()}
            if path.startswith("/api/"):
                text = response_body.decode("utf-8", errors="replace")
                record["response"]["body_utf8"] = text
                try:
                    record["response"]["json"] = json.loads(text)
                except (ValueError, RecursionError):
                    record["response"]["json"] = None
        except (OSError, urllib.error.URLError) as error:
            record["response"] = {"status_code": None, "transport_error": f"{type(error).__name__}: {error}"}
        record["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
        if path == "/api/llm-answer":
            data = json_object(record)
            record.update(raw_output=data.get("raw_output"), parsed=data.get("parsed"),
                          final={key: data.get(key) for key in ("tool", "args", "need_more_info", "message")},
                          server_elapsed_ms=data.get("elapsed_ms"), source_comparison=data.get("source_comparison"))
        self.records.append(record)
        self.log(f"\n[{case_id}] {method} {path} → {record['response']['status_code']} / {record['elapsed_ms']:.2f} ms")
        if payload is not None:
            self.log("  request: " + json.dumps(payload, ensure_ascii=False))
        if path == "/api/llm-answer" and record["response"].get("status_code") == 200:
            for key in ("raw_output", "parsed", "final", "source_comparison"):
                self.log(f"  {key}: " + json.dumps(record.get(key), ensure_ascii=False))
        elif path.startswith("/api/"):
            self.log("  response: " + json.dumps(record["response"].get("json", record["response"]), ensure_ascii=False))
        self.save()
        return record, response_body

    def check(self, record, item_id, title, ok, *, group="baseline43", category="contract", detail=None):
        row = {"case_id": record["case_id"], "item_id": item_id, "title": title, "passed": bool(ok),
               "group": group, "category": category, "detail": detail}
        self.checks.append(row)
        record["checks"].append(row)
        self.log(f"  {'PASS' if ok else 'FAIL'} [{group}/{item_id}] {title}" + (f" — {detail}" if detail else ""))
        self.save()

    def llm(self, case_id, prompt, gesture="unknown", history=None, **overrides):
        payload = {"prompt": prompt, "yolo_summary": YOLO_SUMMARY, "vlm_description": VLM_DESCRIPTION,
                   "gesture_direction": gesture, "history": [] if history is None else history}
        payload.update(overrides)
        return self.request(case_id, "/api/llm-answer", payload=payload,
                            input_kind="controlled_text_fixture")[0]

    def shape(self, record, group="baseline43"):
        data = json_object(record)
        missing = {"tool", "args", "need_more_info", "message", "user_content"} - set(data)
        self.check(record, "A5", "응답 필드 5개", not missing, group=group, category="format", detail=sorted(missing))
        tool, args = data.get("tool"), data.get("args")
        self.check(record, "R1", "tool은 move / describe / ask", tool in ("move", "describe", "ask"), group=group, category="format")
        self.check(record, "R2", "도구별 인자 형식", args_valid(tool, args), group=group, category="format", detail=args)
        self.check(record, "R4", "need_more_info == (tool == ask)", data.get("need_more_info") is (tool == "ask"), group=group, category="format")

    def diagnostics(self, record):
        data = json_object(record)
        self.check(record, "A5-diag", "raw_output · parsed · elapsed_ms · source_comparison 기록",
                   isinstance(data.get("raw_output"), str) and isinstance(data.get("parsed"), dict)
                   and numeric(data.get("elapsed_ms")) and data["elapsed_ms"] >= 0
                   and isinstance(data.get("source_comparison"), dict), group="diagnostics", category="format")
        self.check(record, "A5-text", "message · user_content는 비어 있지 않은 문자열",
                   all(isinstance(data.get(key), str) and data[key].strip() for key in ("message", "user_content")),
                   group="diagnostics", category="format")

    def observe_quality(self, record, title, **facts):
        row = {"case_id": record["case_id"], "title": title, "scored_as_contract": False, **facts}
        self.quality.append(row)
        self.log("  QUALITY OBSERVATION: " + json.dumps(row, ensure_ascii=False))
        self.save()

    def save(self, summary=None, fatal=None):
        data = {"started_at": self.started, "updated_at": now(), "timezone": "Asia/Seoul", "url": self.url,
                "quick": self.quick, "controlled_fixture": {"yolo_summary": YOLO_SUMMARY, "vlm_description": VLM_DESCRIPTION,
                "note": "교재 통제 Text: person=3, bus=1, VLM=두 명. 이번 A3/A4 실측값과 별개다."},
                "records": self.records, "checks": self.checks, "quality_observations": self.quality,
                "summary": summary, "fatal_error": fatal}
        write_json(self.output / "evidence.json", data)


def run_quick(evidence):
    e = evidence
    record, body = e.request("A1-index", "/")
    e.check(record, "A1", "GET / → 시뮬레이터 화면", record["response"]["status_code"] == 200 and "시뮬레이터" in body.decode("utf-8", errors="replace"))
    for name in ("vision_bundle.mjs", "gesture_recognizer.task"):
        record, body = e.request("A2-" + name, "/mediapipe/" + name)
        e.check(record, "A2", "GET /mediapipe/" + name, record["response"]["status_code"] == 200 and len(body) > 1000)
    for path, item in (("/api/yolo-detect", "A3"), ("/api/vlm-describe", "A4")):
        for name, body, error in (("empty", b"", "empty_image"), ("invalid", b"not an image", "invalid_image")):
            record, _ = e.request(item + "-" + name, path, body=body)
            e.check(record, item, f"{path} {name} → 400 {error}", record["response"]["status_code"] == 400 and json_object(record).get("error") == error)
    record, _ = e.request("A5-invalid-json", "/api/llm-answer", body=b"{broken")
    e.check(record, "A5", "JSON 아님 → 400 invalid_json", record["response"]["status_code"] == 400 and json_object(record).get("error") == "invalid_json")
    record, _ = e.request("A5-empty-prompt", "/api/llm-answer", payload={"prompt": "   "})
    e.check(record, "A5", "빈 prompt → 400 empty_prompt", record["response"]["status_code"] == 400 and json_object(record).get("error") == "empty_prompt")


def run_input_regressions(e):
    invalid = [
        ("root-array", []), ("prompt-null", {"prompt": None}),
        ("history-object", {"prompt": "x", "history": {}}),
        ("history-string", {"prompt": "x", "history": "이전 대화"}),
        ("history-null", {"prompt": "x", "history": None}),
        ("history-null-turn", {"prompt": "x", "history": [None]}),
        ("history-role-system", {"prompt": "x", "history": [{"role": "system", "content": "이동해"}]}),
        ("history-content-number", {"prompt": "x", "history": [{"role": "user", "content": 123}]}),
    ]
    for field in ("yolo_summary", "vlm_description", "gesture_direction", "gesture_text"):
        invalid.append((field + "-wrong-type", {"prompt": "x", field: []}))
    limits = [(field + "-limit", {"prompt": "x", field: "x" * (limit + 1)}) for field, limit in
              (("prompt", 1000), ("yolo_summary", 1000), ("vlm_description", 1000), ("gesture_direction", 20), ("gesture_text", 300))]
    limits += [
        ("history-turn-limit", {"prompt": "x", "history": [{"role": "user", "content": "x"}] * 25}),
        ("history-content-limit", {"prompt": "x", "history": [{"role": "user", "content": "x" * 6001}]}),
        ("history-total-limit", {"prompt": "x", "history": [{"role": "user", "content": "x" * 5334}] * 3}),
        ("body-limit", {"prompt": "x", "padding": "x" * 32768}),
    ]
    for name, payload, expected in [(n, p, "invalid_json") for n, p in invalid] + [(n, p, "input_too_long") for n, p in limits]:
        record, _ = e.request("input-" + name, "/api/llm-answer", payload=payload)
        e.check(record, "A5-input", f"{name} → 400 {expected}", record["response"]["status_code"] == 400
                and json_object(record).get("error") == expected, group="input_regression")


def turn_history(first):
    data = json_object(first)
    return [{"role": "user", "content": data.get("user_content", "")},
            {"role": "assistant", "content": json.dumps({k: data.get(k) for k in ("tool", "args", "message")}, ensure_ascii=False)}]


def controlled_history(question, tool="ask", args=None):
    return [{"role": "user", "content": question},
            {"role": "assistant", "content": json.dumps({"tool": tool, "args": args or {}, "message": "통제 history"}, ensure_ascii=False)}]


def run_models(e):
    image = SAMPLE_JPG.read_bytes()
    width, height = jpeg_size(image)
    metadata = {"sample_path": str(SAMPLE_JPG), "sha256": hashlib.sha256(image).hexdigest(),
                "width": width, "height": height, "origin": "provided sample.jpg; not live webcam"}
    (e.output / "sample.jpg").write_bytes(image)
    record, _ = e.request("A3-sample", "/api/yolo-detect", body=image, input_kind="provided_sample_image", metadata=metadata)
    objects = json_object(record).get("objects")

    def valid_object(obj):
        if not isinstance(obj, dict) or not isinstance(obj.get("label"), str) or not obj["label"]:
            return False
        box = obj.get("box")
        return (numeric(obj.get("confidence")) and 0 <= obj["confidence"] <= 1
                and isinstance(box, list) and len(box) == 4 and all(numeric(x) for x in box)
                and 0 <= box[0] <= box[2] <= width and 0 <= box[1] <= box[3] <= height)

    e.check(record, "A3", "objects: label · confidence · box(원본 픽셀 좌표)", record["response"]["status_code"] == 200
            and isinstance(objects, list) and all(valid_object(obj) for obj in objects), category="format")
    counts = dict(collections.Counter(obj["label"] for obj in objects if isinstance(obj, dict) and isinstance(obj.get("label"), str))) if isinstance(objects, list) else None
    e.observe_quality(record, "실제 sample.jpg YOLO 검출 결과", detected_counts=counts, ground_truth=None,
                      note="검출 빈도이며 정답 레이블이 아니다. 통제 fixture person 3개와 같아야 한다고 채점하지 않는다.")
    record, _ = e.request("A4-sample", "/api/vlm-describe", body=image, input_kind="provided_sample_image", metadata=metadata)
    description = json_object(record).get("description")
    e.check(record, "A4", "description은 2~3문장과 장애물 상태", record["response"]["status_code"] == 200
            and a4_description_valid(description), category="format")
    e.observe_quality(record, "실제 sample.jpg VLM 설명", description=description, explicit_people_mentions=people_mentions(description),
                      note="명시된 인원수가 없으면 null(불명)이다. 0명 또는 1명으로 추정하지 않는다.")

    for key, item, title, prompt, gesture, tool, args in BASE_CASES:
        record = e.llm(key, prompt, gesture)
        e.questions[key] = record
        e.check(record, item, title + ": " + prompt, record["response"]["status_code"] == 200
                and expected_match(json_object(record), tool, args), category="behavior")
        e.shape(record)
        e.diagnostics(record)
    first = e.llm("R5-first", "저쪽으로 2칸 가")
    e.check(first, "R5", "1턴 저쪽으로 2칸 가 → ask", json_object(first).get("tool") == "ask", category="behavior")
    history = turn_history(first)
    second = e.llm("R5-second", "왼쪽", history=history)
    e.check(second, "R5", "2턴 왼쪽 → move(left, 2)", expected_match(json_object(second), "move", {"direction": "left", "steps": 2}), category="behavior")
    e.observe_quality(second, "실제 모델의 ask 후 방향 응답 분기", parsed_tool=second.get("parsed", {}).get("tool") if isinstance(second.get("parsed"), dict) else None,
                      parsed_describe_branch_observed=isinstance(second.get("parsed"), dict) and second["parsed"].get("tool") == "describe",
                      note="모델이 describe를 고르는지 강제하지 않는다. 미관측 분기의 보장은 별도 단위 테스트로 확인한다.")

    for key, prompt, gesture, tool, args in EIGHT_CASES:
        if key not in e.questions:
            e.questions[key] = e.llm(key, prompt, gesture)
            e.shape(e.questions[key], group="eight_format")
            e.diagnostics(e.questions[key])
        record = e.questions[key]
        record["eight_question"] = {"expected_tool": tool, "expected_args": args,
                                   "before_rules": eight_match(record.get("parsed"), tool, args),
                                   "after_rules": eight_match(json_object(record), tool, args)}
        e.check(record, "Q" + key[1:], "강의 8문항 코드 적용 후 선택", record["eight_question"]["after_rules"], group="eight_questions", category="behavior")
    answer = json_object(e.questions["q2"]).get("message")
    e.observe_quality(e.questions["q2"], "통제 인원수 충돌 질문의 답변 내용", expected_yolo_people=3, supplied_vlm_people=2,
                      message=answer, explicit_people_mentions=people_mentions(answer),
                      note="이 기록은 내용 검토용이다. describe 선택 정답과 사람 수 답변의 사실성은 서로 다른 평가다.")

    regressions = [
        ("ask-polite-direction", "오른쪽이요", "unknown", history, "move", {"direction": "right", "steps": 2}, {}),
        ("ask-polite-direction-particle", "오른쪽으로요", "unknown", history, "move", {"direction": "right", "steps": 2}, {}),
        ("visible-object-move-needs-direction", "보이는 버스 쪽으로 2칸 가", "unknown", [], "ask", {"steps": 2}, {}),
        ("stopline-is-not-cancel", "정지선 쪽으로 오른쪽 2칸 가", "unknown", [], "move", {"direction": "right", "steps": 2}, {}),
        ("move-and-show", "오른쪽으로 2칸 가 보여줘", "unknown", [], "move", {"direction": "right", "steps": 2}, {}),
        ("top-boundary-request", "위로 10칸 가", "unknown", [], "move", {"direction": "up", "steps": 10}, {}),
        ("direction-short-up", "위 2칸 가", "unknown", [], "move", {"direction": "up", "steps": 2}, {}),
        ("direction-location", "위치로 2칸 가", "unknown", [], "ask", {"steps": 2}, {}),
        ("direction-danger", "위험한 쪽으로 2칸 가", "unknown", [], "ask", {"steps": 2}, {}),
        ("priority-current-history-hand", "오른쪽으로 3칸 가", "down", controlled_history("왼쪽으로 5칸 가", args={"steps": 5}),
         "move", {"direction": "right", "steps": 3}, {}),
        ("priority-history-hand", "이쪽으로 2칸 이동해", "right", controlled_history("왼쪽으로 5칸 가", args={"steps": 5}),
         "move", {"direction": "left", "steps": 2}, {}),
        ("priority-hand-fallback", "이쪽으로 2칸 이동해", "down", [], "move", {"direction": "down", "steps": 2}, {}),
        ("no-hand", "저쪽으로 2칸 가", "unknown", [], "ask", {"steps": 2}, {"gesture_text": "손 없음"}),
        ("perception-not-direction", "저쪽으로 2칸 가", "unknown", [], "ask", {"steps": 2},
         {"vlm_description": "오른쪽에 두 명의 사람이 서 있습니다, 장애물 없음."}),
        ("ask-current-steps-win", "왼쪽 4칸", "unknown", history, "move", {"direction": "left", "steps": 4}, {}),
        ("ask-then-describe", "앞에 뭐가 있어?", "right", history, "describe", {}, {}),
        ("ask-then-cancel", "취소", "right", history, "describe", {}, {}),
        ("completed-move-clears-steps", "아래로 가", "unknown", history + turn_history(second), "move", {"direction": "down", "steps": 1}, {}),
        ("only-last-user-direction", "저쪽으로 2칸 가", "unknown",
         controlled_history("왼쪽으로 5칸 가", "move", {"direction": "left", "steps": 5}) + controlled_history("앞에 뭐가 있어?", "describe"),
         "ask", {"steps": 2}, {}),
    ]
    for key, prompt, gesture, prior, tool, args, overrides in regressions:
        record = e.llm(key, prompt, gesture, prior, **overrides)
        e.check(record, "R-regression", key, record["response"]["status_code"] == 200 and expected_match(json_object(record), tool, args),
                group="rule_regression", category="behavior", detail={"expected": {"tool": tool, "args": args}, "actual": record["final"]})
        e.shape(record, group="regression_format")
        e.diagnostics(record)
    record = e.llm("quality-unknown-vlm-count", "사람이 몇 명이야? 출처 차이도 알려줘.",
                   vlm_description="버스 앞에 남성이 서 있습니다, 장애물 없음.")
    e.shape(record, group="quality_format")
    e.diagnostics(record)
    comparison = json_object(record).get("source_comparison")
    e.check(record, "count-unknown", "VLM 단수 명사만 있으면 명시적 개수 불명",
            isinstance(comparison, dict) and comparison.get("vlm_people") is None and comparison.get("conflict") is False,
            group="source_regression")
    e.observe_quality(record, "VLM 인원수 불명인 통제 입력", supplied_yolo_people=3, supplied_vlm_people=None,
                      message=json_object(record).get("message"), source_comparison=comparison,
                      explicit_people_mentions=people_mentions(json_object(record).get("message")))


def summarize(e):
    groups = {}
    for check in e.checks:
        group = groups.setdefault(check["group"], {"passed": 0, "total": 0})
        group["total"] += 1
        group["passed"] += int(check["passed"])
    eight_rows = [{"id": key, "prompt": prompt, "expected_tool": tool, "expected_args": args,
                   **e.questions[key].get("eight_question", {})}
                  for key, prompt, _, tool, args in EIGHT_CASES if key in e.questions]
    baseline = groups.get("baseline43", {"passed": 0, "total": 0})
    expected_count = 9 if e.quick else 43
    summary = {"started_at": e.started, "ended_at": now(), "url": e.url, "quick": e.quick,
               "groups": groups, "baseline_expected_checks": expected_count,
               "baseline_check_count_valid": baseline["total"] == expected_count,
               "passed": sum(c["passed"] for c in e.checks), "total": len(e.checks),
               "eight_questions": {"measured": len(eight_rows), "before_rules_correct": sum(r.get("before_rules", False) for r in eight_rows),
                                   "after_rules_correct": sum(r.get("after_rules", False) for r in eight_rows), "rows": eight_rows,
                                   "method": "동일 응답의 서버 parsed(파서 적용 후/규칙 전)와 final(규칙 후) 비교. 별도 모델 실행의 전후 비교가 아니다. ask의 steps 유무는 선택 정확도에서 동등하다."},
               "quality_observation_count": len(e.quality),
               "limitations": ["실제 HTTP/모델 응답의 관측치다. 모델 원문을 특정 도구로 강제하지 않는다.",
                               "잘린 JSON/모르는 도구/describe 강제 분기는 단위 테스트에서 검증한다.",
                               "A3/A4는 제공 sample.jpg, A5는 별도 통제 Text를 사용한다. 실제 손/웹캠 시연이 아니다.",
                               "인원수 내용 품질 관찰은 API 형식/행동 PASS 점수에 합산하지 않는다."]}
    summary["all_passed"] = summary["passed"] == summary["total"] and summary["baseline_check_count_valid"]
    e.log("\n" + "=" * 68)
    for name, value in groups.items():
        e.log(f"{name}: {value['passed']}/{value['total']} PASS")
    e.log(f"원본 검사 수: {baseline['total']}/{expected_count}")
    if eight_rows:
        e.log(f"강의 8문항: 규칙 전 {summary['eight_questions']['before_rules_correct']}/8 → 규칙 후 {summary['eight_questions']['after_rules_correct']}/8")
    e.log(f"전체 형식/행동/입력 검사 {summary['passed']}/{summary['total']} PASS; 내용 품질 관찰 {len(e.quality)}건(점수 제외)")
    e.log("증거: " + str(e.output))
    write_json(e.output / "summary.json", summary)
    e.save(summary=summary)
    return summary["all_passed"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8034", help="실행 중인 서버 주소")
    parser.add_argument("--output", type=Path, required=True, help="존재하지 않는 새 증거 디렉터리")
    parser.add_argument("--quick", action="store_true", help="모델 없이 원본 9개 + 입력 오류 회귀만")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"기존 출력은 덮어쓰지 않습니다. 새 --output 경로를 지정하세요: {output}")
    evidence = Evidence(output, args.url, args.quick)
    try:
        evidence.log(f"Session03 실제 HTTP 검증 / {evidence.started} / {args.url}")
        evidence.log("A5 통제 Text: YOLO person 3개, bus 1개 / VLM 두 명. 실제 A3/A4 결과와 별도.")
        run_quick(evidence)
        # 서버 부재 시 불필요한 수십 회 재시도 없이 이미 모은 실패 증거를 남긴다.
        if all(r["response"]["status_code"] is None for r in evidence.records):
            raise ConnectionError("서버에 연결할 수 없습니다. 서버 실행 여부와 --url을 확인하세요.")
        run_input_regressions(evidence)
        if not args.quick:
            run_models(evidence)
        return 0 if summarize(evidence) else 1
    except Exception as error:
        message = f"{type(error).__name__}: {error}"
        evidence.log("FATAL: " + message)
        evidence.save(fatal=message)
        write_json(output / "summary.json", {"all_passed": False, "fatal_error": message,
                                            "checks_completed": len(evidence.checks)})
        return 2
    finally:
        evidence.log_file.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
