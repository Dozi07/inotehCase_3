import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Callable

from .catalog import DATASETS


RULESET_VERSION = "1.2"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    fields: tuple[str, ...]
    condition: str
    level: str
    reason: str
    violates: Callable[[dict], bool]

    def public(self):
        return {key: value for key, value in vars(self).items() if key != "violates"}


def blank(value):
    return value is None or isinstance(value, str) and not value.strip()


def integer(value):
    return bool(re.fullmatch(r"[+-]?[0-9]+", str(value)))


def decimal(value):
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", str(value)):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


DATE_PATTERNS = {
    "compact": r"[0-9]{8}",
    "iso": r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
    "timestamp": r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?",
}


def date_value(value, formats=("compact", "iso", "timestamp")):
    text = str(value)
    try:
        for form in formats:
            if re.fullmatch(DATE_PATTERNS[form], text):
                if form == "compact":
                    return datetime.strptime(text, "%Y%m%d")
                return datetime.fromisoformat(text)
    except ValueError:
        pass
    return None


def isin(value):
    text = str(value)
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", text):
        return False
    digits = "".join(str(ord(char) - 55) if char.isalpha() else char for char in text)
    total = sum(sum(map(int, str(int(char) * (1 + index % 2)))) for index, char in enumerate(reversed(digits)))
    return total % 10 == 0


def is_code(value):
    return bool(re.fullmatch(r"[A-Z]{3}", str(value)))


class Registry:
    def __init__(self):
        self.by_dataset = {key: [] for key in DATASETS}

    def add(self, dataset, rule):
        allowed = set(DATASETS[dataset].profile["headers"]) | OPTIONAL_FIELDS.get(dataset, set())
        assert set(rule.fields) <= allowed, rule
        assert all(existing.rule_id != rule.rule_id for existing in self.by_dataset[dataset])
        self.by_dataset[dataset].append(rule)


OPTIONAL_FIELDS = {}
REGISTRY = Registry()
TRADE = "calypso_trade"
RISK = "calypso_riskmeasure_0918"
ELEMENT = "calypso_riskmeasureelement_0918"
ITEM = "calypso_rmdataitems_0918"
REPO = "calypso_repo_trades"
QUOTE = "calypso_marketdataexportreport_vtb_allcurvesquotes2"
LIVE = "calypso_mrm_qrm_pao_check_livetrades"
AMORT = "calypso_pao_mortage_amortization"
EMISSION = "cbonds_emissions"
STOCK = "cbonds_stocks"
POSITION = "calypso_vtb_securities_positions"
FORM = "f0409634"
AUCTION_CONTEXT = ("auction_id", "auction_lot_id", "auction_price_currency", "auction_price_unit", "auction_price_direction")
AUCTION_PRICES = ("auction_start_price", "auction_final_price")
OPTIONAL_FIELDS.update({
    EMISSION: set(AUCTION_CONTEXT + AUCTION_PRICES + ("auction_status",)),
    QUOTE: {"same_trading_session"},
})

PREFIX = {
    TRADE: "TRADE", RISK: "RISKMEASURE", ELEMENT: "ELEMENT", ITEM: "RMDATA",
    REPO: "REPO", QUOTE: "QUOTE", LIVE: "LIVE", AMORT: "AMORT", EMISSION: "EMISSION",
    STOCK: "STOCK", POSITION: "POSITION", FORM: "F0409634",
}


def add(key, code, fields, condition, reason, violates, level="error"):
    REGISTRY.add(key, Rule(f"{PREFIX[key]}_{code}", tuple(fields.split()), condition, level, reason, violates))


def required(key, fields):
    for field in fields.split():
        add(key, f"{field.upper()}_REQUIRED", field, "Поле заполнено", "Обязательное поле пусто",
            lambda row, f=field: blank(row[f]))


def typed(key, fields, suffix, reason, valid, level="error", missing_marker=None):
    for field in fields.split():
        add(key, f"{field.upper()}_{suffix}", field, f"{reason}, если поле заполнено",
            f"Ожидается {reason.lower()}",
            lambda row, f=field: not blank(row[f]) and row[f] != missing_marker and not valid(row[f]), level)


def ints(key, fields):
    typed(key, fields, "INTEGER", "Целое число со знаком или без знака", integer)


def numbers(key, fields):
    typed(key, fields, "DECIMAL", "Конечное десятичное число", lambda v: decimal(v) is not None)


def dates(key, fields, *formats):
    names = {"iso": "YYYY-MM-DD", "compact": "YYYYMMDD", "timestamp": "YYYY-MM-DD HH:MM:SS[.доли]"}
    typed(key, fields, "DATE", "Корректная дата в формате " + " или ".join(names[f] for f in formats),
          lambda v: date_value(v, formats) is not None)


def currencies(key, fields):
    typed(key, fields, "CURRENCY", "Трёхбуквенный валютный код", is_code)


def nonnegative(key, fields, *, reason="Значение должно быть больше или равно нулю", applicable=lambda row: True):
    for field in fields.split():
        def violates(row, f=field):
            value = decimal(row[f])
            return applicable(row) and value is not None and value < 0

        add(key, f"{field.upper()}_NONNEGATIVE", field, "Значение ≥ 0 в области применимости", reason, violates)


def comparison(key, code, left, right, value, reason, level="error"):
    def violates(row):
        first, second = value(row[left]), value(row[right])
        return first is not None and second is not None and first > second

    add(key, code, f"{left} {right}", f"{left} ≤ {right}, если оба значения разбираются", reason, violates, level)


required(TRADE, "id ispositionid producttype value_date")
ints(TRADE, "id bookid productid")
typed(TRADE, "ispositionid", "BOOLEAN", "Булево true/false", lambda v: str(v) in ("true", "false"))
dates(TRADE, "value_date tradedate tradesettledate maturitydate expirydate fxndfresetdate entereddate updatedate vtbmaturitydate processed_ts", "iso", "timestamp")
dates(TRADE, "oper_date", "compact", "iso")
numbers(TRADE, "quantity currentnotional")
currencies(TRADE, "currency tradecurrency productcurrency primcur seccur")
for field in ("tradestatus", "tradecurrency", "tradesettledate"):
    add(TRADE, f"{field.upper()}_FOR_DEAL", f"{field} ispositionid", f"{field} заполнено для ispositionid=false",
        "В обеих выгрузках сделок поле заполнено. Проверьте пропуск",
        lambda row, f=field: row["ispositionid"] == "false" and blank(row[f]), "warning")

required(RISK, "riskmeasure report oper_date")
ints(RISK, "riskmeasureelementid")
typed(RISK, "isstaticattr", "BOOLEAN", "Булево true/false", lambda v: str(v) in ("true", "false"))
dates(RISK, "oper_date", "compact", "iso")
currencies(RISK, "riskmeasureccy")

required(ELEMENT, "id name oper_date")
ints(ELEMENT, "id")
dates(ELEMENT, "oper_date", "compact", "iso")

required(ITEM, "reportref tradeid elementid value valuedate oper_date")
ints(ITEM, "reportref tradeid elementid")
numbers(ITEM, "value")
dates(ITEM, "valuedate", "iso", "timestamp")
dates(ITEM, "oper_date", "compact", "iso")

required(REPO, "trade_id product_type value_date")
ints(REPO, "trade_id")
dates(REPO, "value_date trade_date repo_start_date repo_end_date", "iso", "timestamp")
dates(REPO, "oper_date", "compact", "iso")
currencies(REPO, "trade_currency underlying_security_currency")
comparison(REPO, "DATES_ORDER", "repo_start_date", "repo_end_date", date_value,
           "Дата окончания РЕПО должна быть не раньше даты начала")
add(REPO, "DIRECTION", "repo_reverse product_type", "Для Repo и RussianRepo направление RP либо RV",
    "Для Repo и RussianRepo ожидается направление RP или RV",
    lambda row: row["product_type"] in ("Repo", "RussianRepo") and row["repo_reverse"] not in ("RP", "RV"))
numbers(REPO, "dirty_price haircut repo_current_principal vtb_repo_cashin vtb_repo_cashout coll_quantity coll_value repo_underlying_nominal repo_current_fixed_rate repo_interest_rate notional_factor")
nonnegative(REPO, "dirty_price", reason="Цена залога должна быть больше или равна нулю")
add(REPO, "HAIRCUT_RANGE", "haircut", "Ориентир 0–100 при процентном представлении",
    "Значение вне диапазона 0–100. Уточните единицы дисконта",
    lambda row: (v := decimal(row["haircut"])) is not None and not 0 <= v <= 100, "warning")

required(QUOTE, "itemtype")
for field in ("name", "quotetype", "date"):
    add(QUOTE, f"{field.upper()}_FOR_QUOTE", f"{field} itemtype", f"{field} заполнено для Quotevalue",
        "Для записи Quotevalue требуется заполненное поле",
        lambda row, f=field: row["itemtype"] == "Quotevalue" and blank(row[f]))
dates(QUOTE, "date value_date", "iso", "timestamp")
dates(QUOTE, "oper_date", "compact", "iso")
numbers(QUOTE, "ask bid mid close low high last")
comparison(QUOTE, "BID_ASK_ORDER", "bid", "ask", decimal, "Bid выше ask. Уточните семантику пары котировок", "warning")
comparison(QUOTE, "LOW_HIGH_ORDER", "low", "high", decimal, "Low выше high. Уточните семантику пары котировок", "warning")

required(LIVE, "trade_id product_id product_type tradestatus book trade_date value_date")
ints(LIVE, "trade_id product_id")
dates(LIVE, "trade_date value_date maturity_date", "iso", "timestamp")
dates(LIVE, "oper_date", "compact", "iso")
numbers(LIVE, "quantity npv npv_base")
currencies(LIVE, "trade_currency notional_currency")

required(AMORT, "calypso_id position_date value_date amortization_date")
ints(AMORT, "calypso_id")
dates(AMORT, "position_date value_date amortization_date processed_ts", "iso", "timestamp")
dates(AMORT, "oper_date", "compact", "iso")
numbers(AMORT, "amortization_contractual amortization_modelled")
for field in ("amortization_contractual", "amortization_modelled"):
    add(AMORT, f"{field.upper()}_FRACTION", field, "Ориентир 0–1 при представлении долей",
        "Значение вне диапазона 0–1. Уточните единицы амортизации",
        lambda row, f=field: (v := decimal(row[f])) is not None and not 0 <= v <= 1, "warning")

for key in (EMISSION, STOCK):
    required(key, "id operdate")
    ints(key, "id")
    dates(key, "operdate", "iso", "timestamp")
emission_numbers = "nominal_price outstanding_nominal_price announced_volume_new placed_volume remaining_outstand_amount"
numbers(EMISSION, emission_numbers)
nonnegative(EMISSION, emission_numbers)
standard_isin = r"[A-Z]{2}[A-Z0-9]{9}[0-9]"
add(EMISSION, "ISIN_CHECK_DIGIT", "isin_code", "Для стандартного ISIN корректна контрольная цифра",
    "Контрольная цифра стандартного ISIN не совпадает",
    lambda row: bool(re.fullmatch(standard_isin, str(row["isin_code"]))) and not isin(row["isin_code"]))
add(EMISSION, "ISIN_VARIANT", "isin_code", "Формат кода соответствует стандартному ISIN",
    "Формат отличается от стандартного ISIN. Уточните идентификатор выпуска",
    lambda row: not blank(row["isin_code"]) and not re.fullmatch(standard_isin, str(row["isin_code"])), "warning")
typed(EMISSION, "perpetual", "FLAG", "Признак 0 или 1", lambda v: str(v) in ("0", "1"))
dates(EMISSION, "maturity_date", "iso", "timestamp")
add(EMISSION, "PERPETUAL_MATURITY", "perpetual maturity_date", "У бессрочного выпуска нет даты погашения",
    "У бессрочного выпуска заполнена дата погашения",
    lambda row: row["perpetual"] == "1" and not blank(row["maturity_date"]), "warning")
typed(EMISSION, "currency_id", "NUMERIC_CODE", "Цифровой код", lambda v: bool(re.fullmatch(r"[0-9]+", str(v))))

stock_numbers = "nominal_price announced_volume conversion_ratio"
numbers(STOCK, stock_numbers + " free_float")
nonnegative(STOCK, stock_numbers)
typed(STOCK, "currency", "NUMERIC_CODE", "Цифровой код", lambda v: bool(re.fullmatch(r"[0-9]+", str(v))))
typed(STOCK, "isin", "ISIN_VARIANT", "ISIN или ISIN с суффиксом NEW", lambda v: isin(str(v).removesuffix("NEW")), "warning")

required(POSITION, "position_id value_date book product_type")
ints(POSITION, "position_id")
dates(POSITION, "value_date maturity_date contract_expiry trade_settle_date vtb_future_contract_ctd_maturity_date vtb_bond_coupon_next_change_date vtb_bond_nearest_offer_date next_coupon_date processed_ts", "iso", "timestamp")
dates(POSITION, "oper_date", "iso", "compact")
currencies(POSITION, "trade_currency settle_cur")
numbers(POSITION, "position_quantity quantity vtb_nominal current_notional trade_price vtb_underlying_price pricer_price_bid_vd pricer_price_ask_vd")
typed(POSITION, "vtb_strike", "DECIMAL", "Конечное десятичное число",
      lambda v: decimal(v) is not None, missing_marker="(None)")
nonnegative(POSITION, "trade_price", applicable=lambda row: row["product_type"] in ("Bond", "Equity"))

required(FORM, "adb_id adb_update_timestamp pos_date cur_name cur_code insertdate")
ints(FORM, "adb_id")
dates(FORM, "pos_date insertdate", "iso")
dates(FORM, "adb_update_timestamp", "timestamp")
codes = r"(?:[0-9]{3}|[A-Z][0-9]{2}|NET|GROSS)"
typed(FORM, "cur_code", "CODE", "Трёхзначный код, код специальной статьи или NET/GROSS",
      lambda v: bool(re.fullmatch(codes, str(v))))
typed(FORM, "cur_name", "CODE", "Буквенный код, код специальной статьи или NET/GROSS",
      lambda v: is_code(v) or bool(re.fullmatch(r"[A-Z][0-9]{2}|GROSS", str(v))))
numbers(FORM, " ".join(DATASETS[FORM].profile["headers"][5:-1]))
nonnegative(FORM, "cb_rate")
add(FORM, "RATE_FOR_CURRENCY", "cb_rate cur_code", "Для строки валюты или специальной статьи указан курс",
    "В строке валюты или специальной статьи отсутствует курс",
    lambda row: not blank(row["cur_code"]) and row["cur_code"] not in ("NET", "GROSS") and blank(row["cb_rate"]))


RULESETS = {"1.0": {key: tuple(rules) for key, rules in REGISTRY.by_dataset.items()}}


def required_when(key, field, context, condition, applies, level="warning"):
    add(key, f"{field.upper()}_{context}", field, condition,
        "В применимой записи отсутствует обязательное значение",
        lambda row: applies(row) and blank(row.get(field)), level)


def calendar(value):
    converted = date_value(value)
    return converted.date() if converted else None


def repo_product(row):
    return row["product_type"] in ("Repo", "RussianRepo")


for field in ("repo_start_date", "repo_end_date", "repo_current_principal"):
    add(REPO, f"{field.upper()}_FOR_REPO", f"{field} product_type",
        f"Для Repo и RussianRepo заполнено поле {field}",
        "Для Repo и RussianRepo требуется заполненное значение",
        lambda row, f=field: repo_product(row) and blank(row[f]))
add(REPO, "RATE_OR_INDEX", "repo_current_fixed_rate repo_rate_index product_type",
    "Для Repo или RussianRepo указана фиксированная ставка или индекс",
    "У РЕПО отсутствуют фиксированная ставка и индекс. Проверьте модель ставки",
    lambda row: repo_product(row) and blank(row["repo_current_fixed_rate"]) and blank(row["repo_rate_index"]), "warning")

for field in ("bookid", "productid", "quantity"):
    required_when(TRADE, field, "FOR_DEAL", f"Для ispositionid=false заполнено поле {field}",
                  lambda row: row["ispositionid"] == "false")
comparison(TRADE, "SETTLE_BEFORE_TRADE", "tradedate", "tradesettledate", calendar,
           "Дата расчёта раньше даты сделки. Проверьте хронологию", "warning")
for field in ("quantity", "npv", "npv_base", "trade_currency"):
    required_when(LIVE, field, "COVERAGE", f"В контрольном отчёте заполнено поле {field}", lambda row: True)
comparison(LIVE, "TRADE_AFTER_REPORT_DATE", "trade_date", "value_date", calendar,
           "Дата сделки позже деловой даты отчёта", "warning")
for left, right in (("position_date", "value_date"), ("position_date", "amortization_date")):
    comparison(AMORT, f"{right.upper()}_BEFORE_POSITION", left, right, calendar,
               "Дата предшествует дате позиции. Проверьте срез и назначение графика", "warning")

comparison(QUOTE, "BID_MID_ORDER", "bid", "mid", decimal, "Mid ниже bid", "warning")
comparison(QUOTE, "MID_ASK_ORDER", "mid", "ask", decimal, "Mid выше ask", "warning")
for field in ("last", "close"):
    add(QUOTE, f"{field.upper()}_OUTSIDE_SESSION_RANGE", f"{field} low high same_trading_session",
        f"low ≤ {field} ≤ high, если выгрузка подтверждает общую торговую сессию",
        "Котировка выходит за диапазон low–high одной торговой сессии",
        lambda row, f=field: row.get("same_trading_session") == "true"
        and (v := decimal(row[f])) is not None
        and (low := decimal(row["low"])) is not None and (high := decimal(row["high"])) is not None
        and low <= high and not low <= v <= high, "warning")

required_when(POSITION, "product_code_isin", "FOR_BOND", "У Bond указан ISIN",
              lambda row: row["product_type"] == "Bond")
add(POSITION, "PRICER_PAIR_COVERAGE", "pricer_price_bid_vd pricer_price_ask_vd product_type",
    "У обычной облигации заполнены обе цены bid и ask",
    "Для обычной облигации не хватает одной или обеих цен bid/ask. Проверьте применимость оценки",
    lambda row: row["product_type"] == "Bond"
    and (blank(row["pricer_price_bid_vd"]) or blank(row["pricer_price_ask_vd"])), "warning")
add(POSITION, "PRICER_PAIR_ONE_SIDED", "pricer_price_bid_vd pricer_price_ask_vd product_type",
    "Для остальных инструментов обе стороны указаны либо обе пусты",
    "Заполнена только одна сторона котировки. Уточните полноту оценки",
    lambda row: row["product_type"] != "Bond"
    and blank(row["pricer_price_bid_vd"]) != blank(row["pricer_price_ask_vd"]), "warning")
comparison(POSITION, "PRICER_BID_ASK_ORDER", "pricer_price_bid_vd", "pricer_price_ask_vd", decimal,
           "Цена bid выше цены ask в одном срезе оценки", "warning")

for code, left, right, reason in (
    ("PLACING_DATES_ORDER", "date_of_start_placing", "date_of_end_placing", "Начало размещения позже его окончания"),
    ("BOOK_DATES_ORDER", "book_opening_date", "book_closing_date", "Книга закрыта раньше даты открытия"),
    ("SETTLEMENT_BEFORE_PLACING", "date_of_start_placing", "settlement_date", "Дата расчёта раньше начала размещения. Проверьте принадлежность дат одному размещению"),
):
    comparison(EMISSION, code, left, right, calendar, reason, "warning")
dates(EMISSION, "date_of_start_placing date_of_end_placing book_opening_date book_closing_date settlement_date", "iso", "timestamp")
required_when(EMISSION, "maturity_date", "FOR_TERM_ISSUE", "При perpetual=0 заполнена дата погашения",
              lambda row: row["perpetual"] == "0")
for code, left, right in (
    ("OUTSTANDING_ABOVE_PLACED", "remaining_outstand_amount", "placed_volume_new"),
    ("OUTSTANDING_NOMINAL_ABOVE_NOMINAL", "outstanding_nominal_price", "nominal_price"),
    ("PLACED_ABOVE_ANNOUNCED", "placed_volume_new", "announced_volume_new"),
):
    comparison(EMISSION, code, left, right, decimal,
               "Левое значение выше правого. Сверьте единицы, транш, допвыпуски и деловую дату", "warning")
numbers(EMISSION, "placed_volume_new price_of_primary_placing cutoff_price low_yield_guidance high_yield_guidance")
comparison(EMISSION, "AUCTION_GUIDANCE_ORDER", "low_yield_guidance", "high_yield_guidance", decimal,
           "Нижняя граница диапазона доходности выше верхней", "warning")
required_when(STOCK, "currency_name", "FOR_KNOWN_CURRENCY", "Для числового кода валюты отличного от 0 указано название",
              lambda row: bool(re.fullmatch(r"0*[1-9][0-9]*", str(row["currency"]))))

CAPITAL_FIELDS = tuple(DATASETS[FORM].profile["headers"][18:25])
add(FORM, "CAPITAL_DETAILS_PARTIAL", " ".join(CAPITAL_FIELDS),
    "Блок детализации капитала либо заполнен полностью, либо пуст",
    "Заполнена только часть полей детализации капитала. Уточните применимость блока",
    lambda row: 0 < sum(blank(row[field]) for field in CAPITAL_FIELDS) < len(CAPITAL_FIELDS), "warning")
comparison(FORM, "INSERT_BEFORE_POSITION", "pos_date", "insertdate", calendar,
           "Дата записи формы раньше даты позиции", "warning")


def auction_context(row):
    auction_id, lot_id, currency, unit, direction = (row.get(field) for field in AUCTION_CONTEXT)
    return not any(blank(value) for value in (auction_id, lot_id, unit)) and is_code(currency) and direction in (
        "ascending", "descending", "unconstrained",
    )


for field in AUCTION_PRICES:
    add(EMISSION, f"{field.upper()}_DECIMAL", field, "При наличии цена является конечным десятичным числом",
        "Ожидается конечное десятичное число",
        lambda row, f=field: not blank(row.get(f)) and decimal(row[f]) is None)
add(EMISSION, "AUCTION_PRICE_CONTEXT", " ".join(AUCTION_CONTEXT + AUCTION_PRICES),
    "Перед сравнением цен явно заданы аукцион, лот, общие валюта и единица котировки, направление",
    "Сравнение цен пропущено. Проверьте аукцион, лот, общие валюту и единицу котировки, направление",
    lambda row: any(not blank(row.get(field)) for field in AUCTION_PRICES) and not auction_context(row), "warning")
add(EMISSION, "AUCTION_FINAL_PRICE_REQUIRED", "auction_status auction_id auction_lot_id auction_price_direction auction_final_price",
    "Для закрытого ценового аукциона с заданным лотом заполнена итоговая цена",
    "У закрытого ценового аукциона отсутствует итоговая цена",
    lambda row: row.get("auction_status") == "closed" and not blank(row.get("auction_id"))
    and not blank(row.get("auction_lot_id")) and row.get("auction_price_direction") in ("ascending", "descending")
    and blank(row.get("auction_final_price")), "warning")


def auction_order_violation(row):
    if not auction_context(row):
        return False
    start, final = (decimal(row.get(field)) for field in AUCTION_PRICES)
    if start is None or final is None:
        return False
    direction = row["auction_price_direction"]
    return (direction == "ascending" and start > final) or (direction == "descending" and start < final)


add(EMISSION, "AUCTION_PRICE_ORDER", " ".join(AUCTION_PRICES + AUCTION_CONTEXT),
    "Для одного аукциона и лота: start ≤ final при ascending или start ≥ final при descending",
    "Стартовая и итоговая цены противоречат заданному направлению торгов",
    auction_order_violation)

RULESETS["1.1"] = {key: tuple(rules) for key, rules in REGISTRY.by_dataset.items()}

add(POSITION, "NO_VALUATION", "position_quantity trade_price pricer_price_bid_vd pricer_price_ask_vd product_type",
    "Для ненулевой позиции по акции присутствует цена сделки или котировка",
    "Для позиции по акции нет цены сделки и обеих сторон котировки. Уточните источник оценки",
    lambda row: row["product_type"] == "Equity" and decimal(row["position_quantity"]) not in (None, 0)
    and all(blank(row[k]) for k in ("trade_price", "pricer_price_bid_vd", "pricer_price_ask_vd")), "warning")

RULESETS[RULESET_VERSION] = {key: tuple(rules) for key, rules in REGISTRY.by_dataset.items()}


def violations(key, row, version=RULESET_VERSION):
    return [rule for rule in RULESETS[version][key] if rule.violates(row)]
