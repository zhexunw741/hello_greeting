"""按稳定来源编号导入宠物基本资料，不修改审核和领养状态。"""
import hashlib
import csv
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image
from django import forms
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.validators import URLValidator
from django.core.files import File
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction

from pet.models import Pet


TEXT_FIELDS = {"name", "pet_type", "breed", "gender", "personality", "health_status",
               "listing_type", "region", "description", "grade"}
BOOL_FIELDS = {"vaccinated", "sterilized", "is_demo"}
DATA_FIELDS = TEXT_FIELDS | BOOL_FIELDS | {"age", "age_months", "price", "source_data"}
INPUT_FIELDS = DATA_FIELDS | {"import_key", "image_file"}
KEY_PATTERN = re.compile(r"[a-z0-9]+(?:[._:/-][a-z0-9]+)+\Z")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
CSV_FIELDS = {"id", "name", "species", "breed", "age_months", "sex", "listing_type", "price",
              "region", "personality_tags", "description", "rating", "reviews", "image",
              "image_source", "video", "video_source", "is_demo", "image_source_platform",
              "download_filename", "grade"}


def csv_record(row, namespace, images_dir):
    """保留原始列，以来源前缀和 id 生成稳定键；素材链接不当作本地文件。"""
    if None in row or any(value is None for value in row.values()):
        raise ValueError("CSV 行的列数与表头不一致")
    source_id = row['id'].strip()
    if not source_id:
        raise ValueError("CSV id 不能为空")
    data = {'import_key': f'{namespace}:{source_id}', 'source_data': row.copy()}
    for name in ('name', 'breed', 'region', 'description'):
        if name in row:
            data[name] = row[name].strip()
    data['pet_type'] = row['species'].strip()
    if 'sex' in row:
        gender = row['sex'].strip()
        if gender not in {'公', '母', '未知', ''}:
            raise ValueError("CSV sex 必须是公、母或未知")
        data['gender'] = {'公': 'male', '母': 'female'}.get(gender, 'unknown')
    if 'age_months' in row and row['age_months'].strip():
        if not re.fullmatch(r'[0-9]+', row['age_months'].strip()):
            raise ValueError("CSV age_months 必须为非负整数")
        data['age_months'] = int(row['age_months'])
    if 'listing_type' in row:
        if row['listing_type'].strip() not in {'领养', '购买'}:
            raise ValueError("CSV listing_type 必须是领养或购买")
        data['listing_type'] = {'领养': 'adoption', '购买': 'purchase'}[row['listing_type'].strip()]
    if 'price' in row:
        data['price'] = row['price'].strip() or None
    if 'grade' in row:
        grade = row['grade'].strip()
        if grade not in {'赛级', '血统级', '宠物级', ''}:
            raise ValueError("CSV grade 必须是赛级、血统级、宠物级或留空")
        data['grade'] = {'赛级': 'show', '血统级': 'pedigree', '宠物级': 'pet'}.get(grade, '')
    if 'is_demo' in row:
        flag = row['is_demo'].strip().lower()
        if flag not in {'true', 'false'}:
            raise ValueError("CSV is_demo 必须是 TRUE 或 FALSE")
        data['is_demo'] = flag == 'true'
    if 'personality_tags' in row:
        data['personality'] = '、'.join(t.strip() for t in row['personality_tags'].split('|') if t.strip())
    # 未提供健康资料的新记录显示未知；更新不会覆盖已有健康信息。
    filename = row.get('download_filename', '').strip()
    if filename and images_dir:
        data['image_file'] = filename
    return data


@dataclass
class SourceImage:
    content: bytes
    digest: str
    extension: str


def load_image(filename, images_dir):
    if not isinstance(filename, str):
        raise ValueError("image_file 必须是图片相对路径字符串")
    if images_dir is None:
        raise ValueError("提供 image_file 时必须指定 --images-dir")
    folder = Path(images_dir).resolve()
    relative = Path(filename)
    path = (folder / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(folder):
        raise ValueError("image_file 必须位于 --images-dir 内，不能使用绝对路径或越界路径")
    if not path.is_file():
        raise ValueError(f"图片文件不存在：{filename}")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("单张图片不能超过 20 MB")
    content = path.read_bytes()
    try:
        forms.ImageField().clean(SimpleUploadedFile(path.name, content))
        with Image.open(BytesIO(content)) as image:
            image.load()  # 进一步解码，拒绝只有文件头完整的截断图片。
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}.get(image.format)
        if extension is None:
            raise ValueError("请使用 JPG、PNG、WebP 或 GIF 图片")
    except (ValidationError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"图片无法识别或已损坏：{filename}") from exc
    return SourceImage(content, hashlib.sha256(content).hexdigest(), extension)


def same_image(field_file, source):
    if not field_file:
        return False
    try:
        with field_file.storage.open(field_file.name, "rb") as stored:
            digest = hashlib.sha256()
            for chunk in stored.chunks():
                digest.update(chunk)
        return digest.hexdigest() == source.digest
    except (OSError, ValueError, SuspiciousFileOperation):
        return False


def normalize_record(record, images_dir):
    if not isinstance(record, dict):
        raise ValueError("每条资料必须是 JSON 对象")
    unknown = set(record) - INPUT_FIELDS
    if unknown:
        raise ValueError("不支持的字段（状态和业务关联不可导入）：" + ", ".join(sorted(unknown)))
    key = record.get("import_key")
    if not isinstance(key, str) or len(key) > 128 or not KEY_PATTERN.fullmatch(key):
        raise ValueError("import_key 必须为非空、含来源前缀的小写编号，例如 shelter_a:cat001（最长 128 字符）")
    data = {name: record[name] for name in DATA_FIELDS if name in record}
    for name, value in data.items():
        if name in TEXT_FIELDS and not isinstance(value, str):
            raise ValueError(f"{name} 必须是字符串")
        if name in BOOL_FIELDS and type(value) is not bool and not (name != 'is_demo' and value is None):
            raise ValueError(f"{name} 必须是 JSON 的 true 或 false")
        if name == "age" and (type(value) is not int or not 0 <= value <= 32767):
            raise ValueError("age 必须为 0～32767 的整数，单位为岁；0 是合法值")
        if name == "name" and not value.strip():
            raise ValueError("name 不能是空字符串或空白")
        if name == 'age_months' and value is not None and (type(value) is not int or not 0 <= value <= 32767):
            raise ValueError("age_months 必须为 0～32767 的整数，单位为月")
        if name == 'price' and value is not None:
            try:
                if isinstance(value, bool):
                    raise ValueError("price 不能是布尔值")
                data[name] = Decimal(str(value))
                if not data[name].is_finite() or data[name] < 0:
                    raise ValueError("price 必须为非负有限数值")
            except InvalidOperation as exc:
                raise ValueError("price 必须是有效金额") from exc
        if name == 'source_data' and (not isinstance(value, dict) or
                not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())):
            raise ValueError("source_data 必须为字符串键值的对象")
        if name == 'source_data':
            for source_field in ('image_source', 'video_source'):
                if value.get(source_field):
                    URLValidator(schemes=['http', 'https'])(value[source_field])
    if 'age' in data:
        if data.get('age_months') is not None:
            raise ValueError("age 和 age_months 不能同时指定，请明确年龄单位")
        data['age_months'] = None
    filename = record.get("image_file")
    image = None if filename is None or filename == "" else load_image(filename, images_dir)
    return key, data, image


def prepare_pet(pet, data, source):
    if pet.pk is None and not {"name", "pet_type"} <= data.keys():
        raise ValueError("新增记录必须提供 name 和 pet_type")
    changed = [name for name, value in data.items() if getattr(pet, name) != value]
    for name, value in data.items():
        setattr(pet, name, value)
    pet.full_clean(exclude=["image"])
    image_changed = source is not None and not same_image(pet.image, source)
    return changed, image_changed


class Command(BaseCommand):
    help = "从 UTF-8 JSON 或 CSV 导入宠物资料和本地图片；按稳定来源编号新增、更新或跳过。"

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="JSON 或 CSV 文件路径")
        parser.add_argument("--source-prefix", help="CSV 必填：稳定的来源前缀，如 hello_greeting_display20")
        parser.add_argument("--images-dir", help="image_file 的源图片目录")
        parser.add_argument("--dry-run", action="store_true", help="仅校验并输出计划，不写数据库或媒体文件")

    def report(self, counts, prefix="实际结果"):
        self.stdout.write(f"{prefix}：新增 {counts['created']} / 更新 {counts['updated']} / "
                          f"跳过 {counts['skipped']} / 失败 {counts['failed']}")

    def handle(self, *args, **options):
        counts = dict(created=0, updated=0, skipped=0, failed=0)
        try:
            def invalid_constant(value):
                raise ValueError(f"JSON 不允许 {value}")
            is_csv = Path(options['file']).suffix.lower() == '.csv'
            if is_csv:
                namespace = options['source_prefix']
                if not namespace or not KEY_PATTERN.fullmatch(f'{namespace}:1'):
                    raise ValueError("CSV 必须提供合法的 --source-prefix，同一数据源后续保持不变")
                with Path(options['file']).open(encoding='utf-8-sig', newline='') as stream:
                    reader = csv.DictReader(stream, strict=True)
                    fields = reader.fieldnames or []
                    if len(fields) != len(set(fields)) or not {'id', 'name', 'species'} <= set(fields):
                        raise ValueError("CSV 表头不可重复，且必须含 id、name、species")
                    if set(fields) - CSV_FIELDS:
                        raise ValueError("CSV 存在未知列：" + ', '.join(sorted(set(fields) - CSV_FIELDS)))
                    records = list(reader)
            else:
                records = json.loads(Path(options['file']).read_text(encoding="utf-8-sig"),
                                     parse_constant=invalid_constant)
            if not isinstance(records, list):
                raise ValueError("JSON 最外层必须是宠物对象数组")
        except (OSError, ValueError, csv.Error) as exc:
            counts['failed'] = 1
            self.report(counts)
            raise CommandError(f"无法读取数据文件：{exc}") from exc

        # 先校验整个文件。输入错误时整批不执行，避免修正文件前已经导入一半。
        plans, seen = [], set()
        if is_csv and not options['images_dir']:
            self.stdout.write("未指定 --images-dir：仅导入 CSV 资料；保留素材来源，新记录显示缺图占位。")
        for index, record in enumerate(records, 1):
            try:
                if is_csv:
                    record = csv_record(record, namespace, options['images_dir'])
                key, data, source = normalize_record(record, options['images_dir'])
                if key in seen:
                    raise ValueError(f"同一文件内 import_key 重复：{key}")
                seen.add(key)
                pet = Pet.objects.filter(import_key=key).first() or Pet(import_key=key)
                if is_csv and pet.pk is None:
                    data.update(vaccinated=None, sterilized=None)
                changed, image_changed = prepare_pet(pet, data, source)
                action = 'created' if pet.pk is None else 'updated' if changed or image_changed else 'skipped'
                plans.append((index, key, data, source, action))
            except (ValueError, ValidationError, OSError) as exc:
                counts['failed'] += 1
                self.stderr.write(f"第 {index} 条：{exc}")
        if counts['failed']:
            self.report(counts)
            raise CommandError(f"预检失败，整批未写入；另外 {len(plans)} 条有效资料未执行。")

        if options['dry_run']:
            for index, key, _, _, action in plans:
                counts[action] += 1
                self.stdout.write(f"第 {index} 条 {key}：计划" + {'created': '新增', 'updated': '更新', 'skipped': '跳过'}[action])
            self.report(counts, "预检计划（未写入数据库或媒体文件）")
            return

        for index, key, data, source, _ in plans:
            new_files = []
            try:
                with transaction.atomic():
                    pet = Pet.objects.select_for_update().filter(import_key=key).first() or Pet(import_key=key)
                    is_new = pet.pk is None
                    changed, image_changed = prepare_pet(pet, data, source)
                    if image_changed:
                        storage = pet.image.storage
                        field = Pet._meta.get_field('image')
                        # 每次换图独占一个名称；内容相同由哈希判断并复用原文件。
                        filename = f"import_{uuid4().hex}.{source.extension}"
                        target = field.generate_filename(pet, filename)
                        while storage.exists(target):
                            filename = f"import_{uuid4().hex}.{source.extension}"
                            target = field.generate_filename(pet, filename)
                        new_files.append((storage, target))
                        with BytesIO(source.content) as stream:
                            pet.image.save(filename, File(stream, name=filename), save=False)
                        if pet.image.name != target:
                            new_files.append((storage, pet.image.name))
                        if not same_image(pet.image, source):
                            raise OSError("图片写入存储后校验失败")
                        changed.append('image')
                    if is_new:
                        pet.save(force_insert=True)
                        action = 'created'
                    elif changed:
                        pet.save(update_fields=changed)
                        action = 'updated'
                    else:
                        action = 'skipped'
                counts[action] += 1
                self.stdout.write(f"第 {index} 条 {key}：" + {'created': '新增', 'updated': '更新', 'skipped': '跳过'}[action])
            except (ValueError, ValidationError, OSError, DatabaseError) as exc:
                counts['failed'] += 1
                self.stderr.write(f"第 {index} 条 {key}：写入失败，该条已回滚：{exc}")
                # 只回收本条操作新建、回滚后没有宠物引用的文件；不删除原图。
                for storage, name in new_files:
                    try:
                        if not Pet.objects.filter(image=name).exists():
                            storage.delete(name)
                    except (OSError, DatabaseError) as cleanup_error:
                        self.stderr.write(f"未能清理本次未使用的文件 {name}：{cleanup_error}")
        self.report(counts)
        if counts['failed']:
            raise CommandError("存在写入失败的记录；已成功记录保留，可修正后重复导入。")
