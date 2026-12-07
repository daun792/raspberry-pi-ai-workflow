"""F203/F204: 제공 대시보드와 2회차 HTTP 계약."""
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from . import device_client
from .dashboard import ContextInputError, DashboardService
from .imaging import ImageInputError, decode_image
from .integration import build_user_content, compare_sources, parse_llm_output
from .perception import check_vlm, normalize_vlm, summarize_objects, vlm_format_ok
from .server import IMAGE_REQUEST

logger = logging.getLogger(__name__)


class MediaPipeStaticFiles(StaticFiles):
    """Serve JavaScript modules correctly even on Windows systems with bad MIME mappings."""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        if str(full_path).lower().endswith('.mjs'):
            # Always return a fresh representation: a 304 could retain a
            # previously cached text/plain MIME value in the browser.
            return FileResponse(full_path, status_code=status_code, stat_result=stat_result,
                                media_type='text/javascript', headers={'Cache-Control': 'no-store'})
        return super().file_response(full_path, stat_result, scope, status_code)


def create_app(settings=None, service=None, *, index_name='index.html', llm_handler=None):
    settings = settings or Settings.from_env()
    backend = service if service is not None else DashboardService(settings)

    @asynccontextmanager
    async def lifespan(app):
        yield
        await run_in_threadpool(backend.close)

    app = FastAPI(title='AI 코어 프로젝트 2회차 - 멀티모달 대시보드', version='0.2.0', lifespan=lifespan)
    app.state.models = backend

    @app.get('/')
    async def index():
        return FileResponse(Path(__file__).parent / 'web' / index_name)

    @app.get('/favicon.ico')
    async def favicon():
        return Response(status_code=204)

    @app.get('/mediapipe/gesture_recognizer.task')
    async def gesture_model():
        if not settings.gesture_path.is_file():
            return JSONResponse({'error': 'gesture_model_missing'}, status_code=404)
        return FileResponse(settings.gesture_path)

    app.mount('/mediapipe', MediaPipeStaticFiles(directory=settings.web_assets_path, check_dir=False), name='mediapipe')

    @app.get('/api/health')
    async def health():
        return backend.status()

    async def read_limited(request, maximum):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > maximum:
                raise ValueError('input_too_large')
            body.extend(chunk)
        return bytes(body)

    @app.get('/api/camera-stream')
    async def camera_stream(ip: str = ''):
        try:
            device_client.validate_host(ip)
            upstream = await run_in_threadpool(device_client.open_camera, ip)
        except ValueError:
            return JSONResponse({'error': 'invalid_request'}, status_code=400)
        except device_client.DeviceError:
            return JSONResponse({'error': 'camera_unreachable', 'ip': ip}, status_code=502)

        async def relay():
            try:
                read = getattr(upstream, 'read1', upstream.read)
                while True:
                    block = await run_in_threadpool(read, 16384)
                    if not block:
                        break
                    yield block
            except (OSError, device_client.DeviceError):
                logger.warning('device camera stream disconnected')
            finally:
                await run_in_threadpool(upstream.close)

        content_type = upstream.headers.get('Content-Type', 'multipart/x-mixed-replace; boundary=FRAME')
        return StreamingResponse(relay(), headers={'Content-Type': content_type})

    async def relay_signal(request, mapping, path, key):
        import json
        try:
            data = json.loads(await read_limited(request, 4096))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return JSONResponse({'error': 'invalid_json'}, status_code=400)
        if not isinstance(data, dict) or not isinstance(data.get('direction'), str):
            return JSONResponse({'error': 'invalid_request'}, status_code=400)
        ip = data.get('ip')
        value = mapping.get(data['direction'].strip().lower())
        try:
            device_client.validate_host(ip)
            if value is None:
                raise ValueError('invalid_request')
        except ValueError:
            return JSONResponse({'error': 'invalid_request'}, status_code=400)
        try:
            await run_in_threadpool(device_client.signal, ip, path, {key: value})
        except device_client.DeviceError:
            return JSONResponse({'error': 'device_unreachable', 'ip': ip}, status_code=502)
        return {'ok': True}

    @app.post('/api/robot-signal')
    async def robot_signal(request: Request):
        return await relay_signal(request, {'right': 17, 'left': 27}, '/gpio-blink', 'pin')

    @app.post('/api/oled-display')
    async def oled_display(request: Request):
        return await relay_signal(request, {'right': 'RIGHT', 'left': 'LEFT', 'up': 'UP', 'down': 'DOWN'},
                                  '/oled-display', 'text')

    @app.get('/api/voice-poll')
    async def voice_poll(ip: str = ''):
        try:
            device_client.validate_host(ip)
            return await run_in_threadpool(device_client.voice_poll, ip)
        except ValueError:
            return JSONResponse({'error': 'invalid_request'}, status_code=400)
        except device_client.DeviceError as exc:
            error = 'invalid_device_response' if str(exc) == 'invalid_device_response' else 'device_unreachable'
            return JSONResponse({'error': error, 'ip': ip}, status_code=502)

    @app.get('/api/voice-events')
    async def voice_events(request: Request, ip: str = '', after: str = '', session_id: str = ''):
        try:
            if any(len(request.query_params.getlist(key)) != 1 for key in ('ip', 'after', 'session_id')):
                raise ValueError('invalid_request')
            device_client.validate_host(ip)
            cursor = device_client.validate_voice_event_cursor(after, session_id)
            return await run_in_threadpool(device_client.voice_events, ip, cursor, session_id)
        except ValueError:
            return JSONResponse({'error': 'invalid_request'}, status_code=400)
        except device_client.DeviceEventsUnsupported:
            return JSONResponse({'error': 'unsupported'}, status_code=404)
        except device_client.DeviceError as exc:
            error = 'invalid_device_response' if str(exc) == 'invalid_device_response' else 'device_unreachable'
            return JSONResponse({'error': error, 'ip': ip}, status_code=502)

    async def image_request(request, kind):
        try:
            body = await read_limited(request, settings.max_image_bytes)
            if not body:
                return JSONResponse({'error': 'empty_image'}, status_code=400)
            image = await run_in_threadpool(decode_image, body, settings.max_image_pixels)
        except (ImageInputError, ValueError):
            return JSONResponse({'error': 'invalid_image'}, status_code=400)
        start = time.perf_counter()
        logger.info('%s start %dx%d', kind, image.width, image.height)
        try:
            if kind == 'yolo':
                objects = await run_in_threadpool(backend.detect, image)
                result = {'objects': objects, 'summary': summarize_objects(objects)}
            else:
                for attempt in range(2):
                    raw = await run_in_threadpool(backend.describe, image)
                    description = normalize_vlm(raw)
                    checks = check_vlm(description)
                    if vlm_format_ok(checks):
                        break
                    logger.warning('VLM response failed format checks (attempt %d/2)', attempt + 1)
                else:
                    raise ValueError('VLM output did not meet description format')
                result = {'description': description, 'raw_description': raw,
                          'checks': checks, 'format_ok': True}
        except Exception:
            logger.exception('%s inference failed', kind)
            return JSONResponse({'error': f'{kind}_failed'}, status_code=500)
        finally:
            image.close()
        result['elapsed_ms'] = round((time.perf_counter()-start)*1000, 2)
        logger.info('%s done %.2f ms', kind, result['elapsed_ms'])
        return result

    @app.post('/api/yolo-detect', openapi_extra=IMAGE_REQUEST)
    async def yolo(request: Request):
        return await image_request(request, 'yolo')

    @app.post('/api/vlm-describe', openapi_extra=IMAGE_REQUEST)
    async def vlm(request: Request):
        return await image_request(request, 'vlm')

    @app.post('/api/gesture-capture', openapi_extra=IMAGE_REQUEST)
    async def capture_hand(request: Request):
        import hashlib
        import json
        import uuid
        from datetime import datetime, timedelta, timezone
        try:
            body = await read_limited(request, settings.max_image_bytes)
            if not body:
                return JSONResponse({'error': 'empty_image'}, status_code=400)
            image = await run_in_threadpool(decode_image, body, settings.max_image_pixels)
        except (ImageInputError, ValueError):
            return JSONResponse({'error': 'invalid_image'}, status_code=400)
        try:
            result = await run_in_threadpool(backend.recognize_gesture, image, False)
            captured = datetime.now(timezone(timedelta(hours=9)))
            capture_id = captured.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
            relative = Path('artifacts')/'session02'/'hand-photos'/f'{capture_id}.jpg'
            target = settings.root/relative
            target.parent.mkdir(parents=True, exist_ok=True)
            result.update({'capture_id': capture_id, 'captured_at': captured.isoformat(),
                           'image_file': relative.as_posix(), 'image_sha256': hashlib.sha256(body).hexdigest(),
                           'origin': 'dashboard_capture', 'mirror_note': '입력 픽셀이 셀피 미리보기와 같이 반전되어 추가 mirror=False'})
            # 원본 바이트를 보존하고 별도 JSON에 결과를 기록한다. 기존 파일은 덮어쓰지 않는다.
            with target.open('xb') as stream:
                stream.write(body)
            target.with_suffix('.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            return result
        except Exception:
            logger.exception('gesture capture failed')
            return JSONResponse({'error': 'gesture_failed'}, status_code=500)
        finally:
            image.close()

    @app.post('/api/llm-answer')
    async def llm(request: Request):
        if llm_handler is not None:
            return await llm_handler(request)
        import json
        try:
            data = json.loads(await read_limited(request, 32_768))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return JSONResponse({'error': 'invalid_json'}, status_code=400)
        limits = {'prompt': 1000, 'yolo_summary': 1000, 'vlm_description': 1000,
                  'gesture_direction': 20, 'gesture_text': 300}
        if not isinstance(data, dict) or any(not isinstance(data.get(key, ''), str) for key in limits):
            return JSONResponse({'error': 'invalid_json'}, status_code=400)
        if any(len(data.get(key, '')) > limit for key, limit in limits.items()):
            return JSONResponse({'error': 'input_too_long'}, status_code=400)
        prompt = data.get('prompt', '').strip()
        if not prompt:
            return JSONResponse({'error': 'empty_prompt'}, status_code=400)
        yolo_text = data.get('yolo_summary', '')
        vlm_text = data.get('vlm_description', '')
        user_content = build_user_content(prompt, yolo_text, vlm_text,
                                          data.get('gesture_direction', 'unknown'), data.get('gesture_text', ''))
        start = time.perf_counter()
        logger.info('llm start\n%s', user_content)
        try:
            raw = await run_in_threadpool(backend.answer, user_content)
        except ContextInputError:
            return JSONResponse({'error': 'input_too_long'}, status_code=400)
        except Exception:
            logger.exception('llm inference failed')
            return JSONResponse({'error': 'llm_failed'}, status_code=500)
        parsed = parse_llm_output(raw)
        comparison = compare_sources(yolo_text, vlm_text)
        message = parsed['summary']
        if parsed['ok'] and comparison['conflict']:
            # 원문 인용은 코드가 그대로 붙여 LLM의 인용 변조를 막는다.
            message += f'\n개수 기준: {yolo_text}. VLM 원문: “{vlm_text}”'
        elapsed = round((time.perf_counter()-start)*1000, 2)
        logger.info('llm done %.2f ms parsed=%s', elapsed, parsed['ok'])
        return {'need_more_info': False, 'message': message, 'user_content': user_content,
                'parsed': parsed, 'source_comparison': comparison, 'raw_output': raw, 'elapsed_ms': elapsed}

    return app


app = create_app()
