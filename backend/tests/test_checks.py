import io
import unittest
from datetime import datetime
from types import SimpleNamespace

from openpyxl import Workbook

from app.catalog import DATASETS, system_datasets
from app.importer import ImportProblem, parse_csv, parse_xlsx
from app.file_quality import FileQuality
from app.rules import EMISSION, FORM, POSITION, QUOTE, REPO, TRADE, date_value, decimal, isin, violations


def baseline(dataset):
    return dict.fromkeys(DATASETS[dataset].profile["headers"], "")


class ImportTests(unittest.TestCase):
    def test_names_are_full_matches(self):
        repo = DATASETS[REPO]
        self.assertTrue(repo.matches("calypso_repo_trades_202610271218.csv"))
        self.assertFalse(repo.matches("prefix_calypso_repo_trades_202610271218.csv"))
        self.assertFalse(repo.matches("calypso_repo_trades_202610271218.csv.backup"))
        self.assertFalse(repo.matches("calypso_repo_trades_202610271218.csv\n"))
        self.assertTrue(DATASETS["calypso_riskmeasure_0918"].matches("calypso_riskmeasure_202610271218.csv"))

    def test_bom_quotes_and_physical_lines(self):
        content = '\ufeffid$text$flag\r\n001$"одна\r\n""две"""$false\r\n002$$0\r\n'.encode()
        parsed = parse_csv(content, {"headers": ["id", "text"]})
        self.assertEqual(parsed.diagnostics["extra_columns"], ["flag"])
        self.assertEqual(parsed.rows[0]["values"], {"id": "001", "text": 'одна\r\n"две"', "flag": "false"})
        self.assertEqual(parsed.rows[1]["values"]["text"], "")
        self.assertEqual(parsed.rows[1]["values"]["flag"], "0")
        self.assertEqual([row["row_number"] for row in parsed.rows], [2, 4])

    def test_incomplete_and_duplicate_rows_are_explicit(self):
        with self.assertRaises(ImportProblem) as fail:
            parse_csv(b'id$value\r\n01$2\r\n03\r\n', {"headers": ["id", "value"]})
        self.assertEqual((fail.exception.detail["code"], fail.exception.detail["row_number"]), ("ROW_WIDTH", 3))
        with self.assertRaises(ImportProblem) as fail:
            parse_csv(b'id$id\r\n01$2\r\n', {"headers": ["id"]})
        self.assertEqual(fail.exception.detail["duplicates"], ["id"])

    def test_xlsx_preserves_coordinates_and_numeric_code_formatting(self):
        profile = DATASETS[FORM].profile
        wb = Workbook()
        wb.active.title = "dsv"
        wb.active.append(profile["headers"])
        wb.active.cell(3, 3, datetime(2026, 4, 1)).number_format = "yyyy-mm-dd"
        wb.active.cell(3, 5, 12).number_format = "000"
        wb.create_sheet("Лист1").append(["metadata"])
        content = io.BytesIO()
        wb.save(content)
        parsed = parse_xlsx(content.getvalue(), profile)
        self.assertEqual(len(parsed.rows), 1)
        self.assertEqual(parsed.rows[0]["row_number"], 3)
        self.assertEqual(parsed.rows[0]["values"]["cur_code"], "012")
        self.assertEqual(parsed.rows[0]["values"]["pos_date"], "2026-04-01")
        self.assertIsNone(parsed.rows[0]["values"]["cur_name"])
        self.assertEqual(parsed.diagnostics["metadata_sheets"], ["Лист1"])


class RuleTests(unittest.TestCase):
    def test_calendar_and_decimal_types(self):
        self.assertIsNotNone(date_value("20240229"))
        self.assertIsNotNone(date_value("2024-02-29 12:01:02.321"))
        self.assertIsNone(date_value("20230229"))
        self.assertIsNone(date_value("2024-04-31"))
        self.assertIsNone(date_value("2024-01-01 24:00:00"))
        for raw in ("nan", "Infinity", "", "2_345", False):
            self.assertIsNone(decimal(raw))
        self.assertEqual(decimal("-19.75").as_tuple().sign, 1)
        self.assertTrue(isin("US0378331005"))
        self.assertFalse(isin("US0378331004"))

    def test_repo_reports_only_business_errors(self):
        row = dict(baseline(REPO), product_type="RussianRepo", repo_reverse="RP",
                   value_date="2023-08-31", dirty_price="-19.75", repo_current_principal="-25000",
                   repo_start_date="2023-08-30", repo_end_date="2023-09-10", repo_rate_index="RUONIA")
        self.assertEqual({rule.rule_id for rule in violations(REPO, row)}, {
            "REPO_TRADE_ID_REQUIRED", "REPO_DIRTY_PRICE_NONNEGATIVE",
        })
        row.update(trade_id="-0031", dirty_price="0", repo_start_date="2023-09-10", repo_end_date="2023-09-09")
        self.assertEqual([rule.fields for rule in violations(REPO, row)], [("repo_start_date", "repo_end_date")])

    def test_position_signs_and_missing_marker(self):
        row = dict(baseline(POSITION), position_id="-1", value_date="2024-07-01", book="TEST", product_type="Bond",
                   position_quantity="-36", vtb_strike="(None)", vtb_underlying_price="-47.449", trade_price="0",
                   product_code_isin="US0378331005", pricer_price_bid_vd="-2", pricer_price_ask_vd="-1")
        self.assertFalse(violations(POSITION, row))
        self.assertEqual(sum(d.key == POSITION for d in system_datasets("limits")), 1)
        self.assertEqual(sum(d.key == POSITION for d in system_datasets("prudential_risk")), 1)

    def test_equity_valuation_only_in_new_version(self):
        row = dict(baseline(POSITION), product_type="Equity", position_quantity="2")
        code = "POSITION_NO_VALUATION"
        self.assertIn(code, {r.rule_id for r in violations(POSITION, row)})
        self.assertNotIn(code, {r.rule_id for r in violations(POSITION, row, "1.1")})
        row["trade_price"] = "0"
        self.assertNotIn(code, {r.rule_id for r in violations(POSITION, row)})

    def test_positions_need_no_trade_fields(self):
        row = dict(baseline(TRADE), id="-001", bookid="-11", productid="-0010", ispositionid="true",
                   producttype="Bond", value_date="2026-02-03", currentnotional="-2", quantity="0")
        self.assertFalse(violations(TRADE, row))
        row["ispositionid"] = "false"
        self.assertEqual(len(violations(TRADE, row)), 3)
        self.assertTrue(all(rule.level == "warning" for rule in violations(TRADE, row)))

    def test_existing_rules_version_and_repo_scope(self):
        row = dict(baseline(REPO), trade_id="33", product_type="Repo", repo_reverse="RP", value_date="2023-08-31",
                   repo_current_principal="0")
        self.assertFalse(violations(REPO, row, "1.0"))
        self.assertEqual({rule.rule_id for rule in violations(REPO, row)}, {
            "REPO_REPO_START_DATE_FOR_REPO", "REPO_REPO_END_DATE_FOR_REPO", "REPO_RATE_OR_INDEX",
        })
        row.update(product_type="SecLending", repo_reverse="")
        self.assertFalse(violations(REPO, row))

    def test_auction_requires_context_and_respects_direction(self):
        row = dict(baseline(EMISSION), id="1", operdate="2026-05-01",
                   price_of_primary_placing="100", tradings_indicative_price="80", cutoff_price="90")
        self.assertFalse(violations(EMISSION, row))
        row.update(auction_start_price="100", auction_final_price="90")
        self.assertEqual([rule.rule_id for rule in violations(EMISSION, row)], ["EMISSION_AUCTION_PRICE_CONTEXT"])
        row.update(auction_id="001", auction_lot_id="0012", auction_price_currency="RUB",
                   auction_price_unit="percent_of_par", auction_price_direction="ascending", auction_status="closed")
        self.assertEqual([rule.rule_id for rule in violations(EMISSION, row)], ["EMISSION_AUCTION_PRICE_ORDER"])
        row["auction_price_direction"] = "descending"
        self.assertFalse(violations(EMISSION, row))
        row["auction_final_price"] = ""
        self.assertEqual([rule.rule_id for rule in violations(EMISSION, row)], ["EMISSION_AUCTION_FINAL_PRICE_REQUIRED"])

    def test_quote_range_and_negative_bid_ask(self):
        row = dict(baseline(QUOTE), itemtype="Quotevalue", quotetype="Future", name="F",
                   date="2026-04-04", bid="-10", mid="-9", ask="-8", low="-12", high="-4", close="-3")
        self.assertFalse(violations(QUOTE, row))
        row["same_trading_session"] = "true"
        self.assertEqual([rule.rule_id for rule in violations(QUOTE, row)], ["QUOTE_CLOSE_OUTSIDE_SESSION_RANGE"])

    def test_file_coverage_and_duplicate_key(self):
        quality = FileQuality(QUOTE)
        row = dict(baseline(QUOTE), itemtype="Quotevalue", quotetype="Price", name="Q", source="Quote", date="2026-04-01",
                   ask="0", bid="0", mid="0", close="0", low="0", high="0", last="0")
        self.assertIsNone(quality.observe(SimpleNamespace(values=row, row_number=2, sheet=None)))
        self.assertEqual(quality.observe(SimpleNamespace(values=row, row_number=4, sheet=None)), 2)
        self.assertEqual(quality.summary(), {"comparable_quotes": 2, "equal_quotes": 2})
        self.assertEqual([code for code, _ in quality.findings()], ["FILE_QUOTE_FIELDS_IDENTICAL"])
