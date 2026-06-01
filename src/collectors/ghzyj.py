"""上海市规划和自然资源局采集器 (ghzyj.sh.gov.cn)

追踪：
- 规划公示 (nw2268/) — 各区新项目审批、地铁站点规划
- 控制性详细规划 — 区域开发强度信号
- 信息公开 — 土地管理、基准地价

用于区域增长雷达的政策关注度和开发活动评分。
"""

import logging
import re
import time
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("collector.ghzyj")

BASE_URL = "https://ghzyj.sh.gov.cn"

SHANGHAI_DISTRICTS = [
    "黄浦", "静安", "徐汇", "长宁", "虹口", "杨浦", "普陀",
    "浦东", "闵行", "宝山", "嘉定", "松江", "青浦", "奉贤", "金山", "崇明",
]

GROWTH_ZONES = [
    "临港", "张江", "虹桥", "漕河泾", "大零号湾", "西岑", "吴淞",
    "南大", "桃浦", "金桥", "市北", "前滩", "三林", "北外滩",
    "五大新城", "长三角示范区", "东方枢纽",
]

METRO_KEYWORDS = ["地铁", "轨交", "轨道交通", "站点", "线路", "TOD"]


class GHZYJCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })

    def _get_soup(self, url: str) -> BeautifulSoup:
        resp = self.session.get(url, timeout=30)
        resp.encoding = resp.apparent_encoding
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")

    # ── 规划公示 ────────────────────────────────

    def fetch_planning_notices(self, max_pages: int = 3, max_items: int = 100) -> list[dict[str, Any]]:
        """获取近期规划公示列表（翻页），标注涉及的区和增长区"""
        notices = []

        for pg in range(max_pages):
            url = f"{BASE_URL}/nw2268/" if pg == 0 else f"{BASE_URL}/nw2268/index_{pg}.html"
            logger.info("获取规划公示: %s", url)

            try:
                soup = self._get_soup(url)
                page_count = 0

                for a in soup.select("a[href]"):
                    text = a.get_text(strip=True)
                    href = a.get("href", "")
                    if not text or len(text) < 10:
                        continue

                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"

                    # 标注涉及的行政区（匹配短名和全名）
                    districts_found = []
                    for d in SHANGHAI_DISTRICTS:
                        if d in text or f"{d}区" in text or f"{d}新" in text:
                            districts_found.append(d)

                    zones_found = [z for z in GROWTH_ZONES if z in text]
                    is_metro = any(kw in text for kw in METRO_KEYWORDS)

                    notices.append({
                        "title": text[:200],
                        "url": full_url,
                        "districts": districts_found,
                        "growth_zones": zones_found,
                        "is_metro": is_metro,
                        "source": "ghzyj_notice",
                    })
                    page_count += 1

                    if len(notices) >= max_items:
                        break

                if page_count < 5:  # 页面内容不足，停止翻页
                    break

            except Exception as e:
                logger.warning("页面 %d 获取失败: %s", pg, e)
                break

        logger.info("获取 %d 条规划公示（%d 页）", len(notices), max_pages)
        return notices

    # ── 区域提及统计 ─────────────────────────────

    def count_district_mentions(self, notices: list[dict]) -> dict[str, int]:
        """统计各区在规划公示中被提及的次数（政策关注度代理指标）"""
        counts: dict[str, int] = {d: 0 for d in SHANGHAI_DISTRICTS}
        zone_counts: dict[str, int] = {z: 0 for z in GROWTH_ZONES}

        for n in notices:
            for d in n.get("districts", []):
                counts[d] = counts.get(d, 0) + 1
            for z in n.get("growth_zones", []):
                zone_counts[z] = zone_counts.get(z, 0) + 1

        return {"districts": counts, "growth_zones": zone_counts}

    # ── 主流程 ───────────────────────────────────

    def run(self) -> dict[str, Any]:
        logger.info("=== GHZYJ Collector 开始 (dry_run=%s) ===", self.dry_run)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过采集")
            return {"notices": [], "mention_counts": {}}

        try:
            notices = self.fetch_planning_notices()
            mention_counts = self.count_district_mentions(notices)

            # 打印 Top 5
            dist_top = sorted(mention_counts["districts"].items(), key=lambda x: -x[1])[:5]
            zone_top = sorted(mention_counts["growth_zones"].items(), key=lambda x: -x[1])[:5]
            logger.info("规划热点区: %s", dist_top)
            logger.info("增长区提及: %s", zone_top)

            return {"notices": notices, "mention_counts": mention_counts}
        except Exception as e:
            logger.error("采集失败: %s", e)
            return {"notices": [], "mention_counts": {}}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    c = GHZYJCollector(dry_run=False)
    r = c.run()
    print("\n各区规划关注度 Top 5:")
    for d, cnt in sorted(r["mention_counts"]["districts"].items(), key=lambda x: -x[1])[:5]:
        print(f"  {d}: {cnt} 条")
    print("\n增长区提及 Top 5:")
    for z, cnt in sorted(r["mention_counts"]["growth_zones"].items(), key=lambda x: -x[1])[:5]:
        print(f"  {z}: {cnt} 条")
