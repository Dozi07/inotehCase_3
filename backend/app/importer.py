import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import PureWindowsPath
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.styles.numbers import is_datetime
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from xml.etree.ElementTree import ParseError

from .catalog import DATASETS, PROFILE_VERSION
from .db import now
from .models import ImportRow, Upload

MAX_BYTES = 25 * 1024 * 1024


class ImportProblem(Exception):
    def __init__(self, code, message, **coordinates):
        super().__init__(message)
        self.detail = {"code": code, "message": message, **coordinates}


@dataclass
class Parsed:
    headers: list[str]
    rows: list[dict]
    diagnostics: dict


def check_headers(headers, profile, **coordinates):
    duplicates = sorted({h for h in headers if headers.count(h) > 1 and h})
    if duplicates or any(not isinstance(h, str) or not h.strip() or "\x00" in h for h in headers):
        raise ImportProblem(
            "INVALID_HEADERS", "Обнаружены повторяющиеся, пустые или недопустимые заголовки",
            duplicates=duplicates, **coordinates,
        )
    missing = [field for field in profile["headers"] if field not in headers]
    if missing:
        raise ImportProblem(
            "MISSING_COLUMNS", "Отсутствуют обязательные колонки профиля",
            missing_columns=missing, **coordinates,
        )
    return [h for h in headers if h not in profile["headers"]]


def parse_csv(content, profile):
    try:
        # Keep newlines inside quoted fields and count physical lines with csv.reader.
        stream = io.StringIO(content.decode("utf-8-sig"), newline="")
    except UnicodeDecodeError as error:
        line = len(re.findall(rb"\r\n|\n|\r", content[:error.start])) + 1
        raise ImportProblem("ENCODING", "Ожидается UTF-8, возможен BOM", row_number=line) from error
    reader = csv.reader(stream, delimiter="$", quotechar='"', doublequote=True, strict=True)
    records = []
    line = 1
    try:
        headers = next(reader, [])
        extra = check_headers(headers, profile, row_number=1)
        while True:
            line = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if len(values) != len(headers):
                raise ImportProblem(
                    "ROW_WIDTH", "Число ячеек отличается от числа заголовков",
                    row_number=line, expected=len(headers), actual=len(values),
                )
            if any("\x00" in value for value in values):
                raise ImportProblem("INVALID_TEXT", "В поле CSV найден нулевой байт", row_number=line)
            records.append({
                "record_number": len(records) + 1, "row_number": line, "sheet": None,
                "values": dict(zip(headers, values)),
            })
    except csv.Error as error:
        raise ImportProblem(
            "INVALID_CSV", "Ошибка разбора CSV: " + str(error), row_number=line
        ) from error
    return Parsed(headers, records, {"extra_columns": extra, "encoding": "UTF-8"})


def cell_value(cell, field):
    value = cell.value
    if isinstance(value, datetime):
        if is_datetime(cell.number_format) == "date" and value.time() == time():
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if field == "cur_code" and type(value) is int and re.fullmatch("0+", cell.number_format):
        return str(value).zfill(len(cell.number_format))
    return value


def parse_xlsx(content, profile):
    sheet = profile["sheet"]
    line = 1
    try:
        with ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise ImportProblem("XLSX_SIZE", "Распакованный XLSX превышает 100 МиБ")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if sheet not in book.sheetnames:
                raise ImportProblem("MISSING_SHEET", f"Требуется лист «{sheet}»", sheet=sheet)
            cells = book[sheet].iter_rows()
            headers = [cell.value for cell in next(cells, ())]
            while headers and headers[-1] is None:
                headers.pop()
            extra = check_headers(headers, profile, sheet=sheet, row_number=line)
            records = []
            for line, row in enumerate(cells, start=2):
                if not any(cell.value is not None for cell in row):
                    continue
                if any(cell.value is not None for cell in row[len(headers):]):
                    raise ImportProblem("ROW_WIDTH", "Данные в колонке без заголовка", sheet=sheet, row_number=line)
                values = {field: cell_value(cell, field) for field, cell in zip(headers, row)}
                records.append({
                    "record_number": len(records) + 1, "row_number": line, "sheet": sheet,
                    "values": {field: values.get(field) for field in headers},
                })
            return Parsed(headers, records, {
                "extra_columns": extra, "sheet": sheet, "header_row": 1,
                "metadata_sheets": [name for name in book.sheetnames if name != sheet],
                "attribute_descriptions": profile["metadata"],
            })
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, OSError, KeyError, TypeError, ValueError, ParseError) as error:
        raise ImportProblem("INVALID_XLSX", "Не удалось открыть или прочитать XLSX", sheet=sheet, row_number=line) from error


def import_file(session, dataset_key, supplied_name, content):
    name = PureWindowsPath(supplied_name).name
    dataset = DATASETS.get(dataset_key)
    if dataset is None or dataset.unavailable:
        raise ImportProblem("UNKNOWN_DATASET", "Нет доступного профиля импорта для выбранного источника")
    if not dataset.matches(name):
        raise ImportProblem(
            "UNEXPECTED_FILENAME", f"Имя файла не соответствует источнику. Ожидается {dataset.example}",
            expected_pattern=dataset.pattern,
        )
    if len(content) > MAX_BYTES:
        raise ImportProblem("FILE_SIZE", "Файл превышает 25 МиБ")
    sha = hashlib.sha256(content).hexdigest()
    find = select(Upload).where(Upload.dataset_key == dataset_key, Upload.sha256 == sha)
    old = session.scalar(find)
    if old:
        return old, True

    if dataset.format == "csv":
        parsed = parse_csv(content, dataset.profile)
    else:
        parsed = parse_xlsx(content, dataset.profile)
    if not parsed.rows:
        raise ImportProblem("EMPTY_FILE", "Файл содержит заголовки без строк данных")
    upload_id = uuid4()
    stmt = pg_insert(Upload).values(
        upload_id=upload_id, dataset_key=dataset_key, filename=name, sha256=sha, imported_at=now(),
        byte_size=len(content), row_count=len(parsed.rows), headers=parsed.headers,
        profile_version=PROFILE_VERSION, diagnostics=parsed.diagnostics,
    ).on_conflict_do_nothing(constraint="uq_dataset_sha").returning(Upload.upload_id)
    if session.scalar(stmt) is None:
        return session.scalars(find).one(), True
    for start in range(0, len(parsed.rows), 500):
        batch = parsed.rows[start:start + 500]
        session.execute(insert(ImportRow), [dict(row, upload_id=upload_id) for row in batch])
    return session.get(Upload, upload_id), False
