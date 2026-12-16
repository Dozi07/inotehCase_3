from collections import Counter
from io import BytesIO
from uuid import UUID
from fastapi import HTTPException, Response
from openpyxl import Workbook
from sqlalchemy import select
from .db import Session
from .models import CheckRun, ImportRow, Issue, Step, Upload
from .rules import QUOTE, LIVE, TRADE, REPO, POSITION, blank, date_value, decimal, violations


def original(upload_id: UUID, record: int):
    with Session() as db:
        row = db.get(ImportRow, (upload_id, record))
        if not row:
            raise HTTPException(404)
        return row.values


def describe(db, file):
    counts = {field: Counter() for field in file.headers}
    broken = Counter()
    errors = warnings = 0
    for row in db.scalars(select(ImportRow.values).where(ImportRow.upload_id == file.upload_id).execution_options(yield_per=500)):
        for field, histogram in counts.items():
            value = row.get(field)
            if not blank(value) and str(value).strip() != "(None)":
                histogram[str(value)] += 1
        for rule in violations(file.dataset_key, row):
            if rule.level == "error":
                errors += 1
            else:
                warnings += 1
            broken.update(rule.fields)
    fields = {}
    for key, hist in counts.items():
        numbers = [decimal(v) for v in hist]
        numeric = bool(numbers) and None not in numbers
        fields[key] = dict(empty=file.row_count-hist.total(), distinct=len(hist), repeats=hist.total()-len(hist),
                           low=str(min(numbers) if numeric else min(hist, default="")),
                           high=str(max(numbers) if numeric else max(hist, default="")),
                           violations=broken[key], fill=round(100*hist.total()/max(1,file.row_count), 2),
                           values=list(hist) if key in ("product_type","currency","cur_code","auction_type_id") else [])
    return dict(name=file.filename, rows=file.row_count, fields=fields, columns=len(fields),
                errors=errors, warnings=warnings, empty=sum(f["empty"] for f in fields.values()))


def compare_market(db, current, previous):
    # Compare only unique business keys. Ambiguous matches must not produce findings.
    currency_keys = {LIVE: ("trade_id", "trade_currency"), REPO: ("trade_id", "trade_currency"),
                     TRADE: ("id", "tradecurrency"), POSITION: ("position_id", "trade_currency")}
    kind = current.dataset_key
    if kind != QUOTE and kind not in currency_keys:
        return []

    def index(file):
        output = {}
        for row in db.scalars(select(ImportRow.values).where(ImportRow.upload_id == file.upload_id)):
            if kind == QUOTE:
                key = tuple(row.get(k) for k in ("name", "itemtype", "quotetype", "source"))
                value = (date_value(row.get("date")), decimal(row.get("mid")))
            else:
                identifier, currency = currency_keys[kind]
                key = (row.get(identifier), row.get("value_date"))
                value = row.get(currency)
            if not any(blank(k) for k in key):
                output[key] = None if key in output else value
        return output

    old, new = index(previous), index(current)
    alerts = Counter()
    for key in old.keys() & new.keys():
        a, b = old[key], new[key]
        if not a or not b:
            continue
        if kind != QUOTE:
            if a != b:
                alerts["Изменилась валюта при том же ID и дате"] += 1
        elif None not in (*a, *b) and a[0] != b[0]:
            if a[1] == b[1]:
                alerts["Совпала средняя котировка на разных датах"] += 1
            elif a[1] and abs(b[1]-a[1]) > abs(a[1])*decimal("0.3"):
                alerts["Изменение средней котировки более чем на 30%"] += 1
    return [f"{k} · {n}" for k,n in alerts.items()]


def profile(upload_id: UUID, compare: UUID | None = None):
    with Session() as db:
        file = db.get(Upload, upload_id)
        if not file:
            raise HTTPException(404)
        query = select(Upload).where(Upload.dataset_key == file.dataset_key)
        old = db.scalar(query.where(Upload.upload_id == compare) if compare else
                        query.where(Upload.imported_at < file.imported_at).order_by(Upload.imported_at.desc()).limit(1))
        current = describe(db, file)
        previous = describe(db, old) if old else None
        alerts = []
        if previous:
            alerts.extend(compare_market(db, file, old))
            if abs(current["rows"] - previous["rows"]) > .1 * previous["rows"]:
                alerts.append("Число строк изменилось более чем на 10%")
            for key in previous["fields"].keys() - current["fields"].keys():
                alerts.append("Удалена колонка " + key)
            for key, col in current["fields"].items():
                before = previous["fields"].get(key)
                if not before:
                    alerts.append("Добавлена колонка " + key)
                    continue
                if before["fill"] - col["fill"] >= 10:
                    alerts.append(key + " · снижение заполненности от 10 п.п.")
                for value in set(col["values"]) - set(before["values"]):
                    alerts.append(key + " · новая категория " + value)
        return dict(current=current, previous=previous, alerts=alerts)


def export(run_id: UUID):
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Операция")
    with Session() as db:
        run = db.get(CheckRun, run_id)
        if not run:
            raise HTTPException(404)
        sheet.append(["ID", str(run_id), run.status, run.rules_version])
        sheet.append(["Шаг","Статус","Начало","Завершение","Комментарий"])
        for s in db.scalars(select(Step).where(Step.run_id == run_id).order_by(Step.ordinal)):
            sheet.append([s.name,s.status,str(s.started_at),str(s.ended_at),s.details.get("reason")])
        sheet = book.create_sheet("Замечания")
        sheet.append(["Источник","ID загрузки","Строка","Уровень","Правило","Причина","Значения"])
        for i in db.scalars(select(Issue).where(Issue.run_id == run_id).order_by(Issue.id).execution_options(yield_per=500)):
            sheet.append([i.dataset_key,str(i.upload_id),i.row_number,i.level,i.rule_id,i.reason,str(i.fields)])
    output = BytesIO()
    book.save(output)
    return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{run_id}.xlsx"'})
