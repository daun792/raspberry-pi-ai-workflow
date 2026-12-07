"""YOLO 형식 데이터셋 생성/검증. 합성 데모와 사용자 데이터를 덮어쓰지 않는다."""
import hashlib
import math
import random
from pathlib import Path

import yaml
from PIL import Image, ImageDraw

IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}


def build_demo(destination: Path, train_count: int = 40, val_count: int = 10, seed: int = 42) -> Path:
    if train_count <= 0 or val_count <= 0:
        raise ValueError('train/val 개수는 양수여야 합니다.')
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    rng = random.Random(seed)
    for split, count in [('train', train_count), ('val', val_count)]:
        (destination / 'images' / split).mkdir(parents=True)
        (destination / 'labels' / split).mkdir(parents=True)
        for i in range(count):
            image = Image.new('RGB', (320, 320), (rng.randint(200, 255),) * 3)
            draw = ImageDraw.Draw(image)
            rows = []
            for class_id in range(2):
                if rng.random() < 0.25:
                    continue
                w, h = rng.randint(50, 90), rng.randint(50, 90)
                x, y = rng.randint(5, 315 - w), rng.randint(5, 315 - h)
                if class_id == 0:
                    draw.rectangle((x, y, x + w, y + h), fill=(220, 60, 60))
                else:
                    draw.ellipse((x, y, x + w, y + h), fill=(50, 110, 220))
                rows.append(f'{class_id} {(x+w/2)/320:.6f} {(y+h/2)/320:.6f} {w/320:.6f} {h/320:.6f}')
            stem = f'img{i:03d}'
            image.save(destination / 'images' / split / f'{stem}.jpg', quality=90)
            (destination / 'labels' / split / f'{stem}.txt').write_text('\n'.join(rows), encoding='utf-8')
    data = {'path': destination.as_posix(), 'train': 'images/train', 'val': 'images/val',
            'names': {0: 'obstacle', 1: 'marker'}}
    path = destination / 'data.yaml'
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    (destination / 'provenance.txt').write_text(
        f'Synthetic shapes for pipeline practice only. seed={seed}, train={train_count}, val={val_count}.\n'
        'Not real camera images; accuracy does not establish deployment readiness.\n', encoding='utf-8')
    return path


def label_directory(image_directory: Path) -> Path:
    parts = list(image_directory.parts)
    candidates = [i for i, part in enumerate(parts) if part.lower() == 'images']
    if not candidates:
        raise ValueError('데이터셋 이미지 경로에는 images 디렉터리가 필요합니다.')
    parts[candidates[-1]] = 'labels'
    return Path(*parts)


def inspect_dataset(data_path: Path) -> dict:
    data_path = Path(data_path).resolve()
    report = {'valid': False, 'data': str(data_path), 'errors': [], 'warnings': [],
              'splits': {}, 'items': {}, 'directories': {}, 'names': {}, 'fingerprint': ''}
    errors, warnings = report['errors'], report['warnings']
    digest = hashlib.sha256()
    try:
        raw = data_path.read_bytes()
        config = yaml.safe_load(raw)
        if not isinstance(config, dict):
            raise ValueError('data.yaml은 매핑이어야 합니다.')
        raw_names = config.get('names')
        names = dict(enumerate(raw_names)) if isinstance(raw_names, list) else raw_names
        if not isinstance(names, dict) or not names:
            raise ValueError('names에 클래스 이름이 필요합니다.')
        names = {int(k): str(v) for k, v in names.items()}
        if sorted(names) != list(range(len(names))) or len(set(names.values())) != len(names):
            raise ValueError('names의 ID는 0부터 연속이고 이름은 중복되지 않아야 합니다.')
        if any(not value.strip() for value in names.values()):
            raise ValueError('빈 클래스 이름은 사용할 수 없습니다.')
        root = (data_path.parent / config.get('path', '.')).resolve()
    except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
        errors.append(f'{data_path}: {exc}')
        return report
    digest.update(raw)
    report.update(names=names, root=str(root))
    seen_hashes = {}
    for split in ['train', 'val']:
        info = {'images': 0, 'background_images': 0, 'classes': {name: 0 for name in names.values()}}
        report['splits'][split] = info
        items = report['items'][split] = []
        try:
            split_value = config[split]
            if not isinstance(split_value, str):
                raise ValueError('train/val은 images 하위 디렉터리 경로여야 합니다.')
            image_dir = (root / split_value).resolve()
            label_dir = label_directory(image_dir)
            report['directories'][split] = str(image_dir)
        except (KeyError, ValueError, TypeError) as exc:
            errors.append(f'{split}: {exc}')
            continue
        images = sorted(p for p in image_dir.rglob('*') if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)
        info['images'] = len(images)
        if not images:
            errors.append(f'{split}: 이미지가 없거나 디렉터리가 없습니다: {image_dir}')
        expected_labels = set()
        for image_path in images:
            label_path = label_dir / image_path.relative_to(image_dir).with_suffix('.txt')
            if label_path in expected_labels:
                errors.append(f'{image_path}: 확장자가 다른 중복 이미지 이름입니다.')
            expected_labels.add(label_path)
            try:
                image_bytes = image_path.read_bytes()
                with Image.open(image_path) as image:
                    width, height = image.size
                    if image.format == 'JPEG' and image_bytes[-2:] != b'\xff\xd9':
                        raise ValueError('JPEG 종료 마커(EOI)가 없습니다. 원본 자동 수정을 막기 위해 학습에서 제외합니다.')
                    image.load()
                image_hash = hashlib.sha256(image_bytes).hexdigest()
                if image_hash in seen_hashes and seen_hashes[image_hash] != split:
                    warnings.append(f'{image_path}: train/val에 동일한 이미지 바이트가 있습니다.')
                seen_hashes[image_hash] = split
                digest.update(str(image_path).encode('utf-8') + image_bytes)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                errors.append(f'{image_path}: 손상된 이미지: {exc}')
                continue
            if not label_path.is_file():
                errors.append(f'{image_path}: 라벨이 없습니다: {label_path}')
                continue
            try:
                label_bytes = label_path.read_bytes()
                lines = label_bytes.decode('utf-8-sig').splitlines()
            except (OSError, UnicodeError) as exc:
                errors.append(f'{label_path}: {exc}')
                continue
            digest.update(str(label_path).encode('utf-8') + label_bytes)
            objects = []
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                try:
                    parts = line.split()
                    if len(parts) != 5:
                        raise ValueError('필드는 class_id, x_center, y_center, width, height의 5개여야 합니다.')
                    class_id = int(parts[0])
                    x, y, w, h = [float(v) for v in parts[1:]]
                    if class_id not in names:
                        raise ValueError(f'클래스 ID 범위 오류: {class_id}')
                    if not all(math.isfinite(v) and 0 <= v <= 1 for v in [x, y, w, h]) or w <= 0 or h <= 0:
                        raise ValueError('좌표는 유한한 0~1 값이고 폭/높이는 0보다 커야 합니다.')
                    if x-w/2 < -1e-6 or y-h/2 < -1e-6 or x+w/2 > 1+1e-6 or y+h/2 > 1+1e-6:
                        raise ValueError('박스가 이미지 경계를 벗어납니다.')
                    objects.append({'class_id': class_id, 'label': names[class_id],
                                    'box': [(x-w/2)*width, (y-h/2)*height,
                                            (x+w/2)*width, (y+h/2)*height]})
                    info['classes'][names[class_id]] += 1
                except ValueError as exc:
                    errors.append(f'{label_path}:{number}: {exc}')
            if not any(line.strip() for line in lines):
                info['background_images'] += 1
            items.append({'image': str(image_path), 'label_file': str(label_path),
                          'width': width, 'height': height, 'objects': objects})
        for label in sorted(label_dir.rglob('*.txt')):
            if label not in expected_labels:
                errors.append(f'{label}: 짝 이미지가 없습니다.')
        for name, count in info['classes'].items():
            if count == 0:
                warnings.append(f'{split}: {name} 클래스의 박스가 없습니다.')
    report['fingerprint'] = digest.hexdigest()
    report['valid'] = not errors
    return report


def write_training_yaml(report: dict, destination: Path) -> Path:
    """Ultralytics도 검증기와 정확히 같은 데이터 경로를 사용하게 한다."""
    if not report['valid']:
        raise ValueError('검증에 통과한 데이터셋만 학습할 수 있습니다.')
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    config = {'path': Path(report['root']).as_posix(),
              'train': Path(report['directories']['train']).as_posix(),
              'val': Path(report['directories']['val']).as_posix(), 'names': report['names']}
    destination.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding='utf-8')
    return destination
