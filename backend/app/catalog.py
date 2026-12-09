import json
import re
from dataclasses import dataclass
from pathlib import Path


SYSTEMS = {
    "limits": "Контроль лимитов рыночного риска торговой книги",
    "prudential_risk": "Оперативный расчёт пруденциального рыночного риска",
}
LIMITS = ("limits",)
PRUDENTIAL = ("prudential_risk",)
SHARED = tuple(SYSTEMS)
PROFILES = json.loads(Path(__file__).with_name("profiles.json").read_text(encoding="utf-8"))
PROFILE_VERSION = "1.0"


@dataclass(frozen=True)
class Dataset:
    key: str
    title: str
    systems: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    unavailable: bool = False

    @property
    def format(self):
        return "xlsx" if self.key == "f0409634" else "csv"

    @property
    def pattern(self):
        names = "|".join(re.escape(name) for name in (self.key, *self.aliases))
        if self.format == "xlsx":
            return r"f0409634_атрибутный состав\.xlsx"
        return rf"(?:{names})(?:_[0-9]{{12}})?\.csv"

    @property
    def profile(self):
        return PROFILES.get(self.key, {})

    @property
    def example(self):
        if self.format == "xlsx":
            return "f0409634_атрибутный состав.xlsx"
        return f"{self.key}_YYYYMMDDHHMM.csv"

    def matches(self, filename):
        return re.fullmatch(self.pattern, filename, flags=re.IGNORECASE | re.ASCII) is not None


DATASETS = {d.key: d for d in (
    Dataset("calypso_trade", "Сделки Calypso", LIMITS),
    Dataset("calypso_riskmeasure_0918", "Меры риска", LIMITS, ("calypso_riskmeasure",)),
    Dataset("calypso_riskmeasureelement_0918", "Справочник элементов риска", LIMITS, ("calypso_riskmeasureelement",)),
    Dataset("calypso_rmdataitems_0918", "Значения мер риска", LIMITS, ("calypso_rmdataitems",)),
    Dataset("calypso_repo_trades", "Сделки РЕПО", LIMITS),
    Dataset("calypso_marketdataexportreport_vtb_cmdtycurvesund", "Товарные кривые", LIMITS, unavailable=True),
    Dataset("calypso_marketdataexportreport_vtb_allcurvesquotes2", "Кривые и котировки", PRUDENTIAL, ("calypso_marketdataexportreport_vtb_allcurvesquotes",)),
    Dataset("calypso_mrm_qrm_pao_check_livetrades", "Контрольный отчёт по сделкам", PRUDENTIAL),
    Dataset("calypso_pao_mortage_amortization", "График амортизации", PRUDENTIAL),
    Dataset("cbonds_emissions", "Справочник выпусков Cbonds", PRUDENTIAL),
    Dataset("cbonds_stocks", "Справочник акций Cbonds", PRUDENTIAL),
    Dataset("f0409634", "Пример формы 0409634", PRUDENTIAL),
    Dataset("calypso_vtb_securities_positions", "Позиции по ценным бумагам", SHARED),
)}


def system_datasets(system_key):
    return [d for d in DATASETS.values() if system_key in d.systems]
