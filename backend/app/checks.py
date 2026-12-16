from sqlalchemy import select

from .catalog import system_datasets
from .models import CheckRun, RunFile, Step, Upload
from .rules import RULESET_VERSION


STEP_NAMES = ["Проверка состава", "Проверка строк по файлам", "Межфайловые проверки", "Формирование отчёта"]


def run_files(session, run_id):
    return session.scalars(
        select(Upload).join(RunFile, RunFile.upload_id == Upload.upload_id)
        .where(RunFile.run_id == run_id).order_by(RunFile.ordinal)
    ).all()


def latest_uploads(session, keys=None):
    stmt = select(Upload).distinct(Upload.dataset_key).order_by(
        Upload.dataset_key, Upload.imported_at.desc(), Upload.upload_id.desc()
    )
    if keys is not None:
        stmt = stmt.where(Upload.dataset_key.in_(keys))
    return {upload.dataset_key: upload for upload in session.scalars(stmt)}


def queue_run(session, scope, system_key, uploads):
    expected = [d.key for d in system_datasets(system_key)] if system_key else []
    run = CheckRun(scope=scope, system_key=system_key, expected=expected, rules_version=RULESET_VERSION)
    session.add(run)
    session.flush()
    session.add_all(
        RunFile(run_id=run.run_id, upload_id=upload.upload_id, ordinal=i)
        for i, upload in enumerate(uploads, start=1)
    )
    names = STEP_NAMES.copy()
    if system_key:
        names[3:3] = ["Раскладка данных", "Имитация · " + ("limits-service" if system_key == "limits" else "prudential-service")]
    session.add_all(
        Step(run_id=run.run_id, ordinal=i, name=name)
        for i, name in enumerate(names, start=1)
    )
    return run
