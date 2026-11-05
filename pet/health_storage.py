"""P4 私有健康附件：不提供公开 URL 的存储、目录边界检查与上传验证。

验证只说明文件格式与结构符合要求，不等同于杀毒扫描。
"""
import hashlib
import os
import re
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core import checks
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible
from PIL import Image

PDF_ACTIVE_NAMES = {"/JavaScript", "/JS", "/Launch", "/EmbeddedFile", "/EmbeddedFiles", "/OpenAction", "/AA",
                    "/RichMedia", "/XFA", "/SubmitForm", "/ImportData", "/GoToE", "/FileAttachment"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FORMAT_MESSAGE = "只支持 PDF、JPEG、PNG，单个不超过 10 MB"


@deconstructible
class PrivateHealthStorage(FileSystemStorage):
    """位置每次读取 settings.PRIVATE_MEDIA_ROOT；url() 一律拒绝，只能经权限视图下载。"""

    def __init__(self):
        super().__init__()

    @property
    def base_location(self):
        return Path(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    @property
    def base_url(self):
        return None

    def url(self, name):
        raise NotImplementedError("私有健康附件没有公开地址，只能经权限检查的下载视图读取")


private_health_storage = PrivateHealthStorage()


def _inside(path, parent):
    if not parent:
        return False
    try:
        return Path(path).resolve().is_relative_to(Path(parent).resolve())
    except (OSError, ValueError):
        return False


@checks.register(checks.Tags.security)
def check_private_media_root(app_configs, **kwargs):
    root = getattr(settings, "PRIVATE_MEDIA_ROOT", None)
    if not root:
        return [checks.Error("未设置 PRIVATE_MEDIA_ROOT", id="pet.E001")]
    for name in ("MEDIA_ROOT", "STATIC_ROOT"):
        public = getattr(settings, name, None)
        if public and (_inside(root, public) or _inside(public, root)):
            return [checks.Error(f"PRIVATE_MEDIA_ROOT 不能位于 {name} 之内或与其重叠", id="pet.E001")]
    return []


def _pdf_names(content):
    """原始字节里的名字对象，按 #xx 转义还原后比较。"""
    names = set()
    for raw in re.findall(rb"/[A-Za-z0-9#_.+-]+", content):
        try:
            names.add(re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), raw).decode("latin-1"))
        except ValueError:
            continue
    return names


def _walk_pdf(obj, seen, depth=0):
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject
    if depth > 60:
        return set()
    if isinstance(obj, IndirectObject):
        key = (obj.idnum, obj.generation)
        if key in seen:
            return set()
        seen.add(key)
        obj = obj.get_object()
    found = set()
    if isinstance(obj, DictionaryObject):
        for key, value in obj.items():
            found.add(str(key))
            if key in ("/S", "/Subtype", "/Type"):
                found.add(str(value))
            found |= _walk_pdf(value, seen, depth + 1)
    elif isinstance(obj, ArrayObject):
        for value in obj:
            found |= _walk_pdf(value, seen, depth + 1)
    return found


def _validate_pdf(content):
    from pypdf import PdfReader
    if PDF_ACTIVE_NAMES & _pdf_names(content):
        raise ValidationError("PDF 含脚本、自动动作或嵌入文件，不能上传")
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise ValidationError("加密的 PDF 不能上传")
        if len(reader.pages) < 1:
            raise ValidationError("PDF 没有页面")
        structure = _walk_pdf(reader.trailer["/Root"], set())
    except ValidationError:
        raise
    except Exception:  # pypdf 对损坏文件会抛出多种异常
        raise ValidationError("PDF 文件损坏或无法解析")
    if PDF_ACTIVE_NAMES & structure:
        raise ValidationError("PDF 含脚本、自动动作或嵌入文件，不能上传")
    return "application/pdf", "pdf"


def _validate_image(content):
    try:
        with Image.open(BytesIO(content)) as image:
            fmt = image.format
            width, height = image.size
            if fmt not in ("JPEG", "PNG"):
                raise ValidationError(FORMAT_MESSAGE)
            if width * height > settings.HEALTH_MAX_IMAGE_PIXELS:
                raise ValidationError("图片尺寸过大（超过 2500 万像素）")
            image.verify()
        with Image.open(BytesIO(content)) as image:
            image.load()  # 重新打开并实际解码；原件不重新编码
    except ValidationError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError("图片损坏或无法解码")
    return ("image/jpeg", "jpg") if fmt == "JPEG" else ("image/png", "png")


def validate_upload(uploaded):
    """返回 {content, content_type, ext, size, sha256, original_name}；不写任何文件。"""
    size = uploaded.size or 0
    if size > settings.HEALTH_MAX_FILE_BYTES:
        raise ValidationError(FORMAT_MESSAGE)
    uploaded.seek(0)
    content = uploaded.read(settings.HEALTH_MAX_FILE_BYTES + 1)
    if len(content) > settings.HEALTH_MAX_FILE_BYTES or not content:
        raise ValidationError(FORMAT_MESSAGE)
    if content.startswith(b"%PDF-"):
        content_type, ext = _validate_pdf(content)
    elif content.startswith(b"\xff\xd8\xff") or content.startswith(PNG_SIGNATURE):
        content_type, ext = _validate_image(content)
    else:
        raise ValidationError(FORMAT_MESSAGE)
    original = re.sub(r"[\\/\x00-\x1f]", "_", Path(str(uploaded.name)).name)[:100] or "附件"
    return {"content": content, "content_type": content_type, "ext": ext, "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(), "original_name": original}
