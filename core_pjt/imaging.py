import base64
import io

from PIL import Image, ImageOps, UnidentifiedImageError


class ImageInputError(ValueError):
    pass


def decode_image(body: bytes, max_pixels: int = 16_000_000) -> Image.Image:
    if not body:
        raise ImageInputError('이미지 본문이 비어 있습니다.')
    try:
        with Image.open(io.BytesIO(body)) as source:
            if source.width * source.height > max_pixels:
                raise ImageInputError(f'이미지는 {max_pixels:,}픽셀 이하여야 합니다.')
            source.load()
            return ImageOps.exif_transpose(source).convert('RGB')
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ImageInputError('이미지 파일이 아니거나 손상되었습니다.') from exc
    except ModuleNotFoundError as exc:
        # Ultralytics patches Pillow and may try its optional HEIF decoder after
        # a failed image open. An unavailable decoder means the input cannot be read.
        if exc.name != 'pi_heif':
            raise
        raise ImageInputError('이미지 파일이 아니거나 손상되었습니다.') from exc


def resize_image(image: Image.Image, max_side: int) -> Image.Image:
    if max_side < 0:
        raise ValueError('max_side는 0 또는 양수여야 합니다.')
    result = image.copy()
    if max_side:
        result.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return result


def to_data_url(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.convert('RGB').save(buffer, format='JPEG', quality=90)
    return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
