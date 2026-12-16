import os
import secrets
import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.security import HTTPBasic
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from .flow import event, SERVICES
from .analytics import profile, export, original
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
def upload(request: Request, db: DB, dataset_key: Annotated[str, Form()], file: Annotated[UploadFile, File()]):
    try:
        stored, duplicate = import_file(db, dataset_key, file.filename or "", file.file.read(MAX_BYTES + 1))
        event(db, "Импорт", note=str(stored.upload_id), actor=request.state.actor)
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
    simulate: bool = False
    upload_ids: list[UUID] | None = Field(default=None, max_length=30)


CheckRequest = Annotated[FileCheck | SystemCheck, Field(discriminator="scope")]


@app.post("/api/checks", status_code=202)
def create_check(request: Request, body: CheckRequest, db: DB):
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
        if body.simulate:
            event(db, "Демо-сбой", run.run_id, actor=request.state.actor)
    event(db, "Запуск", run.run_id, actor=request.state.actor)
    db.commit()
    logger.info("Queued run_id=%s scope=%s", run.run_id, run.scope)
    return {"run_id": run.run_id, "status": run.status}


def run_data(run):
    result = model_data(run)
    result.pop("heartbeat")
    result["duration_ms"] = duration(run.started_at, run.ended_at, run.status == "running")
    return result


@app.get("/api/checks")
def checks(db: DB, q: str = "", status: str = "", day: str = "", limit: Annotated[int, Query(ge=1, le=100)] = 50,
           offset: Annotated[int, Query(ge=0)] = 0):
    filters = []
    if q:
        filters.append(cast(CheckRun.run_id, String).startswith(q.lower(), autoescape=True))
    if status:
        filters.append(CheckRun.status == status)
    if day:
        filters.append(func.to_char(func.timezone("Europe/Moscow", CheckRun.created_at), "YYYY-MM-DD") == day)
    runs = db.scalars(
        select(CheckRun).where(*filters).order_by(CheckRun.created_at.desc(), CheckRun.run_id.desc()).limit(limit).offset(offset)
    ).all()
    return {"total": db.scalar(select(func.count()).select_from(CheckRun).where(*filters)), "items": [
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
        "events": db.execute(text("SELECT * FROM events WHERE run_id=:r ORDER BY id"), {"r":run_id}).mappings().all(),
        "groups": db.execute(text("SELECT rule_id, level, count(*) AS n FROM issues WHERE run_id=:r GROUP BY 1,2 ORDER BY n DESC"), {"r":run_id}).mappings().all(),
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

@app.middleware("http")
async def access(request: Request, call_next):
    passwords = {"operator": os.getenv("OPERATOR_PASSWORD"), "viewer": os.getenv("VIEWER_PASSWORD")}
    request.state.actor = "local"
    if any(passwords.values()) and request.url.path != "/api/health":
        try:
            auth = await HTTPBasic(auto_error=False)(request)
        except HTTPException:
            auth = None
        password = passwords.get(auth.username) if auth else None
        if not password or not secrets.compare_digest(auth.password.encode(), password.encode()):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Risk"'})
        request.state.actor = auth.username
        if auth.username == "viewer" and request.method not in ("GET", "HEAD"):
            return Response(status_code=403)
    return await call_next(request)


@app.post("/api/checks/{run_id}/control/{action}")
def control(request: Request, db: DB, run_id: UUID, action: Literal["retry", "restart", "cancel"]):
    actor = request.state.actor
    run = db.get(CheckRun, run_id, with_for_update=action != "cancel")
    if not run:
        fail(404, "RUN", "Операция не найдена")
    if action == "cancel":
        if run.status not in ("queued", "running"):
            fail(409, "STATE", "Операция уже завершена")
        event(db, "Отмена", run_id, actor=actor)
    elif action == "restart":
        run = queue_run(db, run.scope, run.system_key, run_files(db, run_id))
        event(db, "Перезапуск", run.run_id, note=str(run_id), actor=actor)
    else:
        steps = db.scalars(select(Step).where(Step.run_id == run_id).order_by(Step.ordinal)).all()
        failed = next((s for s in steps if s.status == "failed"), None)
        if run.status != "failed" or not failed:
            fail(409, "STATE", "Нет шага для повтора")
        event(db, "Повтор", run_id, failed.ordinal, run.failure or "", actor)
        for step in steps[failed.ordinal-1:]:
            step.status, step.details, step.started_at, step.ended_at = "queued", {}, None, None
        run.status, run.failure, run.ended_at = "queued", None, None
    db.commit()
    return {"run_id": run.run_id}


@app.post("/api/schedules/{system}")
def schedule(request: Request, db: DB, system: SystemKey, minutes: Annotated[int, Query(ge=0, le=43200)]):
    db.execute(text("DELETE FROM schedules WHERE system_key=:s"), {"s": system})
    if minutes:
        db.execute(text("INSERT INTO schedules VALUES (:s,:m,now()+:m * interval '1 minute')"),
                   {"s": system, "m": minutes})
    event(db, "Расписание", note=f"{system} · {minutes} мин", actor=request.state.actor)
    db.commit()
    return {"minutes": minutes}


@app.get("/api/dashboard")
def dashboard(request: Request, db: DB):
    def rows(sql):
        return db.execute(text(sql)).mappings().all()
    return dict(actor=request.state.actor, recent=rows("SELECT run_id,status,system_key,created_at FROM check_runs ORDER BY created_at DESC LIMIT 5"), schedules=rows("SELECT * FROM schedules"),
                events=rows("SELECT * FROM events ORDER BY id DESC LIMIT 50"),
                totals=rows("SELECT status,count(*) AS n FROM check_runs GROUP BY 1"),
                quality=rows("SELECT summary->>'quality' AS state,count(*) AS n FROM check_runs WHERE status='completed' GROUP BY 1"),
                days=rows("""SELECT to_char(created_at AT TIME ZONE 'Europe/Moscow','DD.MM') AS day,count(*) AS n
                             FROM check_runs WHERE created_at>now()-interval '7 days' GROUP BY 1 ORDER BY min(created_at)"""),
                slow=rows("""SELECT name,round(avg(extract(epoch from ended_at-started_at))*1000) AS ms
                             FROM check_steps WHERE status='completed' GROUP BY name ORDER BY ms DESC LIMIT 5"""),
                common=rows("SELECT rule_id,count(*) AS n FROM issues GROUP BY 1 ORDER BY n DESC LIMIT 5"),
                systems=rows("""SELECT DISTINCT ON(system_key) system_key,run_id,status,created_at FROM check_runs
                              WHERE system_key IS NOT NULL ORDER BY system_key,created_at DESC"""))


@app.get("/api/services")
def services():
    from urllib.request import urlopen
    result = {}
    for service in SERVICES.values():
        try:
            with urlopen(f"http://{service}:8000/health", timeout=1) as response:
                result[service] = response.status == 200
        except OSError:
            result[service] = False
    return result


app.get("/api/profile/{upload_id}")(profile)
app.get("/api/source/{upload_id}/{record}")(original)
app.get("/api/export/{run_id}")(export)


@app.get("/api/print/{run_id}")
def printable(run_id: UUID, db: DB):
    from html import escape
    from fastapi.responses import HTMLResponse
    run = check(run_id, db)

    def table(headers, records):
        return "<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr></thead><tbody>" + "".join(
            "<tr>" + "".join("<td>" + escape(str(v if v is not None else "—")) + "</td>" for v in row) + "</tr>"
            for row in records) + "</tbody></table>"

    steps = table(["Шаг","Статус","мс","Результат"], (
        (s["name"],s["status"],s["duration_ms"],s["details"].get("reason")) for s in run["steps"]))
    findings = table(["Источник","Строка","Уровень","Правило","Причина"], (
        (i.dataset_key,i.row_number,i.level,i.rule_id,i.reason) for i in db.scalars(
            select(Issue).where(Issue.run_id == run_id).order_by(Issue.id))))
    return HTMLResponse("""<!doctype html><meta charset=utf-8><title>Отчёт проверки</title>
    <style>body{font:13px Arial;color:#153835}table{width:100%;border-collapse:collapse;table-layout:fixed}
    th,td{padding:6px;border:1px solid #acc;overflow-wrap:anywhere;text-align:left}
    tr{break-inside:avoid}th{color:#08634b}@page{size:A4 landscape;margin:12mm}
    @media print{button{display:none}}</style><button onclick="window.print()">Сохранить как PDF</button>""" +
    f"<h1>Отчёт проверки · {run_id}</h1><p>Статус {run['status']} · версия правил {run['rules_version']}</p>" +
    steps + "<h2>Замечания</h2>" + findings + "<script>window.print()</script>")
