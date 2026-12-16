"""Verify the live stack against the extracted Case 3 archive."""
import argparse
import csv
import io
import json
import re
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import func, select

from app.db import Session, now
from app.models import CheckRun, ImportRow, Step
from app.catalog import DATASETS
from app.rules import EMISSION, FORM, POSITION, REPO, RULESET_VERSION, TRADE

BASE = "http://frontend:8080/api"
DATA = Path("/case3_data")
COUNTS = {
    "calypso_repo_trades_202610271218.csv": 837,
    "calypso_riskmeasure_0918_202610271108.csv": 1500,
    "calypso_riskmeasureelement_0918_202610271120.csv": 1000,
    "calypso_rmdataitems_0918_202610271214.csv": 1000,
    "calypso_trade_202610271224.csv": 1000,
    "calypso_trade_202610271349.csv": 1500,
    "calypso_marketdataexportreport_vtb_allcurvesquotes2_202610271235.csv": 629,
    "calypso_mrm_qrm_pao_check_livetrades_202610271058.csv": 1187,
    "calypso_mrm_qrm_pao_check_livetrades_202610271404.csv": 1000,
    "calypso_pao_mortage_amortization_202610271034.csv": 1281,
    "cbonds_emissions_202610271414.csv": 1000,
    "cbonds_stocks_202610271422.csv": 1000,
    "f0409634_атрибутный состав.xlsx": 54,
    "calypso_vtb_securities_positions_202610271244.csv": 1948,
}


def request(path, *, data=None, content_type="application/json"):
    if isinstance(data, dict):
        data = json.dumps(data).encode()
    req = Request(BASE + path, data=data, headers={"Content-Type": content_type})
    try:
        with urlopen(req, timeout=30) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def upload(key, name, content):
    boundary = uuid4().hex
    start = ("--" + boundary + '\r\nContent-Disposition: form-data; name="dataset_key"\r\n\r\n' + key +
             "\r\n--" + boundary + '\r\nContent-Disposition: form-data; name="file"; filename="' + name +
             '"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    body = start + content + ("\r\n--" + boundary + "--\r\n").encode()
    return request("/uploads", data=body, content_type="multipart/form-data; boundary=" + boundary)


def wait_run(run_id):
    for _ in range(120):
        status, run = request("/checks/" + run_id)
        if status != 200:
            raise AssertionError((status, run))
        if run["status"] in ("failed", "completed"):
            return run
        time.sleep(0.5)
    raise AssertionError("Worker timeout for " + run_id)


def counts():
    with Session() as db:
        return dict(db.execute(select(ImportRow.upload_id, func.count()).group_by(ImportRow.upload_id)).all())


class LiveChecks(unittest.TestCase):
    def start(self, scope, **kwargs):
        status, started = request("/checks", data={"scope": scope, **kwargs})
        self.assertEqual(status, 202, started)
        run = wait_run(started["run_id"])
        self.assertEqual(run["status"], "completed", run)
        self.assertEqual(len(run["steps"]), 6 if run["system_key"] else 4)
        self.assertEqual(run["rules_version"], RULESET_VERSION)
        self.assertTrue(all(step["run_id"] == run["run_id"] for step in run["steps"]))
        self.assertTrue(all(step["duration_ms"] is not None for step in run["steps"]))
        return run

    def test_archive_import_and_cross_system_checks(self):
        self.assertEqual(request("/health"), (200, {"status": "ok"}))
        status, catalog = request("/datasets")
        self.assertEqual(status, 200)
        profiles = {item["dataset_key"]: item for item in catalog["items"]}
        stored = {}
        for file in sorted(DATA.rglob("*")):
            if file.name not in COUNTS:
                continue
            key = FORM if file.suffix == ".xlsx" else re.sub(r"_[0-9]{12}$", "", file.stem)
            status, item = upload(key, file.name, file.read_bytes())
            self.assertEqual(status, 200, item)
            self.assertEqual(item["row_count"], COUNTS[file.name])
            self.assertEqual(item["headers"], profiles[key]["headers"])
            stored[file.name] = item
        self.assertEqual(set(stored), set(COUNTS))
        db_rows = {str(key): value for key, value in counts().items()}
        self.assertEqual(sum(db_rows[item["upload_id"]] for item in stored.values()), sum(COUNTS.values()))
        print("Archive:", len(stored), "files;", sum(COUNTS.values()), "saved rows", flush=True)

        shared = next(item for item in stored.values() if item["dataset_key"] == POSITION)
        incomplete = self.start("system", system_key="limits", upload_ids=[shared["upload_id"]])
        self.assertEqual([s["status"] for s in incomplete["steps"][3:5]], ["skipped","skipped"])
        self.assertEqual(incomplete["summary"]["quality"], "errors")
        self.assertEqual(incomplete["summary"]["rows"], shared["row_count"])
        _, missing = request(f"/checks/{incomplete['run_id']}/issues?rule_id=SYSTEM_MISSING_DATASET")
        self.assertEqual(missing["total"], 5)
        self.assertTrue(all(item["row_number"] is None for item in missing["items"]))

        full_runs = {}
        archive_ids = {item["upload_id"] for item in stored.values()}
        for system in ("limits", "prudential_risk"):
            _, latest = request("/datasets")
            expected = {item["latest_upload_id"] for item in latest["items"] if system in item["systems"] and item["latest_upload_id"]}
            run = self.start("system", system_key=system)
            self.assertEqual({item["upload_id"] for item in run["files"]}, expected)
            self.assertEqual(sum(item["upload_id"] == shared["upload_id"] for item in run["files"]), 1)
            _, filtered = request(f"/uploads?system_key={system}&dataset_key={POSITION}")
            self.assertIn(shared["upload_id"], [item["upload_id"] for item in filtered["items"]])
            if any(file["upload_id"] not in archive_ids for file in run["files"]):
                archived = {item["dataset_key"]: item["upload_id"] for item in stored.values() if system in item["systems"]}
                run = self.start("system", system_key=system, upload_ids=list(archived.values()))
            self.assertEqual(run["steps"][4]["details"]["run_id"], run["run_id"])
            self.assertEqual(run["steps"][4]["details"]["rows"], run["summary"]["rows"])
            full_runs[system] = run
            print(system, run["run_id"], run["summary"], flush=True)
        limits = full_runs["limits"]
        _, demo = request("/checks", data={"scope":"system","system_key":"limits","simulate":True,
                                             "upload_ids":[f["upload_id"] for f in limits["files"]]})
        before = wait_run(demo["run_id"])
        self.assertEqual(before["status"], "failed")
        self.assertEqual(sum(e["action"]=="Нет ответа" for e in before["events"]), 3)
        path = "/checks/" + before["run_id"] + "/control/retry"
        self.assertEqual(request(path, data={})[0], 200)
        after = wait_run(before["run_id"])
        self.assertEqual(after["status"], "completed")
        self.assertEqual(before["steps"][:4], after["steps"][:4])
        self.assertEqual(after["summary"], limits["summary"])
        self.assertEqual(request(path, data={})[0], 409)
        self.assertEqual(request("/dashboard")[0], 200)
        candidates = {c["rule_id"]: c for c in limits["steps"][2]["details"]["candidates"]}
        self.assertEqual(candidates["LINK_RISKMEASURE_ELEMENT"]["common_keys"], 11)
        self.assertEqual(candidates["LINK_RMDATA_ELEMENT"]["common_keys"], 0)
        self.assertTrue(candidates["LINK_TRADE_RMDATA_SLICE"]["skipped"])
        prudential = full_runs["prudential_risk"]
        coverage = {item["rule_id"]: item for item in prudential["steps"][2]["details"]["candidates"]}
        self.assertEqual(coverage["LINK_POSITION_EMISSIONS_ISIN_COVERAGE"]["common_keys"], 0)
        self.assertEqual(coverage["LINK_POSITION_STOCKS_ISIN_COVERAGE"]["common_keys"], 5)
        _, position_prices = request(f"/checks/{prudential['run_id']}/issues?rule_id=POSITION_PRICER_PAIR_COVERAGE")
        self.assertEqual(position_prices["total"], 186)
        _, no_cutoff = request(f"/checks/{prudential['run_id']}/issues?rule_id=FILE_AUCTION_CUTOFF_COVERAGE")
        self.assertEqual(no_cutoff["total"], 1)
        self.assertIn("0 из 65", no_cutoff["items"][0]["reason"])

        _, repo_uploads = request("/uploads?dataset_key=" + REPO)
        repo_name = next(name for name in stored if name.startswith(REPO))
        repo_path = next(DATA.rglob(repo_name))
        pristine = stored[repo_name]
        rows = list(csv.reader(io.StringIO(repo_path.read_bytes().decode("utf-8-sig"), newline=""), delimiter="$"))
        before_rejections = counts()

        statuses = [
            upload(REPO, "other.csv", repo_path.read_bytes()),
            upload(REPO, repo_name, b"wrong$header\n1$2\n"),
            upload(REPO, repo_name, ("$".join(rows[0]) + '\r\n' + "$".join(rows[1]) + '\r\n"broken').encode()),
            upload(FORM, next(name for name in stored if name.startswith(FORM)), b"broken zip"),
        ]
        for (status, error), code in zip(statuses, ["UNEXPECTED_FILENAME", "MISSING_COLUMNS", "INVALID_CSV", "INVALID_XLSX"]):
            self.assertEqual(status, 422, error)
            self.assertEqual(error["detail"]["code"], code)
        self.assertEqual(statuses[2][1]["detail"]["row_number"], 3)
        _, after_rejections = request("/uploads?dataset_key=" + REPO)
        self.assertEqual(repo_uploads, after_rejections)
        self.assertEqual(counts(), before_rejections)
        status, duplicate = upload(REPO, repo_name, repo_path.read_bytes())
        self.assertEqual(status, 200)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["upload_id"], pristine["upload_id"])

        rows[11][rows[0].index("trade_id")] = ""
        rows[11][rows[0].index("dirty_price")] = "-19.75"
        rows[11][rows[0].index("repo_current_principal")] = "-25000"
        out = io.StringIO(newline="")
        csv.writer(out, delimiter="$").writerows(rows)
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = list(pool.map(lambda _: upload(REPO, repo_name, out.getvalue().encode()), range(2)))
        self.assertTrue(all(status == 200 for status, _ in writes), writes)
        altered = writes[0][1]
        self.assertEqual(altered["upload_id"], writes[1][1]["upload_id"])
        self.assertNotEqual(altered["upload_id"], pristine["upload_id"])
        self.assertEqual(next(value for key, value in counts().items() if str(key) == altered["upload_id"]), pristine["row_count"])
        check = self.start("file", upload_id=altered["upload_id"])
        self.assertEqual(check["steps"][2]["status"], "skipped")
        self.assertEqual(check["summary"]["quality"], "errors")
        _, errors = request(f"/checks/{check['run_id']}/issues?level=error")
        self.assertEqual(errors["total"], 2, errors)
        self.assertEqual({(item["row_number"], item["fields"][0]["name"], item["fields"][0]["value"]) for item in errors["items"]},
                         {(12, "trade_id", ""), (12, "dirty_price", "-19.75")})
        _, filtered = request(f"/checks/{check['run_id']}/issues?upload_id={altered['upload_id']}&column=dirty_price&rule_id=REPO_DIRTY_PRICE_NONNEGATIVE&level=error")
        self.assertEqual(filtered["total"], 1)
        _, paged = request(f"/checks/{check['run_id']}/issues?page_size=1&page=2&level=error")
        self.assertEqual((paged["total"], len(paged["items"])), (2, 1))
        _, frozen = request("/checks/" + limits["run_id"])
        self.assertEqual(frozen["files"], limits["files"])
        _, history = request("/checks")
        self.assertIn(check["run_id"], {run["run_id"] for run in history["items"]})
        print("Repo report:", check["run_id"], check["summary"], flush=True)

    def test_price_order_with_explicit_auction_schema(self):
        source = next(DATA.rglob("cbonds_emissions_202610271414.csv"))
        with source.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter="$")
            headers, sample = next(reader), next(reader)
        extras = {
            "auction_id": "0001", "auction_lot_id": "0002", "auction_price_currency": "RUB",
            "auction_price_unit": "percent_of_par", "auction_price_direction": "ascending",
            "auction_status": "closed", "auction_start_price": "100", "auction_final_price": "90",
        }
        out = io.StringIO(newline="")
        writer = csv.writer(out, delimiter="$")
        writer.writerow([*headers, *extras])
        writer.writerow([*sample, *extras.values()])
        status, stored = upload(EMISSION, "cbonds_emissions_202612090000.csv", out.getvalue().encode())
        self.assertEqual(status, 200, stored)
        run = self.start("file", upload_id=stored["upload_id"])
        _, errors = request(f"/checks/{run['run_id']}/issues?rule_id=EMISSION_AUCTION_PRICE_ORDER")
        self.assertEqual(errors["total"], 1)
        issue = errors["items"][0]
        self.assertEqual((issue["row_number"], issue["level"]), (2, "error"))
        self.assertEqual([(f["name"], f["value"]) for f in issue["fields"][:2]],
                         [("auction_start_price", "100"), ("auction_final_price", "90")])

    def test_schedule_and_cancel(self):
        from sqlalchemy import text
        from app.checks import queue_run
        from app.flow import event
        path = "/schedules/limits?minutes="
        self.assertEqual(request(path+"15", data={})[0], 200)
        try:
            self.assertTrue(any(x["system_key"]=="limits" for x in request("/dashboard")[1]["schedules"]))
            with Session.begin() as db:
                last = db.scalar(text("SELECT coalesce(max(id),0) FROM events"))
                db.execute(text("UPDATE schedules SET due=now() WHERE system_key='limits'"))
            for _ in range(40):
                with Session() as db:
                    scheduled_id = db.scalar(text("SELECT run_id FROM events WHERE id>:id AND action='По расписанию'"), {"id":last})
                if scheduled_id:
                    break
                time.sleep(.25)
            self.assertIsNotNone(scheduled_id)
            self.assertEqual(wait_run(str(scheduled_id))["status"],"completed")
        finally:
            self.assertEqual(request(path+"0", data={})[0], 200)
        with Session.begin() as db:
            run = queue_run(db,"system","limits",[])
            event(db,"Отмена",run.run_id,actor="test")
        for _ in range(30):
            _, result = request("/checks/"+str(run.run_id))
            if result["status"]=="cancelled":
                break
            time.sleep(.2)
        self.assertEqual(result["status"],"cancelled")
        self.assertTrue(all(s["status"]=="skipped" for s in result["steps"]))

    def test_abandoned_worker_run_is_closed(self):
        from datetime import timedelta
        with Session.begin() as db:
            run = CheckRun(scope="system", system_key="limits", status="running", rules_version="1.0",
                           expected=[], created_at=now(), started_at=now(), heartbeat=now() - timedelta(minutes=2))
            db.add(run)
            db.flush()
            db.add(Step(run_id=run.run_id, ordinal=1, name="Проверка состава", status="running", started_at=now()))
        recovered = wait_run(str(run.run_id))
        self.assertEqual(recovered["status"], "failed")
        self.assertEqual(recovered["steps"][0]["status"], "failed")
        self.assertIn("прервался", recovered["failure"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default=BASE)
    parser.add_argument("--data", type=Path, default=DATA)
    args = parser.parse_args()
    BASE, DATA = args.api, args.data
    unittest.main(argv=[__file__], verbosity=2)
