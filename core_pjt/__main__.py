r"""PowerShell: .\.venv\Scripts\python.exe -m core_pjt --help"""
import argparse
import importlib.util
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

from .config import Settings, confidence
from .records import PACKAGES, RunRecord, environment_snapshot


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('양수를 입력하세요.')
    return number


def nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError('0 또는 양수를 입력하세요.')
    return number


def parser():
    main = argparse.ArgumentParser(description='AI 코어 프로젝트 1회차: 추론 PoC / 측정 / 파인튜닝')
    commands = main.add_subparsers(dest='command', required=True)
    for name, help_text in [('check', '환경·가중치 확인'), ('yolo', '10회 성능 측정 + conf 3종 비교'),
                            ('vlm', '같은 이미지의 프롬프트별 출력 비교'), ('serve', 'FastAPI 서버 실행'),
                            ('api-benchmark', '워밍업 후 순차/병렬 HTTP 호출 비교'),
                            ('dataset', 'YOLO 데이터셋 생성 또는 검증'), ('train', '사전학습 가중치에서 파인튜닝'),
                            ('evaluate', '동일 val 셋에서 before/after 비교'),
                            ('dashboard', '2회차 YOLO/VLM/손 제스처/LLM 대시보드'),
                            ('workflow', '3회차 의도 판단/도구 호출/격자 시뮬레이터')]:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument('--device', choices=['cpu', 'auto', 'cuda', '0'])
        sub.add_argument('--threads', type=positive)
        if name in {'yolo', 'vlm', 'api-benchmark'}:
            sub.add_argument('--image', type=Path)
        if name in {'vlm', 'serve'}:
            sub.add_argument('--max-tokens', type=positive)
            sub.add_argument('--max-side', type=nonnegative, help='0=원본, 양수=VLM 입력의 최대 긴 변')
        if name == 'yolo':
            sub.add_argument('--runs', type=positive, default=10)
            sub.add_argument('--conf', type=confidence)
            sub.add_argument('--imgsz', type=positive)
        elif name == 'vlm':
            sub.add_argument('--limit', type=int, choices=range(1, 5), default=4)
            sub.add_argument('--repeat', type=positive, default=1)
        elif name in {'serve', 'dashboard', 'workflow'}:
            sub.add_argument('--host', default='127.0.0.1')
            sub.add_argument('--port', type=positive, default=8000)
        elif name == 'api-benchmark':
            sub.add_argument('--url', default='http://127.0.0.1:8000')
            sub.add_argument('--repeats', type=positive, default=1)
            sub.add_argument('--timeout', type=positive, default=600)
        elif name in {'dataset', 'train', 'evaluate'}:
            sub.add_argument('--data', type=Path)
            if name == 'dataset':
                sub.add_argument('--demo', action='store_true')
                sub.add_argument('--destination', type=Path)
            if name in {'train', 'evaluate'}:
                sub.add_argument('--imgsz', type=positive, default=320)
            if name == 'train':
                sub.add_argument('--epochs', type=positive, default=10)
                sub.add_argument('--batch', type=positive, default=8)
                sub.add_argument('--patience', type=positive, default=10)
            if name == 'evaluate':
                sub.add_argument('--after', type=Path, help='생략 시 가장 최근 train의 best.pt')
                sub.add_argument('--conf', type=confidence, nargs='+', default=[0.001, 0.25])
    return main


def check_environment(settings):
    snapshot = environment_snapshot()
    checks = {package: snapshot['packages'][package] is not None for package in PACKAGES}
    checks['python_3_12'] = sys.version_info[:2] == (3, 12)
    files = {}
    for name, path in [('yolo', settings.yolo_path), ('vlm', settings.vlm_path), ('mmproj', settings.mmproj_path)]:
        present = path.is_file() and path.stat().st_size > 0
        checks[name] = present
        files[name] = {'path': str(path), 'exists': present, 'bytes': path.stat().st_size if present else 0}
    if checks.get('torch'):
        import torch
        snapshot['cuda_available'] = torch.cuda.is_available()
        snapshot['torch_build'] = torch.__version__
    if importlib.util.find_spec('llama_cpp'):
        from llama_cpp.llama_chat_format import Qwen25VLChatHandler
        checks['qwen25vl_handler'] = Qwen25VLChatHandler is not None
    return {'ready': all(checks.values()), 'checks': checks, 'files': files, 'environment': snapshot}


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        overrides = {}
        for argument, field in [('device', 'device'), ('threads', 'threads'), ('conf', 'yolo_conf'),
                                ('imgsz', 'yolo_imgsz'), ('max_tokens', 'vlm_max_tokens'), ('max_side', 'vlm_max_side')]:
            value = getattr(args, argument, None)
            if value is not None and not (argument == 'conf' and args.command == 'evaluate'):
                overrides[field] = value
        settings = replace(settings, **overrides)
        image_path = getattr(args, 'image', None) or settings.sample_path
        data_path = getattr(args, 'data', None) or settings.dataset_path
        if args.command == 'check':
            report = check_environment(settings)
            with RunRecord('check', {}, settings.output_root) as record:
                record.json('environment.json', report)
                print(json.dumps(report, ensure_ascii=False, indent=2))
                if not report['ready']:
                    raise ValueError('환경 점검에 실패했습니다. false인 패키지와 가중치를 확인하세요.')
                result = record.path
        elif args.command == 'yolo':
            from .experiments import benchmark_yolo
            result = benchmark_yolo(settings, image_path, args.runs)
        elif args.command == 'vlm':
            from .experiments import compare_prompts
            result = compare_prompts(settings, image_path, args.limit, args.repeat)
        elif args.command == 'dataset':
            from .dataset import build_demo, inspect_dataset
            with RunRecord('dataset', {'data': str(data_path), 'demo': args.demo}, settings.output_root) as record:
                if args.demo:
                    if args.data:
                        raise ValueError('--demo에는 --data 대신 --destination 디렉터리를 지정하세요.')
                    data_path = build_demo(args.destination or settings.dataset_path.parent)
                report = inspect_dataset(data_path)
                record.json('dataset_report.json', report)
                print(json.dumps({key: value for key, value in report.items() if key != 'items'}, ensure_ascii=False, indent=2))
                if not report['valid']:
                    raise ValueError('데이터셋 검증 실패: ' + '; '.join(report['errors']))
                result = record.path
        elif args.command == 'train':
            from .training import train
            result = train(settings, data_path, args.epochs, args.imgsz, args.batch, args.patience)
        elif args.command == 'evaluate':
            from .evaluation import evaluate_pair
            from .training import latest_best
            result = evaluate_pair(settings, data_path, args.after or latest_best(settings.output_root),
                                   args.imgsz, tuple(args.conf))
        elif args.command == 'api-benchmark':
            from .experiments import benchmark_api
            result = benchmark_api(settings, image_path, args.url, args.repeats, args.timeout)
        elif args.command in {'dashboard', 'workflow'}:
            if args.port > 65535:
                raise ValueError('port는 1~65535 사이여야 합니다.')
            import uvicorn
            if args.command == 'workflow':
                from .workflow_server import create_app
            else:
                from .dashboard_server import create_app
            print(f'{args.command}: http://{args.host}:{args.port}', flush=True)
            uvicorn.run(create_app(settings), host=args.host, port=args.port)
            return 0
        elif args.command == 'serve':
            if args.port > 65535:
                raise ValueError('port는 1~65535 사이여야 합니다.')
            import uvicorn
            from .server import create_app
            with RunRecord('serve', {'host': args.host, 'port': args.port, 'device': settings.device,
                                     'max_tokens': settings.vlm_max_tokens,
                                     'max_side': settings.vlm_max_side}, settings.output_root) as record:
                print(f'API 문서: http://{args.host}:{args.port}/docs\n실행 기록: {record.path}', flush=True)
                uvicorn.run(create_app(settings), host=args.host, port=args.port)
                result = record.path
        print(f'실행 기록: {result}', flush=True)
        return 0
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f'실행 실패: {exc}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
    raise SystemExit(main())
