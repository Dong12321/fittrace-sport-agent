"""Decode and normalize uploads before they enter private equipment storage."""
from io import BytesIO
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


def prepare_image(raw: bytes) -> tuple[bytes, str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as source:
                if source.width * source.height > 25_000_000:
                    raise ValueError("图片尺寸过大，请缩小到2500万像素以内后再上传。")
                source.load()
                image = ImageOps.exif_transpose(source)
                alpha = image.mode in ("RGBA", "LA") or "transparency" in image.info
                image = image.convert("RGBA" if alpha else "RGB")
                image.thumbnail((1600, 1600))
                # A fresh raster strips EXIF/GPS and other original metadata.
                clean = Image.new(image.mode, image.size)
                clean.paste(image)
                output = BytesIO()
                clean.save(output, format="PNG" if alpha else "JPEG", optimize=True, **({} if alpha else {"quality": 88}))
                return output.getvalue(), "image/png" if alpha else "image/jpeg"
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValueError("无法读取图片，请选择有效的 JPG、PNG 或 WebP 图片。") from None
