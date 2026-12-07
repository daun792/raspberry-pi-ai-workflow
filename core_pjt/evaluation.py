"""클래스 이름을 맞춘 AP와 운영 임계값의 P/R을 구분한다."""
import time
from dataclasses import replace
from pathlib import Path

from .config import Settings, confidence
from .dataset import inspect_dataset
from .imaging import decode_image
from .models import ModelService
from .records import RunRecord, fingerprint


def box_iou(a, b):
    intersection = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
    area_a = max(0, a[2]-a[0]) * max(0, a[3]-a[1])
    area_b = max(0, b[2]-b[0]) * max(0, b[3]-b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def match_predictions(predictions: list[dict], targets: list[dict], iou: float) -> list[bool]:
    """확신도가 높은 검출부터 같은 이름의 GT를 1회씩 매칭한다."""
    matched, used = [False] * len(predictions), set()
    for index in sorted(range(len(predictions)), key=lambda i: -predictions[i]['confidence']):
        prediction = predictions[index]
        candidates = [(box_iou(prediction['box'], target['box']), j) for j, target in enumerate(targets)
                      if j not in used and prediction['label'] == target['label']]
        if candidates:
            overlap, target_index = max(candidates)
            if overlap + 1e-9 >= iou:
                matched[index] = True
                used.add(target_index)
    return matched


def detection_metrics(predictions: list[list[dict]], targets: list[list[dict]],
                      conf: float = 0.001, operating_conf: float = 0.25) -> dict:
    confidence(conf)
    confidence(operating_conf)
    if len(predictions) != len(targets):
        raise ValueError('예측과 GT의 이미지 개수가 다릅니다.')
    labels = sorted({obj['label'] for image in targets for obj in image})
    label_ids = {label: i for i, label in enumerate(labels)}
    correct, scores, classes, target_classes = [], [], [], []
    tp = fp = fn = 0
    for predicted, truth in zip(predictions, targets):
        filtered = [p for p in predicted if p['confidence'] >= conf]
        matches = [match_predictions(filtered, truth, 0.5 + i * 0.05) for i in range(10)]
        correct.extend(list(row) for row in zip(*matches))
        scores.extend(p['confidence'] for p in filtered)
        classes.extend(label_ids.get(p['label'], len(labels)) for p in filtered)
        target_classes.extend(label_ids[t['label']] for t in truth)
        operating = [p for p in predicted if p['confidence'] >= operating_conf]
        operating_matches = match_predictions(operating, truth, 0.5)
        hits = sum(operating_matches)
        tp += hits
        fp += len(operating) - hits
        fn += len(truth) - hits
    result = {'conf': conf, 'mAP50': 0.0, 'mAP50_95': 0.0, 'precision': 0.0, 'recall': 0.0,
              'max_conf': max((p['confidence'] for image in predictions for p in image), default=0.0),
              'operating_conf': operating_conf, 'operating_precision': tp/(tp+fp) if tp+fp else 0.0,
              'operating_recall': tp/(tp+fn) if tp+fn else 0.0,
              'operating_tp': tp, 'operating_fp': fp, 'operating_fn': fn}
    if scores and target_classes:
        import numpy as np
        from ultralytics.utils.metrics import ap_per_class
        values = ap_per_class(np.array(correct, dtype=bool).reshape(-1, 10), np.array(scores),
                              np.array(classes), np.array(target_classes), plot=False,
                              names={i: name for name, i in label_ids.items()})
        result.update(precision=float(values[2].mean()), recall=float(values[3].mean()),
                      mAP50=float(values[5][:, 0].mean()), mAP50_95=float(values[5].mean()))
    return result


def evaluate_pair(settings: Settings, data_path: Path, after_path: Path, imgsz: int = 320,
                  thresholds: tuple[float, ...] = (0.001, 0.25)) -> Path:
    for value in thresholds:
        confidence(value)
    report = inspect_dataset(data_path)
    if not report['valid']:
        raise ValueError('데이터셋 검증 실패: ' + '; '.join(report['errors']))
    settings.prepare_runtime()
    items = report['items']['val']
    parameters = {'data': str(data_path), 'dataset_fingerprint': report['fingerprint'],
                  'before': fingerprint(settings.yolo_path), 'after': fingerprint(after_path),
                  'imgsz': imgsz, 'device': settings.device, 'thresholds': thresholds,
                  'prediction_floor': 0.001, 'operating_conf': 0.25,
                  'matching': 'class name + descending confidence greedy IoU; AP uses Ultralytics ap_per_class',
                  'precision_recall': 'best mean F1; operating_* uses fixed conf 0.25, micro totals, IoU 0.5'}
    with RunRecord('evaluate', parameters, settings.output_root) as record:
        record.json('dataset_report.json', report)
        rows = []
        for stage, weights in [('before', settings.yolo_path), ('after', after_path)]:
            service = ModelService(replace(settings, yolo_model=str(weights), yolo_imgsz=imgsz))
            predictions, durations = [], []
            try:
                warmup = decode_image(Path(items[0]['image']).read_bytes())
                service.detect(warmup, 0.001)
                warmup.close()
                for item in items:
                    image = decode_image(Path(item['image']).read_bytes())
                    start = time.perf_counter()
                    predictions.append(service.detect(image, 0.001))
                    durations.append((time.perf_counter() - start) * 1000)
                    image.close()
            finally:
                service.close()
            record.json(f'{stage}_predictions.json', predictions)
            truths = [item['objects'] for item in items]
            for threshold in thresholds:
                row = {'stage': stage, 'weights': Path(weights).name,
                       **detection_metrics(predictions, truths, threshold),
                       'infer_ms_avg': sum(durations)/len(durations)}
                rows.append(row)
                print({key: round(value, 4) if isinstance(value, float) else value for key, value in row.items()}, flush=True)
            record.csv('finetune_compare.csv', rows)
        record.json('metrics.json', rows)
        return record.path
