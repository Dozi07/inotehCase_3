import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from .catalog import DATASETS, PROFILE_VERSION, SYSTEMS, system_datasets
from .checks import latest_uploads, queue_run, run_files
from .db import Session, now
from .importer import ImportProblem, MAX_BYTES, import_file
from .models import CheckRun, Issue, Step, Upload
from .rules import OPTIONAL_FIELDS, REGISTRY, RULESET_VERSION

app = FastAPI(title="Оркестратор проверок данных", docs_url="/api/docs", openapi_url="/api/openapi.json",
              redoc_url=None, swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect")
logger = logging.getLogger(__name__)


def database():
    with Session() as session:
        yield session


DB = Annotated[Session, Depends(database)]
SystemKey = Literal["limits", "prudential_risk"]


def fail(status, code, message):
    raise HTTPException(status, detail={"code": code, "message": message})


def model_data(model):
    return {column.name: getattr(model, column.name) for column in model.__table__.columns}


def upload_data(upload, detailed=True):
    data = model_data(upload)
    if not detailed:
        data.pop("headers")
        data.pop("diagnostics")
    return {**data, "status": "imported", "systems": DATASETS[upload.dataset_key].systems}


def duration(start: datetime | None, end: datetime | None, running=False):
    if start is None or end is None and not running:
        return None
    return max(0, round(((end or now()) - start).total_seconds() * 1000))


@app.get("/api/health")
def health(db: DB):
    db.execute(text("SELECT 1 FROM alembic_version"))
    return {"status": "ok"}


@app.get("/api/datasets")
def datasets(db: DB):
    latest = latest_uploads(db)
    counts = dict(db.execute(select(Upload.dataset_key, func.count()).group_by(Upload.dataset_key)).all())
    items = [{
        "dataset_key": d.key, "title": d.title, "systems": d.systems, "format": d.format,
        "example": d.example, "filename_pattern": d.pattern, "aliases": d.aliases,
        "available": not d.unavailable, "headers": d.profile.get("headers", []),
        "optional_headers": sorted(OPTIONAL_FIELDS.get(d.key, set())),
        "data_sheet": d.profile.get("sheet"), "attribute_descriptions": d.profile.get("metadata"),
        "profile_version": PROFILE_VERSION if not d.unavailable else None,
        "rules": [rule.public() for rule in REGISTRY.by_dataset[d.key]],
        "upload_count": counts.get(d.key, 0), "latest_upload_id": latest[d.key].upload_id if d.key in latest else None,
    } for d in DATASETS.values()]
    return {"systems": [{"system_key": key, "title": title, "dataset_keys": [d.key for d in system_datasets(key)]}
                        for key, title in SYSTEMS.items()], "items": items, "rules_version": RULESET_VERSION}


@app.post("/api/uploads")
def upload(db: DB, dataset_key: Annotated[str, Form()], file: Annotated[UploadFile, File()]):
    try:
        stored, duplicate = import_file(db, dataset_key, file.filename or "", file.file.read(MAX_BYTES + 1))
        db.commit()
    except ImportProblem as error:
        db.rollback()
        raise HTTPException(422, detail=error.detail) from error
    except SQLAlchemyError as error:
        db.rollback()
        logger.exception("Import transaction failed for dataset %s", dataset_key)
        raise HTTPException(503, detail={"code": "IMPORT_WRITE_FAILED", "message": "Сохранить файл не удалось. Импорт отменён"}) from error
    return {**upload_data(stored), "duplicate": duplicate}


@app.get("/api/uploads")
def uploads(db: DB, system_key: SystemKey | None = None, dataset_key: str | None = None):
    stmt = select(Upload).order_by(Upload.imported_at.desc(), Upload.upload_id.desc())
    if system_key:
        stmt = stmt.where(Upload.dataset_key.in_([dataset.key for dataset in system_datasets(system_key)]))
    if dataset_key:
        if dataset_key not in DATASETS:
            fail(404, "UNKNOWN_DATASET", "Источник не найден")
        stmt = stmt.where(Upload.dataset_key == dataset_key)
    return {"items": [upload_data(row) for row in db.scalars(stmt)]}


class FileCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["file"]
    upload_id: UUID


class SystemCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["system"]
    system_key: SystemKey
    upload_ids: list[UUID] | None = Field(default=None, max_length=30)


CheckRequest = Annotated[FileCheck | SystemCheck, Field(discriminator="scope")]


@app.post("/api/checks", status_code=202)
def create_check(body: CheckRequest, db: DB):
    if isinstance(body, FileCheck):
        stored = db.get(Upload, body.upload_id)
        if stored is None:
            fail(404, "UPLOAD_NOT_FOUND", "Загрузка не найдена")
        run = queue_run(db, "file", None, [stored])
    else:
        keys = [d.key for d in system_datasets(body.system_key) if not d.unavailable]
        if body.upload_ids is None:
            selected = latest_uploads(db, keys)
        else:
            ids = set(body.upload_ids)
            files = db.scalars(select(Upload).where(Upload.upload_id.in_(ids))).all()
            if len(files) != len(ids):
                fail(404, "UPLOAD_NOT_FOUND", "Одна или несколько загрузок не найдены")
            if any(file.dataset_key not in keys for file in files):
                fail(422, "WRONG_SYSTEM", "Выбран файл другой системы")
            selected = {file.dataset_key: file for file in files}
            if len(selected) != len(files):
                fail(422, "MULTIPLE_VERSIONS", "Выберите одну версию на каждый источник")
        run = queue_run(db, "system", body.system_key, [selected[key] for key in keys if key in selected])
    db.commit()
    logger.info("Queued run_id=%s scope=%s", run.run_id, run.scope)
    return {"run_id": run.run_id, "status": run.status}


def run_data(run):
    result = model_data(run)
    result.pop("heartbeat")
    result["duration_ms"] = duration(run.started_at, run.ended_at, run.status == "running")
    return result


@app.get("/api/checks")
def checks(db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 50,
           offset: Annotated[int, Query(ge=0)] = 0):
    runs = db.scalars(
        select(CheckRun).order_by(CheckRun.created_at.desc(), CheckRun.run_id.desc()).limit(limit).offset(offset)
    ).all()
    return {"total": db.scalar(select(func.count()).select_from(CheckRun)), "items": [
        {**run_data(run), "files": [upload_data(file, detailed=False) for file in run_files(db, run.run_id)]}
        for run in runs
    ]}


@app.get("/api/checks/{run_id}")
def check(run_id: UUID, db: DB):
    run = db.get(CheckRun, run_id)
    if run is None:
        fail(404, "RUN_NOT_FOUND", "Операция не найдена")
    steps = db.scalars(select(Step).where(Step.run_id == run_id).order_by(Step.ordinal))
    return {
        **run_data(run),
        "files": [upload_data(file, detailed=False) for file in run_files(db, run_id)],
        "steps": [{**model_data(step), "duration_ms": duration(step.started_at, step.ended_at, step.status == "running")}
                  for step in steps],
    }


@app.get("/api/checks/{run_id}/issues")
def issues(run_id: UUID, db: DB, upload_id: UUID | None = None, column: str | None = None,
           level: Literal["error", "warning"] | None = None, rule_id: str | None = None,
           page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=200)] = 30):
    if db.get(CheckRun, run_id) is None:
        fail(404, "RUN_NOT_FOUND", "Операция не найдена")
    filters = [Issue.run_id == run_id]
    if upload_id:
        filters.append(Issue.upload_id == upload_id)
    if column:
        filters.append(Issue.fields.contains([{"name": column}]))
    if level:
        filters.append(Issue.level == level)
    if rule_id:
        filters.append(Issue.rule_id == rule_id)
    stmt = (select(Issue, Upload.filename).outerjoin(Upload).where(*filters).order_by(Issue.id)
            .limit(page_size).offset((page - 1) * page_size))
    return {
        "page": page, "page_size": page_size,
        "total": db.scalar(select(func.count()).select_from(Issue).where(*filters)),
        "items": [{**model_data(issue), "filename": filename} for issue, filename in db.execute(stmt)],
    }
