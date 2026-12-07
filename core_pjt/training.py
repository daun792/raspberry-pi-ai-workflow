from pathlib import Path
import time

from .config import Settings, resolve_device
from .dataset import inspect_dataset, write_training_yaml
from .records import RunRecord, fingerprint


def train(settings: Settings, data_path: Path, epochs: int = 10, imgsz: int = 320,
          batch: int = 8, patience: int = 10, seed: int = 42) -> Path:
    if min(epochs, imgsz, batch, patience) <= 0:
        raise ValueError('epochs, imgsz, batch, patience는 양수여야 합니다.')
    report = inspect_dataset(data_path)
    if not report['valid']:
        raise ValueError('데이터셋 검증 실패: ' + '; '.join(report['errors']))
    settings.prepare_runtime()
    import torch
    from ultralytics import YOLO
    torch.set_num_threads(settings.threads)
    device = resolve_device(settings.device)
    parameters = {'data': str(Path(data_path).resolve()), 'dataset_fingerprint': report['fingerprint'],
                  'pretrained': fingerprint(settings.yolo_path), 'epochs': epochs, 'imgsz': imgsz,
                  'batch': batch, 'patience': patience, 'device': device, 'seed': seed,
                  'workers': 0, 'threads': settings.threads}
    with RunRecord('train', parameters, settings.output_root) as record:
        record.json('dataset_report.json', report)
        validated_data = write_training_yaml(report, record.path / 'validated-data.yaml')
        model = YOLO(str(settings.yolo_path))
        start = time.perf_counter()
        model.train(data=str(validated_data), epochs=epochs, imgsz=imgsz,
                    batch=batch, patience=patience, device=device,
                    project=str(record.path), name='training', exist_ok=False,
                    seed=seed, deterministic=True, workers=0, plots=False,
                    verbose=False, amp=device != 'cpu')
        best = record.path / 'training' / 'weights' / 'best.pt'
        if not best.is_file():
            raise RuntimeError('학습 종료 후 best.pt를 찾지 못했습니다.')
        record.json('training.json', {'elapsed_s': time.perf_counter() - start,
                                     'best': fingerprint(best)})
        print(f'best.pt: {best}', flush=True)
        return record.path


def latest_best(output_root: Path) -> Path:
    candidates = sorted((Path(output_root) / 'train').glob('*/training/weights/best.pt'),
                        key=lambda path: path.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError('파인튜닝 결과가 없습니다. 먼저 train을 실행하세요.')
    return candidates[0]
