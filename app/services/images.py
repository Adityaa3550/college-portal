"""Checks, cleans and stores uploaded photos."""
import io
import secrets
from threading import BoundedSemaphore

from PIL import Image, ImageOps, UnidentifiedImageError

from ..config import ROOT, get_settings

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
FULL, THUMB = 1600, 640
MEDIA = ROOT / "var" / "media"
_slots = BoundedSemaphore(2)  # large photos need a lot of memory


class BadImage(ValueError):
    pass


def prepare(data: bytes) -> tuple[bytes, bytes, int, int]:
    """Returns (full, thumbnail, width, height). Pictures are redrawn from their pixels, so
    location and camera data, or anything hidden in the file, is left behind."""
    if len(data) > MAX_BYTES:
        raise BadImage("Photos can be up to 10 MB.")
    try:
        with _slots, Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_PIXELS:
                raise BadImage("That photo is too large. Use one under 40 megapixels.")
            picture = ImageOps.exif_transpose(source)
            picture = picture.convert("RGBA" if picture.has_transparency_data else "RGB")
            clean = Image.new(picture.mode, picture.size)
            clean.paste(picture)
            clean.thumbnail((FULL, FULL), Image.LANCZOS)
            small = clean.copy()
            small.thumbnail((THUMB, THUMB), Image.LANCZOS)
            return _webp(clean, 82), _webp(small, 76), clean.width, clean.height
    except BadImage:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise BadImage("That isn't a JPG, PNG or WebP photo we can read.") from None


def _webp(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "WEBP", quality=quality, method=4)
    return out.getvalue()


def _cloud():
    import cloudinary
    import cloudinary.uploader
    if not cloudinary.config().api_key:
        from urllib.parse import urlsplit
        u = urlsplit(get_settings().cloudinary_url)
        cloudinary.config(cloud_name=u.hostname, api_key=u.username, api_secret=u.password, secure=True)
    return cloudinary.uploader


def store(full: bytes, thumb: bytes, prefix: str = "") -> tuple[str, str, str]:
    """Saves both sizes and returns (key, address, thumbnail address)."""
    key = prefix + secrets.token_urlsafe(16).replace("_", "a").replace("-", "b")
    urls = []
    for name, data in ((key, full), (f"{key}-t", thumb)):
        if get_settings().cloudinary_url:
            urls.append(_cloud().upload(io.BytesIO(data), public_id=f"campus-events/{name}",
                                        resource_type="image", overwrite=False, timeout=30)["secure_url"])
        else:
            MEDIA.mkdir(parents=True, exist_ok=True)
            (MEDIA / f"{name}.webp").write_bytes(data)
            urls.append(f"/media/{name}.webp")
    return key, *urls


def remove(key: str) -> None:
    for name in (key, f"{key}-t"):
        if get_settings().cloudinary_url:
            _cloud().destroy(f"campus-events/{name}", resource_type="image", invalidate=True)
        else:
            (MEDIA / f"{name}.webp").unlink(missing_ok=True)
