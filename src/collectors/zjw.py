"""上海市住建委数据采集器 (ZJW)

聚焦一手政策数据——监测房产市场相关政策/规范性文件的发布。
不做统计数据处理（Zjw 的统计数据引自上海统计年鉴，二手数据）。
"""

import logging
import re
from datetime import datetime
from typing import Any

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("collector.zjw")

BASE_URL = "https://zjw.sh.gov.cn"

# 房产相关关键词（用于过滤相关政策）
HOUSING_KEYWORDS = [
    "住房", "房产", "商品房", "保障房", "公积金", "限购", "购房",
    "租赁住房", "住宅", "物业", "拆迁", "旧区改造", "城中村",
    "房地产市场", "房价", "预售", "网签", "二手房", "存量房",
    "房地产开发", "建设工程", "绿色建筑", "装修",
]


class ZJWCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        )

    def _get(self, path: str) -> BeautifulSoup:
        url = path if path.startswith("http") else f"{BASE_URL}{path}"
        resp = self.session.get(url, timeout=30)
        resp.encoding = resp.apparent_encoding
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")

    def _is_housing_related(self, title: str) -> bool:
        return any(kw in title for kw in HOUSING_KEYWORDS)

    # ── 通知公告 ────────────────────────────────────

    def fetch_notices(self) -> list[dict[str, str]]:
        """获取通知公告列表，筛选房产相关"""
        logger.info("获取住建委通知公告")
        soup = self._get("/tzgg/index.html")
        items = []
        for a in soup.find_all("a"):
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if not title or len(title) < 10:
                continue
            if not self._is_housing_related(title):
                continue
            full_url = f"{BASE_URL}{href}" if href.startswith("/") else href
            items.append({"title": title, "url": full_url, "source": "zjw_notice"})
        logger.info("找到 %d 条房产相关通知", len(items))
        return items

    # ── 政策文件 ────────────────────────────────────

    def fetch_policy_docs(self) -> list[dict[str, str]]:
        """获取政策文件列表"""
        logger.info("获取住建委政策文件")
        soup = self._get("https://zjw.sh.gov.cn/zcwj2020/index.html")
        items = []
        # 政策页面可能通过JS加载，尝试多种选择器
        for a in soup.find_all("a"):
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if not title or len(title) < 10:
                continue
            if not self._is_housing_related(title):
                continue
            full_url = f"{BASE_URL}{href}" if href.startswith("/") else href
            items.append({"title": title, "url": full_url, "source": "zjw_policy"})
        logger.info("找到 %d 条房产相关政策文件", len(items))
        return items

    # ── 规范性文件 ──────────────────────────────────

    def fetch_regulations(self) -> list[dict[str, str]]:
        """获取规范性文件列表"""
        logger.info("获取住建委规范性文件")
        soup = self._get("/gfxwj/index.html")
        items = []
        for a in soup.find_all("a"):
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if not title or len(title) < 10:
                continue
            if not self._is_housing_related(title):
                continue
            full_url = f"{BASE_URL}{href}" if href.startswith("/") else href
            items.append({"title": title, "url": full_url, "source": "zjw_regulation"})
        logger.info("找到 %d 条房产相关规范性文件", len(items))
        return items

    # ── 主流程 ──────────────────────────────────────

    def run(self) -> dict[str, Any]:
        logger.info("=== ZJW Collector 开始 (dry_run=%s) ===", self.dry_run)

        result: dict[str, Any] = {
            "notices": [],
            "policies": [],
            "regulations": [],
        }

        if self.dry_run:
            notices = self.fetch_notices()
            policies = self.fetch_policy_docs()
            regulations = self.fetch_regulations()
            logger.info(
                "DRY-RUN: 通知 %d, 政策 %d, 规范性文件 %d",
                len(notices),
                len(policies),
                len(regulations),
            )
            return result

        result["notices"] = self.fetch_notices()
        result["policies"] = self.fetch_policy_docs()
        result["regulations"] = self.fetch_regulations()

        total = len(result["notices"]) + len(result["policies"]) + len(result["regulations"])
        logger.info("=== ZJW Collector 完成: 共 %d 条 ===", total)
        return result
