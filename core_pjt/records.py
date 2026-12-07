"""실행별 디렉터리: 성공/실패, 설정, 원시 결과를 함께 보관한다."""
import csv
import hashlib
import importlib.metadata
import json
import platform
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
PACKAGES = ['torch', 'torchvision', 'ultralytics', 'llama-cpp-python', 'fastapi',
            'uvicorn', 'pillow', 'httpx', 'psutil', 'pyyaml']


def now():
    return datetime.now(KST).isoformat(timespec='seconds')


def environment_snapshot():
    versions = {}
    for name in PACKAGES:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {'python': sys.version, 'executable': sys.executable,
            'platform': platform.platform(), 'packages': versions}


def fingerprint(path: Path):
    path = Path(path).resolve()
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}


class RunRecord:
    def __init__(self, command: str, parameters: dict, output_root: Path):
        run_id = datetime.now(KST).strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
        self.path = Path(output_root) / command / run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self.manifest = {'session': 1, 'command': command, 'run_id': run_id,
                         'started_at': now(), 'status': 'running', 'parameters': parameters,
                         'environment': environment_snapshot()}
        self.json('manifest.json', self.manifest)

    def json(self, filename: str, value):
        path = self.path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str,
                                        allow_nan=False) + '\n', encoding='utf-8')
        temporary.replace(path)

    def csv(self, filename: str, rows: list[dict]):
        if not rows:
            raise ValueError('CSV에 저장할 결과가 없습니다.')
        path = self.path / filename
        with path.open('w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.manifest.update(status='failed' if exc_type else 'completed', finished_at=now())
        if exc_type:
            self.manifest['error'] = f'{exc_type.__name__}: {exc}'
        self.json('manifest.json', self.manifest)
        return False
