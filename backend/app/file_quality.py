from collections import Counter

from .rules import AMORT, ELEMENT, EMISSION, FORM, LIVE, POSITION, QUOTE, STOCK, TRADE, blank, decimal


DUPLICATE_KEYS = {
    TRADE: ("id", "ispositionid", "value_date"),
    LIVE: ("trade_id", "value_date"),
    AMORT: ("calypso_id", "position_date", "value_date", "amortization_date"),
    FORM: ("pos_date", "cur_code"),
    QUOTE: ("name", "itemtype", "quotetype", "date", "source"),
    POSITION: ("position_id", "value_date"),
    EMISSION: ("id", "operdate"),
    STOCK: ("id", "operdate"),
    ELEMENT: ("id", "oper_date"),
}
QUOTE_FIELDS = ("ask", "bid", "mid", "close", "low", "high", "last")
AUCTION_COVERAGE_FIELDS = (
    "price_of_primary_placing", "cutoff_price", "date_of_start_placing", "date_of_end_placing",
    "book_opening_date", "book_closing_date", "placed_volume_new",
)


class FileQuality:
    def __init__(self, dataset_key):
        self.dataset_key = dataset_key
        self.key_fields = DUPLICATE_KEYS.get(dataset_key, ())
        self.first_occurrence = {}
        self.total = 0
        self.comparable_quotes = 0
        self.equal_quotes = 0
        self.auction_rows = 0
        self.auction_fills = Counter()
        self.legacy_volume = 0
        self.new_volume = 0

    def observe(self, source):
        row = source.values
        self.total += 1
        if self.dataset_key == QUOTE:
            prices = [decimal(row[field]) for field in QUOTE_FIELDS]
            if None not in prices:
                self.comparable_quotes += 1
                self.equal_quotes += len(set(prices)) == 1
        if self.dataset_key == EMISSION:
            self.legacy_volume += not blank(row["placed_volume"])
            self.new_volume += not blank(row["placed_volume_new"])
            if not blank(row["auction_type_id"]):
                self.auction_rows += 1
                self.auction_fills.update(field for field in AUCTION_COVERAGE_FIELDS if not blank(row[field]))

        key = tuple(row[field] for field in self.key_fields)
        if key and not any(blank(value) for value in key):
            first = self.first_occurrence.setdefault((source.sheet, key), source.row_number)
            if first != source.row_number:
                return first
        return None

    def summary(self):
        if self.dataset_key == QUOTE and self.comparable_quotes:
            return {"comparable_quotes": self.comparable_quotes, "equal_quotes": self.equal_quotes}
        if self.dataset_key == EMISSION and self.auction_rows:
            return {
                "auction_rows": self.auction_rows,
                "auction_fills": {field: self.auction_fills[field] for field in AUCTION_COVERAGE_FIELDS},
            }
        return {}

    def findings(self):
        if self.comparable_quotes and self.equal_quotes == self.comparable_quotes:
            yield (
                "FILE_QUOTE_FIELDS_IDENTICAL",
                f"Во всех сопоставимых строках ({self.comparable_quotes} из {self.total}) "
                "семь полей котировок имеют одинаковое значение. Проверьте происхождение полей",
            )
        if self.auction_rows:
            filled = self.auction_fills["cutoff_price"]
            if filled < self.auction_rows:
                yield (
                    "FILE_AUCTION_CUTOFF_COVERAGE",
                    f"Цена отсечения заполнена у {filled} из {self.auction_rows} выпусков с типом аукциона. "
                    "Применимость цены отсечения зависит от типа аукциона",
                )
        if self.dataset_key == EMISSION and not self.legacy_volume and self.new_volume:
            yield (
                "FILE_PLACED_VOLUME_LEGACY_EMPTY",
                f"Поле placed_volume пусто во всех {self.total} строках. "
                f"Поле placed_volume_new заполнено в {self.new_volume} строках",
            )
