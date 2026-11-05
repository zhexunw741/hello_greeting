"""宠物照片的缩小副本（P5，2026-11-04）。

原图不改，另存两份 JPEG：
- card：列表卡片、首页与申请摘要用。按比例缩放到“宽 ≥640 或高 ≥480”刚好盖满卡片（2 倍屏）。
- detail：详情页完整显示用。长边不超过 1600。
副本按 EXIF 方向转正并去掉 EXIF（不带拍摄设备、位置等信息），透明背景铺成页面米色。
任何读不了的文件都只是不生成副本，页面退回原图地址，由前端在加载失败时显示占位。
"""
from io import BytesIO
from pathlib import PurePosixPath

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageOps

KINDS = {"card": (640, 480), "detail": (1600, 1600)}
BACKGROUND = (243, 237, 228)  # 与 .photo-placeholder 背景一致
QUALITY = 82


def variant_name(name, kind):
    path = PurePosixPath(name)
    return str(path.parent / "_sizes" / f"{path.stem}-{kind}.jpg")


def _target(size, kind):
    width, height = size
    box_w, box_h = KINDS[kind]
    if kind == "card":
        scale = min(1, max(box_w / width, box_h / height))
    else:
        scale = min(1, box_w / width, box_h / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _render(source, kind):
    image = Image.open(BytesIO(source))
    image.draft("RGB", KINDS["detail"])
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P", "PA"):
        image = image.convert("RGBA")
        flat = Image.new("RGB", image.size, BACKGROUND)
        flat.paste(image, mask=image.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    image = image.resize(_target(image.size, kind), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, format="JPEG", quality=QUALITY, optimize=True, progressive=True)
    return out.getvalue()


def _stale(name, kinds, storage):
    try:
        original_time = storage.get_modified_time(name)
    except (OSError, NotImplementedError):
        return list(kinds)
    stale = []
    for kind in kinds:
        target = variant_name(name, kind)
        try:
            if not storage.exists(target) or storage.get_modified_time(target) < original_time:
                stale.append(kind)
        except (OSError, NotImplementedError):
            stale.append(kind)
    return stale


def ensure_variants(name, storage=default_storage):
    """缺少或比原图旧时重新生成。返回新生成的份数；原图读不了时返回 0。"""
    if not name:
        return 0
    try:
        if not storage.exists(name):
            return 0
        stale = _stale(name, KINDS, storage)
        if not stale:
            return 0
        with storage.open(name, "rb") as fh:
            source = fh.read()
        rendered = {kind: _render(source, kind) for kind in stale}
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, SuspiciousFileOperation):
        return 0
    for kind, data in rendered.items():
        target = variant_name(name, kind)
        if storage.exists(target):
            storage.delete(target)
        storage.save(target, ContentFile(data))
    return len(rendered)


def variant_url(name, kind, storage=default_storage):
    target = variant_name(name, kind)
    try:
        return storage.url(target) if storage.exists(target) else ""
    except (OSError, ValueError, SuspiciousFileOperation):
        return ""
