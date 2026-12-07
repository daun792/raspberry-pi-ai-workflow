"""F201: 모델 원문을 보존하면서 LLM 입력 Text의 형식을 정리/검사한다."""
import re
from collections import Counter

SPEC_PROMPT = (
    '이 이미지를 한국어 2~3문장으로 설명해줘. 주요 물체의 색과 화면상 위치를 '
    '쓰되 보이지 않는 내용은 추측하지 마. 끝에 '
    "'장애물 있음' 또는 '장애물 없음'을 붙여줘. "
    '한자와 영어를 쓰지 말고 한글로만 써줘. '
    '형식 예: 화면 오른쪽에 파란 버스가 서 있다. 가운데에 사람이 있다, 장애물 없음.'
)
NOT_OBSTACLE = {'tie', 'handbag', 'backpack', 'umbrella', 'suitcase'}


def summarize_objects(items, min_conf=0.0, *, total=False, exclude=()):
    counts = Counter(item['label'] for item in items
                     if item.get('confidence', 1) >= min_conf and item['label'] not in exclude)
    summary = ', '.join(f'{label} {n}개' for label, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])))
    if total:
        return f'총 {sum(counts.values())}개 ({summary or "인식된 객체 없음"})'
    return summary or '인식된 객체 없음'


def normalize_vlm(text):
    # Keep the model's complete answer; never fabricate a sentence or discard
    # later scene details to make a response satisfy the format.
    return ' '.join(text.split()).lstrip(':. 。')


def check_vlm(text):
    hangul = len(re.findall(r'[가-힣]', text))
    letters = len(re.findall(r'[A-Za-z가-힣]', text)) or 1
    sentences = [x for x in re.split(r'[.!?。]+', text) if x.strip()]
    return {
        'korean': hangul / letters >= .8 and not bool(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', text)),
        # Preserve 2회차 diagnostic fields with their original meaning.
        'one_sentence': len(sentences) == 1,
        'max_40_chars': 0 < len(text) <= 40,
        'two_or_three_sentences': 2 <= len(sentences) <= 3,
        'obstacle_suffix': bool(re.search(r'장애물\s*(있음|없음)\s*[.!?。]?\s*$', text)),
    }


def vlm_format_ok(checks):
    """3회차 형식 판정; 이전 회차 진단값은 응답 호환용으로만 제공한다."""
    return all(checks.get(key) is True for key in ('korean', 'two_or_three_sentences', 'obstacle_suffix'))
