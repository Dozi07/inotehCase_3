import json
import time
from collections import Counter
from urllib.request import Request, urlopen
from sqlalchemy import select, text
from .db import Session
from .models import ImportRow, Issue, Step
from .checks import latest_uploads, queue_run
from .catalog import system_datasets

SERVICES = {"limits": "limits-service", "prudential_risk": "prudential-service"}


def event(db, action, run=None, ordinal=None, note="", actor="worker"):
    db.execute(text("""INSERT INTO events(actor, action, run_id, ordinal, note)
                    VALUES (:actor,:action,:run,:ordinal,:note)"""),
               dict(actor=actor, action=action, run=run, ordinal=ordinal, note=note))


def scheduled(db):
    for key in db.scalars(text("SELECT system_key FROM schedules WHERE due<=now() FOR UPDATE SKIP LOCKED")).all():
        keys = [d.key for d in system_datasets(key) if not d.unavailable]
        run = queue_run(db, "system", key, list(latest_uploads(db, keys).values()))
        event(db, "По расписанию", run.run_id)
        db.execute(text("UPDATE schedules SET due=now()+minutes*interval '1 minute' WHERE system_key=:k"), {"k": key})


def prepare(db, run, files):
    if db.scalar(select(Issue.id).where(Issue.run_id == run.run_id, Issue.level == "error").limit(1)):
        return {"skipped": True, "reason": "Раскладка заблокирована из-за ошибок данных"}
    groups = Counter()
    sources = []
    for f in files:
        choices = ("product_type", "producttype", "currency", "cur_code", "value_date", "oper_date", "operdate")
        field = next((x for x in choices if x in f.headers), None)
        sources.append({"file": f.filename, "field": field or "все строки"})
        if field:
            values = db.scalars(select(ImportRow.values[field].astext).where(ImportRow.upload_id == f.upload_id))
            for value in values:
                groups[f.dataset_key + " / " + ((value or "").strip().upper() or "∅")] += 1
        else:
            groups[f.dataset_key] += f.row_count
    return {"groups": dict(groups), "sources": sources, "reason": f"Групп после нормализации и подсчёта строк: {len(groups)}"}


def calculate(db, run, files):
    data = db.get(Step, (run.run_id, 4)).details
    if data.get("skipped"):
        return {"skipped": True, "reason": "Расчёт заблокирован. Исправьте ошибки и запустите новую проверку."}
    service = SERVICES[run.system_key]
    simulate = db.scalar(text("SELECT count(*) FROM events WHERE run_id=:r AND action='Демо-сбой' AND NOT EXISTS (SELECT 1 FROM events WHERE run_id=:r AND action='Повтор' AND ordinal=5)"), {"r": run.run_id})
    payload = dict(run_id=str(run.run_id), service=service, groups=data["groups"], simulate=bool(simulate))
    request = Request(f"http://{service}:8000/calculate", json.dumps(payload).encode(),
                      {"Content-Type": "application/json"})
    for attempt in range(1, 4):
        try:
            with Session.begin() as audit:
                event(audit, "Запрос", run.run_id, 5, f"{service} · {attempt}")
            with urlopen(request, timeout=5) as response:
                result = json.load(response)
            if result["run_id"] != str(run.run_id) or result["service"] != service:
                raise ValueError("Response mismatch")
            event(db, "Ответ", run.run_id, 5, f"{service} · {attempt}")
            return result
        except OSError as exc:
            with Session.begin() as audit:
                event(audit, "Нет ответа", run.run_id, 5, f"{service} · {attempt} · {exc}")
            if attempt == 3:
                raise RuntimeError(f"{service} недоступен после трёх попыток") from exc
            time.sleep(attempt)
