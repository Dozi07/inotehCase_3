import signal
import logging
from .flow import prepare, calculate, event, scheduled
import time
from datetime import timedelta

from openpyxl.utils import get_column_letter
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import SQLAlchemyError

from .catalog import DATASETS
from .checks import run_files
from .db import Session, now
from .file_quality import FileQuality
from .models import CheckRun, ImportRow, Issue, Step
from .rules import ELEMENT, EMISSION, ITEM, POSITION, RISK, RULESETS, STOCK, TRADE, date_value, integer, violations

LOG = logging.getLogger("worker")
RECOVERY_DELAY = timedelta(seconds=30)


def report_issue(run, dataset, rule_id, reason, *, level="warning", upload=None, source=None, fields=()):
    sheet = source.sheet if source else None
    values = []
    for field in fields:
        address = None
        if sheet and field in upload.headers:
            address = get_column_letter(upload.headers.index(field) + 1) + str(source.row_number)
        values.append({"name": field, "value": source.values.get(field), "address": address})
    return {
        "run_id": run.run_id, "dataset_key": dataset, "rule_id": rule_id, "reason": reason,
        "level": level, "upload_id": upload.upload_id if upload else None,
        "row_number": source.row_number if source else None,
        "record_number": source.record_number if source else None, "sheet": sheet, "fields": values,
    }


def composition(db, run, files):
    loaded = {f.dataset_key for f in files}
    missing = [key for key in run.expected if key not in loaded and not DATASETS[key].unavailable]
    unavailable = [key for key in run.expected if DATASETS[key].unavailable]
    for key in missing:
        db.execute(insert(Issue), [report_issue(run, key, "SYSTEM_MISSING_DATASET", "В состав проверки не вошла ожидаемая загрузка", level="error")])
    for key in unavailable:
        db.execute(insert(Issue), [report_issue(run, key, "SYSTEM_SOURCE_UNAVAILABLE", "Источник есть в справочном каталоге. В исходном комплекте отсутствует выгрузка и профиль импорта")])
    return {"files": len(files), "missing": missing, "unavailable": unavailable}


def validate_rows(db, run, files):
    checked_files = []
    for upload in files:
        quality = FileQuality(upload.dataset_key) if run.rules_version in ("1.1", "1.2") else None
        stmt = (select(ImportRow).where(ImportRow.upload_id == upload.upload_id)
                .order_by(ImportRow.record_number).execution_options(yield_per=500))
        batch = []
        checked = 0
        for row in db.scalars(stmt):
            checked += 1
            for rule in violations(upload.dataset_key, row.values, run.rules_version):
                batch.append(report_issue(run, upload.dataset_key, rule.rule_id, rule.reason,
                                          level=rule.level, upload=upload, source=row, fields=rule.fields))
            if quality is not None:
                first = quality.observe(row)
                if first is not None:
                    batch.append(report_issue(
                        run, upload.dataset_key, "FILE_CANDIDATE_KEY_REPEAT",
                        f"Кандидат в ключ повторяется в одной версии файла. Первая строка с этим ключом: {first}",
                        upload=upload, source=row, fields=quality.key_fields,
                    ))
            if len(batch) >= 500:
                db.execute(insert(Issue), batch)
                batch.clear()
        if quality is not None:
            batch.extend(
                report_issue(run, upload.dataset_key, code, reason, upload=upload)
                for code, reason in quality.findings()
            )
        if batch:
            db.execute(insert(Issue), batch)
        coverage = quality.summary() if quality is not None else {}
        checked_files.append({
            "upload_id": str(upload.upload_id), "filename": upload.filename, "rows": checked,
            **({"coverage": coverage} if coverage else {}),
        })
    return {"rows": sum(file["rows"] for file in checked_files), "files": checked_files}


def slices(db, upload, key, field):
    columns = [ImportRow.values[field].astext]
    if key:
        columns.insert(0, ImportRow.values[key].astext)
    stmt = select(*columns).where(ImportRow.upload_id == upload.upload_id).distinct()
    dates, keys = set(), set()
    for row in db.execute(stmt):
        value = date_value(row[-1])
        if value is not None:
            dates.add(value.date().isoformat())
        if key and integer(row[0]):
            keys.add(int(row[0]))
    return dates, keys


def distinct_codes(db, upload, column):
    values = db.scalars(
        select(ImportRow.values[column].astext).where(ImportRow.upload_id == upload.upload_id).distinct()
    )
    return {value for value in values if value and value.strip()}


def prudential_links(db, run, uploads):
    position = uploads.get(POSITION)
    if position is None:
        return {"skipped": True, "reason": "Покрытие ISIN пропущено: не выбрана выгрузка позиций"}
    positions = distinct_codes(db, position, "product_code_isin")
    if not positions:
        return {"skipped": True, "reason": "Покрытие ISIN пропущено: в позициях нет заполненных ISIN"}
    results = []
    for key, column, code in (
        (EMISSION, "isin_code", "LINK_POSITION_EMISSIONS_ISIN_COVERAGE"),
        (STOCK, "isin", "LINK_POSITION_STOCKS_ISIN_COVERAGE"),
    ):
        reference = uploads.get(key)
        if reference is None:
            results.append({"rule_id": code, "reason": "Покрытие пропущено: справочная выгрузка не выбрана", "skipped": True})
            continue
        codes = distinct_codes(db, reference, column)
        if key == STOCK:
            codes = {value.removesuffix("NEW") for value in codes}
        common = len(positions & codes)
        reason = (
            f"В справочнике {DATASETS[key].title} найдено {common} из {len(positions)} различных ISIN позиций. "
            "Проверьте совместимость дат срезов и состав инструментов перед контролем ссылочной целостности"
        )
        results.append({"rule_id": code, "reason": reason, "common_keys": common, "source_keys": len(positions)})
        if common < len(positions) or run.rules_version == "1.1":
            db.execute(insert(Issue), [report_issue(run, POSITION, code, reason, upload=position)])
    if all(result.get("skipped") for result in results):
        return {"skipped": True, "reason": "Для проверки покрытия ISIN нужна справочная выгрузка", "candidates": results}
    return {"candidates": results}


def cross_file(db, run, files):
    if run.scope == "file":
        return {"skipped": True, "reason": "Межфайловые связи доступны в проверке системы"}
    uploads = {f.dataset_key: f for f in files}
    if run.system_key == "prudential_risk" and run.rules_version in ("1.1", "1.2"):
        return prudential_links(db, run, uploads)
    if run.system_key != "limits":
        return {"skipped": True, "reason": "Для РР пока нет подтверждённых межфайловых ключей и срезов"}
    results = []
    for source, field, code in (
        (RISK, "riskmeasureelementid", "LINK_RISKMEASURE_ELEMENT"),
        (ITEM, "elementid", "LINK_RMDATA_ELEMENT"),
    ):
        left, right = uploads.get(source), uploads.get(ELEMENT)
        if left is None or right is None:
            reason = "Кандидат на связь пропущен. Для сравнения нужны обе выгрузки"
            results.append({"rule_id": code, "reason": reason, "skipped": True})
        else:
            left_dates, left_keys = slices(db, left, field, "oper_date")
            right_dates, right_keys = slices(db, right, "id", "oper_date")
            same_slice = bool(left_dates and left_dates == right_dates)
            common = len(left_keys & right_keys)
            unmatched = len(left_keys - right_keys)
            if same_slice:
                reason = (
                    f"{field} → {ELEMENT}.id: общих значений {common}, без совпадения {unmatched}. "
                    "Операционные даты совпадают. Требуется подтвердить ключ, версию и полноту среза"
                )
            else:
                reason = f"{field} → {ELEMENT}.id: операционные срезы несовместимы или отсутствуют"
            results.append({
                "rule_id": code, "reason": reason, "skipped": not same_slice, "common_keys": common,
                "unmatched_keys": unmatched, "source_dates": sorted(left_dates), "target_dates": sorted(right_dates),
            })
        # Unconfirmed keys are diagnostics, not referential integrity violations.
    trade, items = uploads.get(TRADE), uploads.get(ITEM)
    if trade and items:
        trade_dates, _ = slices(db, trade, None, "value_date")
        item_dates, _ = slices(db, items, None, "valuedate")
        if not trade_dates or trade_dates != item_dates:
            code = "LINK_TRADE_RMDATA_SLICE"
            reason = (
                f"Связь сделок со значениями риска пропущена. Даты сделок {', '.join(sorted(trade_dates)) or 'не определены'}, "
                f"даты значений риска {', '.join(sorted(item_dates)) or 'не определены'}"
            )
            results.append({"rule_id": code, "reason": reason, "skipped": True})
        else:
            code = "LINK_TRADE_RMDATA_UNCONFIRMED"
            reason = "Деловые даты совпадают. Ключ, версия и полнота связи сделок со значениями риска требуют подтверждения"
            results.append({"rule_id": code, "reason": reason, "skipped": True})

    if run.rules_version != "1.2":
        for candidate in results:
            source = RISK if candidate["rule_id"] == "LINK_RISKMEASURE_ELEMENT" else ITEM if candidate["rule_id"] == "LINK_RMDATA_ELEMENT" else TRADE
            db.execute(insert(Issue), [report_issue(run, source, candidate["rule_id"], candidate["reason"], upload=uploads.get(source))])
    return {"candidates": results}


def finalize(db, run, files):
    levels = dict(db.execute(select(Issue.level, func.count()).where(Issue.run_id == run.run_id)
                             .group_by(Issue.level)).all())
    errors, warnings = levels.get("error", 0), levels.get("warning", 0)
    rows = db.get(Step, (run.run_id, 2)).details["rows"]
    run.summary = {
        "rows": rows, "errors": errors, "warnings": warnings, "files": len(files),
        "quality": "errors" if errors else "warnings" if warnings else "passed",
    }
    return run.summary


HANDLERS = (composition, validate_rows, cross_file, finalize)


def fail_run(db, run, message):
    run.status = "failed"
    run.failure = message
    run.ended_at = now()
    steps = db.scalars(select(Step).where(Step.run_id == run.run_id).order_by(Step.ordinal)).all()
    active = next((step for step in steps if step.status == "running"), None)
    if active is None:
        active = next((step for step in steps if step.status == "queued"), None)
    event(db, "Сбой", run.run_id, active.ordinal if active else None, message)
    if active is not None:
        active.status = "failed"
        active.ended_at = run.ended_at
        active.details = {"reason": message}
    for step in steps:
        if step.status == "queued":
            step.status = "skipped"
            step.details = {"reason": "Выполнение остановлено из-за сбоя"}


def claim():
    with Session.begin() as db:
        scheduled(db)
        cutoff = now() - RECOVERY_DELAY
        abandoned = db.scalars(select(CheckRun).where(
            CheckRun.status == "running", CheckRun.heartbeat < cutoff,
        ).limit(25).with_for_update(skip_locked=True)).all()
        for run in abandoned:
            fail_run(db, run, "Worker прервался до окончания операции")
            LOG.warning("Recovered interrupted run_id=%s", run.run_id)
        run = db.scalar(select(CheckRun).where(CheckRun.status == "queued")
                        .order_by(CheckRun.created_at, CheckRun.run_id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = "running"
        run.started_at = run.started_at or now()
        run.heartbeat = now()
        return run.run_id


def execute_run(run_id):
    LOG.info("Started run_id=%s", run_id)
    try:
        with Session() as db:
            expanded = db.get(Step, (run_id, 6)) is not None
        handlers = (*HANDLERS[:3], prepare, calculate, finalize) if expanded else HANDLERS
        for index, handler in enumerate(handlers, start=1):
            with Session.begin() as db:
                run = db.get(CheckRun, run_id, with_for_update=True)
                if run.status != "running":
                    return
                step = db.get(Step, (run_id, index))
                if step.status != "queued":
                    continue
                if db.scalar(text("SELECT count(*) FROM events WHERE run_id=:r AND action='Отмена'"), {"r": run_id}):
                    run.status, run.ended_at = "cancelled", now()
                    for pending in db.scalars(select(Step).where(Step.run_id == run_id, Step.status == "queued")):
                        pending.status, pending.details = "skipped", {"reason": "Отменено оператором"}
                    event(db, "Отменено", run_id)
                    return
                event(db, "Начало", run_id, index, step.name)
                step.status = "running"
                step.started_at = run.heartbeat = now()
            LOG.info("run_id=%s step=%s started", run_id, step.name)
            with Session.begin() as db:
                # The row lock keeps the recovery worker away while work is in flight.
                run = db.get(CheckRun, run_id, with_for_update=True)
                if run.status != "running":
                    return
                if run.rules_version not in RULESETS:
                    raise RuntimeError("Ruleset for this run is unavailable")
                db.execute(select(func.set_config("statement_timeout", "120s", True)))
                db.execute(select(func.set_config("idle_in_transaction_session_timeout", "120s", True)))
                step = db.get(Step, (run_id, index))
                signal.alarm(120)
                try:
                    step.details = handler(db, run, run_files(db, run_id))
                finally:
                    signal.alarm(0)
                event(db, "Пропуск" if step.details.get("skipped") else "Готово", run_id, index, step.name)
                step.status = "skipped" if step.details.get("skipped") else "completed"
                step.ended_at = run.heartbeat = now()
                if index == len(handlers):
                    run.status = "completed"
                    run.ended_at = step.ended_at
            LOG.info("run_id=%s step=%s %s", run_id, step.name, step.status)
    except Exception as exc:
        LOG.exception("Execution failed run_id=%s", run_id)
        with Session.begin() as db:
            run = db.get(CheckRun, run_id, with_for_update=True)
            if run.status == "running":
                fail_run(db, run, str(exc) if isinstance(exc, (RuntimeError, TimeoutError)) else "Не удалось выполнить шаг проверки. Подробности в журнале worker")


def deadline(*_):
    raise TimeoutError("Превышено время выполнения шага (120 секунд)")


def main():
    signal.signal(signal.SIGALRM, deadline)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    while True:
        try:
            run_id = claim()
            if run_id is not None:
                execute_run(run_id)
                continue
        except SQLAlchemyError:
            LOG.exception("Database unavailable")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
