import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
from PIL import ImageDraw

from .config import Settings
from .imaging import decode_image
from .models import DEFAULT_PROMPT, ModelService, summarize
from .records import RunRecord, fingerprint

PROMPTS = [
    ('free', '이 이미지를 설명해줘.'),
    ('korean_concise', DEFAULT_PROMPT),
    ('counting', '보이는 물체를 개수와 함께 나열해줘.'),
    ('obstacle', '장애물이 있는지만 한국어로 짧게 답해줘.'),
]


def memory_mb():
    return psutil.Process().memory_info().rss / 1024**2


def annotate(image, detections, destination):
    result = image.copy()
    draw = ImageDraw.Draw(result)
    for detection in detections:
        box = detection['box']
        draw.rectangle(box, outline='#00ff80', width=3)
        draw.text((max(0, box[0]), max(0, box[1] - 16)),
                  f"{detection['label']} {detection['confidence']:.2f}", fill='black',
                  stroke_width=1, stroke_fill='white')
    result.save(destination, quality=92)


def benchmark_yolo(settings: Settings, image_path: Path, runs: int = 10) -> Path:
    if runs <= 0:
        raise ValueError('runs는 양수여야 합니다.')
    image = decode_image(Path(image_path).read_bytes())
    service = ModelService(settings)
    parameters = {'image': fingerprint(image_path), 'weights': fingerprint(settings.yolo_path),
                  'runs': runs, 'conf': settings.yolo_conf, 'imgsz': settings.yolo_imgsz,
                  'device': settings.device, 'threads': settings.threads}
    try:
        with RunRecord('yolo', parameters, settings.output_root) as record:
            before = memory_mb()
            service.yolo.get()
            start = time.perf_counter()
            service.detect(image)  # 평균에서 제외하는 첫 추론/워밍업
            cold_ms = (time.perf_counter() - start) * 1000
            durations = []
            for _ in range(runs):
                start = time.perf_counter()
                detections = service.detect(image)
                durations.append((time.perf_counter() - start) * 1000)
            mean = statistics.mean(durations)
            row = {'model': settings.yolo_path.name, 'device': service.status()['device'],
                   'threads': settings.threads, 'runs': runs, 'conf': settings.yolo_conf,
                   'imgsz': settings.yolo_imgsz, 'load_ms': round(service.yolo.load_ms, 2),
                   'first_infer_ms': round(cold_ms, 2), 'infer_ms_avg': round(mean, 2),
                   'infer_ms_min': round(min(durations), 2), 'infer_ms_max': round(max(durations), 2),
                   'fps': round(1000 / mean, 2), 'mem_delta_mb': round(memory_mb() - before, 2),
                   'detected': len(detections), 'summary': summarize(detections)}
            record.csv('measurement.csv', [row])
            record.json('timings.json', {'warmup_excluded': True, 'inference_ms': durations})
            sweeps = []
            for conf in [0.10, 0.25, 0.60]:
                start = time.perf_counter()
                detections = service.detect(image, conf)
                elapsed = (time.perf_counter() - start) * 1000
                sweeps.append({'conf': conf, 'detected': len(detections),
                               'summary': summarize(detections), 'elapsed_ms': round(elapsed, 2),
                               'detections': detections})
                annotate(image, detections, record.path / f'detections-conf-{conf:.2f}.jpg')
            record.json('detections.json', sweeps)
            record.csv('conf_sweep.csv', [{k: v for k, v in item.items() if k != 'detections'} for item in sweeps])
            print(json.dumps(row, ensure_ascii=False), flush=True)
            return record.path
    finally:
        image.close()
        service.close()


def compare_prompts(settings: Settings, image_path: Path, limit: int = 4, repeat: int = 1) -> Path:
    if not 1 <= limit <= len(PROMPTS) or repeat < 1:
        raise ValueError('limit은 1~4, repeat는 양수여야 합니다.')
    image = decode_image(Path(image_path).read_bytes())
    service = ModelService(settings)
    parameters = {'image': fingerprint(image_path), 'prompts': PROMPTS[:limit],
                  'repeat': repeat, 'max_tokens': settings.vlm_max_tokens,
                  'max_side': settings.vlm_max_side, 'temperature': 0.0, 'seed': 42,
                  'threads': settings.threads, 'context': settings.vlm_context,
                  'model': str(settings.vlm_path), 'mmproj': str(settings.mmproj_path)}
    try:
        with RunRecord('vlm', parameters, settings.output_root) as record:
            before = memory_mb()
            service.vlm.get()
            record.json('model_load.json', {'load_ms': service.vlm.load_ms,
                                           'memory_delta_mb': memory_mb() - before})
            rows = []
            for label, prompt in PROMPTS[:limit]:
                for repetition in range(1, repeat + 1):
                    print(f'VLM {label} {repetition}/{repeat} 실행 중...', flush=True)
                    start = time.perf_counter()
                    text = service.describe(image, prompt)
                    elapsed = (time.perf_counter() - start) * 1000
                    rows.append({'label': label, 'repeat': repetition, 'prompt': prompt,
                                 'description': text, 'characters': len(text),
                                 'contains_korean': any('\uac00' <= c <= '\ud7a3' for c in text),
                                 'elapsed_ms': round(elapsed, 2)})
                    # 오래 걸리는 비교 도중에도 이미 끝난 원문을 보존한다.
                    record.csv('prompt_compare.csv', rows)
                    record.json('responses.json', rows)
                    print(f'{elapsed / 1000:.2f}s: {text}', flush=True)
            record.json('repeatability.json', {
                label: {'runs': repeat, 'identical': len({r['description'] for r in rows if r['label'] == label}) == 1,
                        'verified': repeat > 1} for label, _ in PROMPTS[:limit]})
            return record.path
    finally:
        image.close()
        service.close()


def benchmark_api(settings: Settings, image_path: Path, url: str, repeats: int = 1,
                  timeout: float = 600) -> Path:
    import httpx
    if repeats <= 0 or timeout <= 0:
        raise ValueError('repeats와 timeout은 양수여야 합니다.')
    body = Path(image_path).read_bytes()
    decode_image(body).close()
    parameters = {'image': fingerprint(image_path), 'url': url, 'repeats': repeats,
                  'timeout_s': timeout, 'warmup': 'both endpoints once before sequential/parallel'}
    with RunRecord('api-benchmark', parameters, settings.output_root) as record:
        responses = []
        with httpx.Client(base_url=url.rstrip('/'), timeout=timeout, trust_env=False) as client:
            health = client.get('/api/health')
            health.raise_for_status()
            record.json('health_before.json', health.json())

            def request(kind):
                response = client.post('/api/' + kind, content=body, headers={'Content-Type': 'image/jpeg'})
                response.raise_for_status()
                return response.json()

            print('API 워밍업: YOLO / VLM 최초 호출 중...', flush=True)
            for endpoint in ['yolo-detect', 'vlm-describe']:
                result = request(endpoint)
                responses.append({'mode': 'warmup', 'endpoint': endpoint, 'response': result})
                record.json('responses.json', responses)
            rows = []
            for repetition in range(1, repeats + 1):
                for mode in ['sequential', 'parallel']:
                    print(f'API {mode} {repetition}/{repeats} 측정 중...', flush=True)
                    start = time.perf_counter()
                    if mode == 'sequential':
                        yolo, vlm = request('yolo-detect'), request('vlm-describe')
                    else:
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            a = pool.submit(request, 'yolo-detect')
                            b = pool.submit(request, 'vlm-describe')
                            yolo, vlm = a.result(), b.result()
                    row = {'mode': mode, 'repeat': repetition,
                           'total_ms': round((time.perf_counter() - start) * 1000, 2),
                           'yolo_ms': yolo['elapsed_ms'], 'vlm_ms': vlm['elapsed_ms']}
                    rows.append(row)
                    responses.append({'mode': mode, 'repeat': repetition, 'yolo': yolo, 'vlm': vlm})
                    record.csv('api_timings.csv', rows)
                    record.json('responses.json', responses)
                    print(row, flush=True)
            record.json('health_after.json', client.get('/api/health').json())
        return record.path
