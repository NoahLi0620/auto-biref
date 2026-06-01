"""上海市发改委采集器 (fgw.sh.gov.cn)

抓取五年规划、专项规划、政策文件等战略级文档。
这些是信号最强的政策事件来源。
"""

import logging
import re
from datetime import datetime
from typing import Any, Optional

import requests
from bs4 import BeautifulSoup

from src.storage.database import get_connection

logger = logging.getLogger("collector.fgw")

BASE_URL = "https://fgw.sh.gov.cn"

# 发改委页面栏目
PAGES = {
    "five_year_plans": "/fgw_wngh/index.html",       # 五年规划
    "special_plans": "/sswghgy_zxghwb/index.html",    # 专项规划
    "policies": "/fgw_zc/index.html",                 # 政策文件
}

# 标题→政策类型映射
TITLE_CATEGORY_MAP = [
    (["临港", "新片区", "自贸"], "NATIONAL_ZONE"),
    (["虹桥", "国际开放枢纽"], "NATIONAL_ZONE"),
    (["张江", "科学城", "科创中心", "科技创新"], "SCIENCE_PLATFORM"),
    (["住房", "房地产"], "NEW_TOWN_PLAN"),
    (["交通", "轨道", "地铁", "轨交"], "METRO_APPROVAL"),
    (["产业", "制造业", "集成电路", "生物医药", "人工智能"], "INDUSTRIAL_ANCHOR"),
    (["新城", "城市规划", "城市总体"], "NEW_TOWN_PLAN"),
    (["教育", "学校"], "SCHOOL_RELOCATION"),
    (["医疗", "卫生", "医院"], "HOSPITAL_BRANCH"),
    (["金融", "金融中心"], "INDUSTRIAL_ANCHOR"),
    (["能源", "资源", "生态", "环境"], "REGULATION"),
    (["数字化", "数字经济", "数据"], "INDUSTRIAL_ANCHOR"),
]


class FGWCollector:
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

    def _classify_by_title(self, title: str) -> str:
        for keywords, category in TITLE_CATEGORY_MAP:
            for kw in keywords:
                if kw in title:
                    return category
        return "NEW_TOWN_PLAN"  # 大多数规划文件属于此类

    def _extract_date_from_url(self, url: str) -> Optional[str]:
        m = re.search(r"/(\d{8})/", url)
        if m:
            d = m.group(1)
            return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        return None

    def _extract_document_number(self, text: str) -> Optional[str]:
        m = re.search(r"沪府[办]?(?:发|规)[〔（(]\d{4}[〕）)]\d+号", text)
        if m:
            return m.group(0)
        m = re.search(r"国[办]?发[〔（(]\d{4}[〕）)]\d+号", text)
        if m:
            return m.group(0)
        return None

    def _compute_signal_strength(self, category: str, is_15th: bool) -> int:
        """Compute signal strength based on category and plan level"""
        base = {
            "NATIONAL_ZONE": 5,
            "METRO_APPROVAL": 4,
            "METRO_CONSTRUCTION": 4,
            "SCIENCE_PLATFORM": 4,
            "INDUSTRIAL_ANCHOR": 4,
            "NEW_TOWN_PLAN": 3,
            "PURCHASE_POLICY": 5,
            "SCHOOL_RELOCATION": 3,
            "HOSPITAL_BRANCH": 3,
            "INFRASTRUCTURE": 4,
            "REGULATION": 2,
        }.get(category, 3)
        if is_15th:
            base += 1
        return min(5, base)

    def fetch_plans(self) -> list[dict[str, Any]]:
        """抓取五年规划和专项规划"""
        events = []

        for page_name, page_path in PAGES.items():
            url = f"{BASE_URL}{page_path}"
            logger.info("抓取: %s", url)

            try:
                soup = self._get_soup(url)
                for a in soup.select("a[href]"):
                    title = a.get_text(strip=True)
                    href = a.get("href", "")
                    if not title or len(title) < 15:
                        continue

                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    pub_date = self._extract_date_from_url(full_url)

                    # 确定发布层级
                    if "临港" in title or "虹桥" in title:
                        issuer_level = 3  # 市级重点规划
                        issuer_name = "上海市人民政府"
                    elif "国务院" in title or "国家" in title:
                        issuer_level = 1
                        issuer_name = "国务院"
                    elif "发改委" in title or "经信委" in title:
                        issuer_level = 4
                        issuer_name = "上海市发展和改革委员会"
                    else:
                        issuer_level = 3
                        issuer_name = "上海市人民政府"

                    category = self._classify_by_title(title)
                    is_15th = "十五五" in title
                    signal_strength = self._compute_signal_strength(category, is_15th)

                    events.append({
                        "publish_date": pub_date,
                        "effective_date": None,
                        "issuer_level": issuer_level,
                        "issuer_name": issuer_name,
                        "document_title": title[:200],
                        "document_url": full_url,
                        "policy_category": category,
                        "signal_strength": signal_strength,
                        "is_binding": 0 if "纲要" in title or "规划" in title else 1,
                        "source_system": f"fgw_{page_name}",
                    })

            except Exception as e:
                logger.error("抓取失败 %s: %s", page_name, e)

        logger.info("发改委采集: %d 条规划文件", len(events))
        return events

    def run(self) -> dict[str, Any]:
        logger.info("=== FGW Collector 开始 (dry_run=%s) ===", self.dry_run)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过采集")
            return {"events": [], "inserted": 0}

        events = self.fetch_plans()

        if not events:
            return {"events": [], "inserted": 0}

        # 入库
        conn = get_connection()
        inserted = 0
        for e in events:
            try:
                # 去重
                existing = conn.execute(
                    "SELECT event_id FROM policy_events WHERE document_url=?",
                    (e["document_url"],)
                ).fetchone()
                if existing:
                    continue

                conn.execute(
                    """INSERT INTO policy_events
                       (publish_date, effective_date, issuer_level, issuer_name,
                        document_title, document_url, policy_category,
                        signal_strength, is_binding, source_system)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        e["publish_date"], e["effective_date"], e["issuer_level"],
                        e["issuer_name"], e["document_title"], e["document_url"],
                        e["policy_category"], e["signal_strength"], e["is_binding"],
                        e["source_system"],
                    ),
                )
                inserted += 1
            except Exception as ex:
                logger.warning("入库失败: %s", ex)

        conn.commit()
        conn.close()

        logger.info("=== FGW Collector 完成: %d 条入库 ===", inserted)
        return {"events": events, "inserted": inserted}


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    from src.storage.database import init_db
    init_db()

    c = FGWCollector(dry_run=args.dry_run)
    r = c.run()
    print(f"\n入库: {r['inserted']} 条")
    if r["events"]:
        for e in r["events"][:5]:
            print(f"  [{e['policy_category']}] {e['document_title'][:80]}")
