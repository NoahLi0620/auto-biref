"""贝壳找房数据采集器 (ke.com)

通过贝壳 API 采集上海二手房微观数据：
- 小区列表（从 fangjia 页面 HTML 提取）
- 小区级别成交均价趋势 (/api/getcommunityhistory)
- 城市级聚合指标（从小区数据计算均价/中位数/样本量）
- 行政区/板块归类（基于 config/districts.yaml 映射）
- 租金估算（基于社区均价 × 全市平均租金回报率）

数据均为 JS 渲染后的 API 直调，无需 Playwright。
"""

import logging
import re
import statistics
import time
from pathlib import Path
from typing import Any

import requests
import yaml
from bs4 import BeautifulSoup

logger = logging.getLogger("collector.beike")

BASE_URL = "https://sh.ke.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

MAX_COMMUNITIES = 50  # 单次采集上限
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class BeikeCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def _get_json(self, path: str, params: dict = None) -> dict:
        url = path if path.startswith("http") else f"{BASE_URL}{path}"
        resp = self.session.get(url, params=params, timeout=30,
                               headers={"Accept": "application/json", "Referer": f"{BASE_URL}/fangjia/"})
        resp.raise_for_status()
        return resp.json()

    def _get_html(self, path: str) -> BeautifulSoup:
        url = path if path.startswith("http") else f"{BASE_URL}{path}"
        resp = self.session.get(url, timeout=30)
        resp.encoding = resp.apparent_encoding
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")

    # ── 小区列表 ──────────────────────────────────

    def fetch_communities(self) -> list[dict[str, Any]]:
        """从 fangjia 页面提取小区列表（代码 + 名称）"""
        logger.info("获取贝壳小区列表")
        soup = self._get_html("/fangjia/")

        communities = []
        seen = set()
        for a in soup.find_all("a", href=re.compile(r"/xiaoqu/\d+")):
            code_match = re.search(r"/xiaoqu/(\d+)", a.get("href", ""))
            if not code_match:
                continue
            code = code_match.group(1)
            if code in seen:
                continue
            seen.add(code)
            name = a.get_text(strip=True)
            if name and len(name) > 1 and name != "小区精选":
                communities.append({"code": code, "name": name})

        logger.info("找到 %d 个小区", len(communities))
        return communities

    # ── 小区价格趋势 ──────────────────────────────

    def fetch_community_trend(self, code: str) -> dict[str, Any]:
        """获取单个小区的价格趋势（月度均价）"""
        data = self._get_json("/api/getcommunityhistory", params={"communityCode": code})
        trends = data.get("trends") or {}
        return {
            "code": code,
            "dates": trends.get("name", []),
            "prices": trends.get("price", []),
            "amounts": trends.get("amount", []),
            "ingredient": data.get("ingredient", []),
        }

    # ── 城市级聚合 ────────────────────────────────

    def _aggregate_city(self, trends: list[dict[str, Any]]) -> dict[str, Any]:
        """从小区的当前月均价计算城市级统计量"""
        current_prices = []
        for t in trends:
            prices = t.get("prices", [])
            if prices and prices[0] and prices[0] > 0:
                current_prices.append(prices[0])

        if not current_prices:
            return {"sample_count": 0}

        return {
            "avg_price": round(statistics.mean(current_prices), 2),
            "median_price": round(statistics.median(current_prices), 2),
            "min_price": round(min(current_prices), 2),
            "max_price": round(max(current_prices), 2),
            "sample_count": len(current_prices),
        }

    # ── 板块映射 + 租金估算 ────────────────────────

    def _load_district_map(self) -> dict[str, str]:
        """从 YAML 加载小区→行政区映射"""
        path = PROJECT_ROOT / "config" / "districts.yaml"
        if not path.exists():
            return {}
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        # 反转：区→小区列表 变成 小区名→区
        mapping = {}
        for district, names in raw.get("districts", {}).items():
            for name in names:
                mapping[name] = district
        return mapping

    def _load_yield_config(self) -> dict[str, Any]:
        """加载分层租金回报率配置"""
        path = PROJECT_ROOT / "config" / "districts.yaml"
        if not path.exists():
            return {"tiered": {}, "ring_mapping": {}}
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return raw.get("rental_yield", {})

    def _get_yield_for_district(self, district: str) -> float:
        """根据行政区获取对应环线的租金回报率"""
        config = self._load_yield_config()
        ring_map = config.get("ring_mapping", {})
        tiered = config.get("tiered", {})

        for ring, districts in ring_map.items():
            if district in districts:
                return tiered.get(ring, 1.6) / 100.0
        return 0.016  # 默认中环

    def _enrich_communities(self, trends: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """给社区数据加板块标签和分层租金估算"""
        district_map = self._load_district_map()

        for t in trends:
            name = t.get("name", "")
            district = district_map.get(name, "未分类")
            t["district"] = district

            prices = t.get("prices", [])
            if prices and prices[0] and prices[0] > 0:
                yield_rate = self._get_yield_for_district(district)
                # 月租金 = 均价 × 70㎡ × 年化收益率 / 12
                estimated_monthly_rent = round(prices[0] * 70 * yield_rate / 12, 0)
                t["est_monthly_rent"] = estimated_monthly_rent
                t["est_rental_yield"] = round(yield_rate * 100, 2)

        return trends

    # ── 主流程 ────────────────────────────────────

    def run(self) -> dict[str, Any]:
        logger.info("=== Beike Collector 开始 (dry_run=%s) ===", self.dry_run)

        result: dict[str, Any] = {
            "city": {},
            "communities": [],
            "community_trends": [],
        }

        # 1. 获取小区列表
        communities = self.fetch_communities()
        result["communities"] = communities

        if self.dry_run:
            logger.info("DRY-RUN: %d 个小区待采集，跳过实际请求", len(communities))
            if communities:
                # 测试第一个小区的 API 可用性
                try:
                    trend = self.fetch_community_trend(communities[0]["code"])
                    logger.info("DRY-RUN: API 测试通过，示例小区=%s 均价=%s",
                                communities[0]["name"], trend.get("prices", [None])[0])
                except Exception as e:
                    logger.warning("DRY-RUN: API 测试失败: %s", e)
            return result

        # 2. 逐小区获取趋势
        sample = communities[:MAX_COMMUNITIES]
        for i, comm in enumerate(sample):
            try:
                trend = self.fetch_community_trend(comm["code"])
                trend["name"] = comm["name"]
                result["community_trends"].append(trend)
                if (i + 1) % 10 == 0:
                    logger.info("小区趋势进度: %d/%d", i + 1, len(sample))
                time.sleep(0.5)
            except Exception as e:
                logger.warning("小区 %s 趋势获取失败: %s", comm["code"], e)

        # 3. 板块标签 + 租金估算
        result["community_trends"] = self._enrich_communities(result["community_trends"])

        # 4. 城市级聚合
        result["city"] = self._aggregate_city(result["community_trends"])

        logger.info("=== Beike Collector 完成: 城市=%s, 小区趋势=%d ===",
                     result["city"], len(result["community_trends"]))
        return result
