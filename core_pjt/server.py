"""1회차 PoC: raw 이미지 입력 -> 객체 요약/장면 설명 텍스트."""
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .config import Settings
from .imaging import ImageInputError, decode_image
from .models import ModelService, summarize

logger = logging.getLogger(__name__)
IMAGE_REQUEST = {'requestBody': {'required': True, 'content': {
    'image/jpeg': {'schema': {'type': 'string', 'format': 'binary'}},
    'image/png': {'schema': {'type': 'string', 'format': 'binary'}},
}}}


def create_app(settings: Settings | None = None, service=None) -> FastAPI:
    settings = settings or Settings.from_env()
    backend = service if service is not None else ModelService(settings)

    @asynccontextmanager
    async def lifespan(app):
        yield
        await run_in_threadpool(backend.close)

    app = FastAPI(title='AI 코어 프로젝트 1회차 - YOLO + VLM PoC', version='0.1.0', lifespan=lifespan)
    app.state.models = backend

    @app.get('/api/health')
    async def health():
        return backend.status()

    async def execute(request: Request, kind: str):
        try:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > settings.max_image_bytes:
                    raise ImageInputError(f'이미지는 {settings.max_image_bytes:,}바이트 이하여야 합니다.')
                body.extend(chunk)
            image = await run_in_threadpool(decode_image, bytes(body), settings.max_image_pixels)
        except ImageInputError as exc:
            return JSONResponse({'error': str(exc)}, status_code=400)
        start = time.perf_counter()
        try:
            if kind == 'yolo':
                output = {'summary': summarize(await run_in_threadpool(backend.detect, image))}
            else:
                output = {'description': await run_in_threadpool(backend.describe, image)}
        except (OSError, ImportError, RuntimeError, ValueError) as exc:
            logger.exception('%s 모델 실행 실패', kind)
            return JSONResponse({'error': f'{kind} 모델 실행 실패: {exc}'}, status_code=503)
        finally:
            image.close()
        output['elapsed_ms'] = round((time.perf_counter() - start) * 1000, 2)
        logger.info('%s %.2f ms', kind, output['elapsed_ms'])
        return output

    @app.post('/api/yolo-detect', openapi_extra=IMAGE_REQUEST)
    async def yolo_detect(request: Request):
        return await execute(request, 'yolo')

    @app.post('/api/vlm-describe', openapi_extra=IMAGE_REQUEST)
    async def vlm_describe(request: Request):
        return await execute(request, 'vlm')

    return app


app = create_app()
