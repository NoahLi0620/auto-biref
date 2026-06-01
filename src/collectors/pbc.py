"""中国人民银行数据采集器 (PBOC)

采集内容：
- LPR（贷款市场报价利率）月度公告 — 1年期 + 5年期以上
- 商业性个人住房贷款加权平均利率 — 季度
- 利率政策发布 — 降息/加息公告
"""

import logging
import re
from datetime import datetime
from typing import Any, Optional

import requests
from bs4 import BeautifulSoup

from src.config import get_sources

logger = logging.getLogger("collector.pbc")

BASE_URL = "http://www.pbc.gov.cn"
LPR_INDEX = "/zhengcehuobisi/125207/125213/125440/3876551/index.html"
HOUSING_RATE_INDEX = "/zhengcehuobisi/125207/125213/125440/125838/5470606/index.html"
POLICY_INDEX = "/zhengcehuobisi/125207/125213/125440/125835/index.html"


class PBCCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )

    def _get(self, url: str) -> BeautifulSoup:
        full_url = url if url.startswith("http") else f"{BASE_URL}{url}"
        resp = self.session.get(full_url, timeout=30)
        resp.encoding = resp.apparent_encoding
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")

    # ── LPR ────────────────────────────────────────────

    def fetch_lpr_list(self) -> list[dict[str, str]]:
        """获取 LPR 公告列表"""
        logger.info("获取LPR公告列表")
        soup = self._get(LPR_INDEX)

        items = []
        for a in soup.find_all("a"):
            text = a.get_text(strip=True)
            href = a.get("href", "")
            if "贷款市场报价利率" in text and "公告" in text and "LPR" in text.upper():
                date_str = text[:10].strip()
                full_url = f"{BASE_URL}{href}" if href.startswith("/") else href
                items.append({"title": text, "url": full_url, "date": date_str, "source": "pbc_lpr"})

        logger.info("找到 %d 条LPR公告", len(items))
        return items

    def parse_lpr_announcement(self, url: str) -> dict[str, Any]:
        """解析单条 LPR 公告，提取 1Y/5Y 利率"""
        logger.info("解析LPR公告: %s", url[-60:])
        soup = self._get(url)
        body = soup.find("body")
        text = body.get_text(separator=" ", strip=True) if body else ""

        result: dict[str, Any] = {"url": url, "text": text}

        # 提取日期
        date_m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
        if date_m:
            result["date"] = f"{date_m.group(1)}-{date_m.group(2).zfill(2)}-{date_m.group(3).zfill(2)}"

        # 提取利率
        lpr_1y = re.search(r"1年期LPR[^\d]*(\d+\.?\d*)%", text)
        lpr_5y = re.search(r"5年期以上LPR[^\d]*(\d+\.?\d*)%", text)

        if lpr_1y:
            result["lpr_1y"] = float(lpr_1y.group(1))
        if lpr_5y:
            result["lpr_5y"] = float(lpr_5y.group(1))

        logger.info("LPR: 1Y=%s, 5Y=%s", result.get("lpr_1y"), result.get("lpr_5y"))
        return result

    # ── 房贷利率 ────────────────────────────────────────

    def fetch_housing_rate_list(self) -> list[dict[str, str]]:
        """获取房贷加权平均利率列表（季度）"""
        logger.info("获取房贷利率列表")
        soup = self._get(HOUSING_RATE_INDEX)

        items = []
        for a in soup.find_all("a"):
            text = a.get_text(strip=True)
            href = a.get("href", "")
            if "加权平均利率" in text and "季度" in text:
                full_url = f"{BASE_URL}{href}" if href.startswith("/") else href
                items.append({"title": text, "url": full_url, "source": "pbc_housing_rate"})

        logger.info("找到 %d 条房贷利率记录", len(items))
        return items

    def parse_housing_rate(self, url: str) -> dict[str, Any]:
        """解析单条房贷利率公告"""
        logger.info("解析房贷利率: %s", url[-60:])
        soup = self._get(url)
        body = soup.find("body")
        text = body.get_text(separator=" ", strip=True) if body else ""

        result: dict[str, Any] = {"url": url, "text": text}

        # 提取利率
        rate_m = re.search(r"加权平均利率[^\d]*(\d+\.?\d*)%", text)
        if rate_m:
            result["rate"] = float(rate_m.group(1))

        # 提取年份季度
        period_m = re.search(r"(\d{4})年第[一二三四]季度", text)
        if period_m:
            result["period"] = period_m.group(0)

        logger.info("房贷利率: period=%s, rate=%s", result.get("period"), result.get("rate"))
        return result

    # ── 主流程 ──────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        logger.info("=== PBC Collector 开始 (dry_run=%s) ===", self.dry_run)

        result: dict[str, Any] = {"lpr": [], "housing_rates": []}

        if self.dry_run:
            lpr_list = self.fetch_lpr_list()
            housing_list = self.fetch_housing_rate_list()
            logger.info("DRY-RUN: LPR %d 条, 房贷利率 %d 条待采集", len(lpr_list), len(housing_list))
            return result

        # LPR — 取最近 12 条
        lpr_list = self.fetch_lpr_list()
        for item in lpr_list[:12]:
            data = self.parse_lpr_announcement(item["url"])
            data["title"] = item["title"]
            result["lpr"].append(data)

        # 房贷利率 — 取最近 4 个季度
        housing_list = self.fetch_housing_rate_list()
        for item in housing_list[:4]:
            data = self.parse_housing_rate(item["url"])
            data["title"] = item["title"]
            result["housing_rates"].append(data)

        logger.info(
            "=== PBC Collector 完成: LPR %d 条, 房贷利率 %d 条 ===",
            len(result["lpr"]),
            len(result["housing_rates"]),
        )
        return result
