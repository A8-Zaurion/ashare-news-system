"""
抓取器注册中心 — 管理所有抓取器。
"""

import yaml
from pathlib import Path
from typing import Type

from src.采集.scrapers.base import BaseScraper
from src.采集.scrapers.cls import ClsScraper
from src.采集.scrapers.jin10 import Jin10Scraper
from src.采集.scrapers.sina import SinaFinanceScraper
from src.采集.scrapers.wallstreetcn import WallstreetcnScraper
from src.采集.scrapers.lhb import LHBScraper
from src.采集.scrapers.northflow import NorthFlowScraper
from src.采集.scrapers.cninfo import CninfoScraper
from src.采集.scrapers.eastmoney import EastmoneyScraper
from src.采集.scrapers.ths import ThsScraper
from src.采集.scrapers.xinhua import XinhuaScraper   # v2.10.40 加源
from src.采集.scrapers.cs import CsNewsScraper        # v2.10.40 加源（中证网）
from src.采集.scrapers.zqrb import ZqrbScraper        # v2.10.40 加源（证券日报）
from src.采集.scrapers.stats_gov import StatsGovScraper  # v2.10.40 加源（国家统计局）
from src.采集.scrapers.pbc import PbcScraper          # v2.10.41 加源（央行）
from src.采集.scrapers.ndrc import NdrcScraper        # v2.10.41 加源（发改委）
from src.采集.scrapers.mofcom import MofcomScraper    # v2.10.41 加源（商务部）
from src.采集.scrapers.sse import SseScraper          # v2.10.41 加源（上交所）
from src.采集.scrapers.csrc import CsrcScraper        # v2.10.41 加源（证监会）
from src.采集.scrapers.cnstock import CnstockScraper  # v2.10.41 加源（上海证券报）
from src.采集.scrapers.stcn import StcnScraper        # v2.10.42 加源（证券时报）
from src.采集.scrapers.nbd import NbdScraper          # v2.10.42 加源（每日经济新闻）
from src.采集.scrapers.mof import MofScraper          # v2.10.42 加源（财政部）
from src.采集.scrapers.nea import NeaScraper          # v2.10.42 加源（国家能源局）
from src.采集.scrapers.gov import GovScraper          # v2.10.42 加源（中国政府网）
from src.采集.scrapers.miit import MiitScraper        # v2.10.42 加源（工信部）
from src.采集.scrapers.nfra import NfraScraper        # v2.10.43 加源（金融监管总局）
from src.采集.scrapers.j21 import J21Scraper          # v2.10.43 加源（21财经）
from src.采集.scrapers.smm import SmmScraper          # v2.10.44 加源（上海有色网）
from src.采集.scrapers.moa import MoaScraper          # v2.10.44 加源（农业农村部）
from src.采集.scrapers.nhsa import NhsaScraper        # v2.10.44 加源（国家医保局）
from src.采集.scrapers.sasac import SasacScraper      # v2.10.44 加源（国资委）
from src.采集.scrapers.mysteel import MysteelScraper  # v2.10.45 加源（我的钢铁网）
from src.采集.scrapers.oilchem import OilchemScraper  # v2.10.45 加源（隆众资讯）
from src.采集.scrapers.ppi import PpiScraper          # v2.10.45 加源（生意社）
from src.采集.scrapers.caixin import CaixinScraper    # v2.10.46 加源（财新网）
from src.采集.scrapers.safe import SafeScraper        # v2.10.46 加源（国家外汇管理局）
from src.采集.scrapers.mot import MotScraper          # v2.10.46 加源（交通运输部）
from src.采集.scrapers.mee import MeeScraper          # v2.10.46 加源（生态环境部）
from src.采集.scrapers.eeo import EeoScraper          # v2.10.47 加源（经济观察网）
from src.采集.scrapers.menet import MenetScraper      # v2.10.47 加源（米内网）
from src.采集.scrapers.lswz import LswzScraper        # v2.10.47 加源（国家粮食和物资储备局）
from src.采集.scrapers.mwr import MwrScraper          # v2.10.47 加源（水利部）
from src.采集.scrapers.jjckb import JjckbScraper      # v2.10.48 加源（经济参考报）
from src.采集.scrapers.caijing import CaijingScraper  # v2.10.48 加源（财经网）
from src.采集.scrapers.ce import CeScraper            # v2.10.48 加源（中国经济网）
from src.采集.scrapers.cnipa import CnipaScraper      # v2.10.48 加源（国家知识产权局）
from src.采集.scrapers.nra import NraScraper          # v2.10.48 加源（国家铁路局）
from src.采集.scrapers.cpnn import CpnnScraper        # v2.10.48 加源（中国电力报）
from src.采集.scrapers.bjbusiness import BjbusinessScraper  # v2.10.49 加源（北京商报）
from src.采集.scrapers.qbitai import QbitaiScraper        # v2.10.86 加源（量子位·AI/机器人垂直）
from src.采集.scrapers.cena import CenaScraper        # v2.10.49 加源（中国电子报）
from src.采集.scrapers.cnpharm import CnpharmScraper  # v2.10.49 加源（中国医药报）
from src.采集.scrapers.natcm import NatcmScraper      # v2.10.49 加源（国家中医药管理局）
from src.采集.scrapers.forestry import ForestryScraper  # v2.10.49 加源（国家林草局）
from src.采集.scrapers.chinaventure import ChinaventureScraper  # v2.10.50 加源（投中网）
from src.采集.scrapers.ctei import CteiScraper        # v2.10.50 加源（中国纺织经济信息网）


_BUILTIN_SCRAPERS: dict[str, Type[BaseScraper]] = {
    "cls": ClsScraper,
    "jin10": Jin10Scraper,
    "sina": SinaFinanceScraper,
    "wallstreetcn": WallstreetcnScraper,
    "eastmoney": EastmoneyScraper,
    "ths": ThsScraper,
    "xinhua": XinhuaScraper,   # v2.10.40 加源
    "csm": CsNewsScraper,      # v2.10.40 加源
    "zqrb": ZqrbScraper,       # v2.10.40 加源
    "stats": StatsGovScraper,  # v2.10.40 加源
    "pbc": PbcScraper,         # v2.10.41 加源
    "ndrc": NdrcScraper,       # v2.10.41 加源
    "mofcom": MofcomScraper,   # v2.10.41 加源
    "sse": SseScraper,         # v2.10.41 加源
    "csrc": CsrcScraper,       # v2.10.41 加源
    "cnstock": CnstockScraper, # v2.10.41 加源
    "stcn": StcnScraper,       # v2.10.42 加源
    "nbd": NbdScraper,         # v2.10.42 加源
    "mof": MofScraper,         # v2.10.42 加源
    "nea": NeaScraper,         # v2.10.42 加源
    "gov": GovScraper,         # v2.10.42 加源
    "miit": MiitScraper,       # v2.10.42 加源
    "nfra": NfraScraper,       # v2.10.43 加源
    "j21": J21Scraper,         # v2.10.43 加源
    "smm": SmmScraper,         # v2.10.44 加源
    "moa": MoaScraper,         # v2.10.44 加源
    "nhsa": NhsaScraper,       # v2.10.44 加源
    "sasac": SasacScraper,     # v2.10.44 加源
    "mysteel": MysteelScraper, # v2.10.45 加源
    "oilchem": OilchemScraper, # v2.10.45 加源
    "100ppi": PpiScraper,      # v2.10.45 加源
    "caixin": CaixinScraper,   # v2.10.46 加源
    "safe": SafeScraper,       # v2.10.46 加源
    "mot": MotScraper,         # v2.10.46 加源
    "mee": MeeScraper,         # v2.10.46 加源
    "eeo": EeoScraper,         # v2.10.47 加源
    "menet": MenetScraper,     # v2.10.47 加源
    "lswz": LswzScraper,       # v2.10.47 加源
    "mwr": MwrScraper,         # v2.10.47 加源
    "jjckb": JjckbScraper,     # v2.10.48 加源
    "caijing": CaijingScraper, # v2.10.48 加源
    "ce": CeScraper,           # v2.10.48 加源
    "cnipa": CnipaScraper,     # v2.10.48 加源
    "nra": NraScraper,         # v2.10.48 加源
    "cpnn": CpnnScraper,       # v2.10.48 加源
    "qbitai": QbitaiScraper,   # v2.10.86 加源（量子位：物理AI/世界模型/具身智能/芯片）
    "bjbusiness": BjbusinessScraper,  # v2.10.49 加源
    "cena": CenaScraper,       # v2.10.49 加源
    "cnpharm": CnpharmScraper, # v2.10.49 加源
    "natcm": NatcmScraper,     # v2.10.49 加源
    "forestry": ForestryScraper,  # v2.10.49 加源
    "chinaventure": ChinaventureScraper,  # v2.10.50 加源
    "ctei": CteiScraper,       # v2.10.50 加源
    "lhb": LHBScraper,
    "northflow": NorthFlowScraper,
    "cninfo": CninfoScraper,
}


class ScraperRegistry:
    """抓取器注册中心。"""

    def __init__(self, config_path: str | None = None):
        if config_path is None:
            config_path = str(Path(__file__).parent.parent.parent.parent / "src/配置" / "sources.yaml")
        with open(config_path, "r", encoding="utf-8") as f:
            self._config = yaml.safe_load(f)
        self._scrapers: list[BaseScraper] = []
        self._scraper_map: dict[str, BaseScraper] = {}

    def create_all(self) -> list[BaseScraper]:
        """根据配置创建所有已启用的抓取器。"""
        sources = self._config.get("sources", {})
        for source_key, source_config in sources.items():
            if not source_config.get("enabled", True):
                continue
            scraper_cls = _BUILTIN_SCRAPERS.get(source_key)
            if scraper_cls is None:
                continue
            scraper = scraper_cls()
            for key in ("poll_interval_trading", "poll_interval_after_hours", "max_retries", "timeout"):
                if key in source_config:
                    setattr(scraper, key, source_config[key])
            self._scrapers.append(scraper)
            self._scraper_map[source_key] = scraper
        return self._scrapers

    def get_all(self) -> list[BaseScraper]:
        return self._scrapers

    def get(self, source_id: str) -> BaseScraper | None:
        return self._scraper_map.get(source_id)
