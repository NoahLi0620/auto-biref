"""事件→板块自动关联引擎

基于规则将 policy_events 与 blocks 建立多对多映射。
匹配策略（多层递进）：
1. 精确板块名匹配 — 标题/内容中直接出现板块名
2. 增长区→板块映射 — 从 growth_zones.yaml 中查增长区覆盖的板块
3. 地铁线路→板块映射 — 从 metro_construction.yaml 中查线路覆盖的板块
4. 行政区→板块映射 — 对只提到行政区的事件，覆盖其下所有板块

输出：event_block_mapping 表（含 relevance_score、impact_direction）
"""

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from src.storage.database import get_connection

logger = logging.getLogger("analysis.event_block_matcher")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

SHANGHAI_DISTRICTS = [
    "黄浦", "静安", "徐汇", "长宁", "虹口", "杨浦", "普陀",
    "浦东", "闵行", "宝山", "嘉定", "松江", "青浦", "奉贤", "金山", "崇明",
]


def _load_growth_zones() -> dict:
    path = PROJECT_ROOT / "config" / "growth_zones.yaml"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return raw.get("growth_zones", {})
    return {}


def _load_metro_config() -> dict:
    path = PROJECT_ROOT / "config" / "metro_construction.yaml"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return raw.get("metro_lines", {})
    return {}


def _match_blocks_by_name(conn: sqlite3.Connection, event_id: int, title: str, content: str = "") -> int:
    """策略1: 精确板块名匹配 — 在标题和内容中搜索板块名"""
    c = conn.cursor()
    matched = 0

    blocks = c.execute("SELECT block_id, block_name, district_name FROM blocks").fetchall()
    search_text = f"{title} {content}"

    for block in blocks:
        block_name = block["block_name"]
        if block_name in search_text:
            # 板块直接提及 → 高相关性
            relevance = 0.9 if block_name in title else 0.7
            try:
                c.execute(
                    """INSERT OR IGNORE INTO event_block_mapping
                       (event_id, block_id, relevance_score, impact_direction,
                        mention_count, tagged_by, confidence)
                       VALUES (?, ?, ?, 1, 1, 'rule', ?)""",
                    (event_id, block["block_id"], relevance, relevance),
                )
                matched += 1
            except Exception:
                pass

    return matched


def _match_zones_to_blocks(conn: sqlite3.Connection, event_id: int, title: str) -> int:
    """策略2: 增长区名→板块映射"""
    c = conn.cursor()
    matched = 0
    zones = _load_growth_zones()

    for zone_name, zone_info in zones.items():
        if zone_name in title:
            # 获取该增长区覆盖的行政区
            districts = zone_info.get("districts", [])
            tier = zone_info.get("tier", 3)
            relevance = 0.8 if tier == 1 else 0.6

            for d in districts:
                blocks = c.execute(
                    "SELECT block_id FROM blocks WHERE district_name=?",
                    (d,)
                ).fetchall()
                for b in blocks:
                    try:
                        c.execute(
                            """INSERT OR IGNORE INTO event_block_mapping
                               (event_id, block_id, relevance_score, impact_direction,
                                mention_count, tagged_by, confidence)
                               VALUES (?, ?, ?, 1, 1, 'rule', ?)""",
                            (event_id, b["block_id"], relevance, relevance),
                        )
                        matched += 1
                    except Exception:
                        pass
            break  # 一个事件最多匹配一个增长区

    return matched


def _match_metro_to_blocks(conn: sqlite3.Connection, event_id: int, title: str) -> int:
    """策略3: 地铁线路→板块映射"""
    c = conn.cursor()
    matched = 0
    metro = _load_metro_config()

    for line_name, line_info in metro.items():
        # 匹配线路名或编号
        line_num = re.search(r"\d+", line_name)
        line_patterns = [line_name]
        if line_num:
            line_patterns.append(f"{line_num.group()}号线")

        is_matched = False
        for pat in line_patterns:
            if pat in title:
                is_matched = True
                break

        if not is_matched:
            continue

        districts = line_info.get("districts", [])
        for d in districts:
            blocks = c.execute(
                "SELECT block_id FROM blocks WHERE district_name=?",
                (d,)
            ).fetchall()
            for b in blocks:
                try:
                    c.execute(
                        """INSERT OR IGNORE INTO event_block_mapping
                           (event_id, block_id, relevance_score, impact_direction,
                            mention_count, tagged_by, confidence)
                           VALUES (?, ?, ?, 1, 1, 'rule', 0.75)""",
                        (event_id, b["block_id"], 0.75),
                    )
                    matched += 1
                except Exception:
                    pass

    return matched


def _match_district_to_blocks(conn: sqlite3.Connection, event_id: int, title: str) -> int:
    """策略4: 行政区→板块兜底匹配（仅在没有更精确匹配时使用）"""
    c = conn.cursor()
    matched = 0

    for d in SHANGHAI_DISTRICTS:
        if d in title or f"{d}区" in title or f"{d}新" in title:
            blocks = c.execute(
                "SELECT block_id FROM blocks WHERE district_name=?",
                (d,)
            ).fetchall()
            for b in blocks:
                try:
                    c.execute(
                        """INSERT OR IGNORE INTO event_block_mapping
                           (event_id, block_id, relevance_score, impact_direction,
                            mention_count, tagged_by, confidence)
                           VALUES (?, ?, ?, 1, 1, 'rule', 0.5)""",
                        (event_id, b["block_id"], 0.5),
                    )
                    matched += 1
                except Exception:
                    pass

    return matched


def _match_shanghai_wide(conn: sqlite3.Connection, event_id: int) -> int:
    """策略5: 全市性政策→覆盖所有板块（最低相关性）"""
    c = conn.cursor()
    matched = 0

    all_blocks = c.execute("SELECT block_id FROM blocks").fetchall()
    for b in all_blocks:
        try:
            c.execute(
                """INSERT OR IGNORE INTO event_block_mapping
                   (event_id, block_id, relevance_score, impact_direction,
                    mention_count, tagged_by, confidence)
                   VALUES (?, ?, ?, 1, 1, 'rule', 0.3)""",
                (event_id, b["block_id"], 0.3),
            )
            matched += 1
        except Exception:
            pass

    return matched


def match_all() -> dict[str, int]:
    """对所有未标注的 policy_events 运行匹配引擎"""
    conn = get_connection()
    c = conn.cursor()

    # 获取尚未标注的事件
    events = c.execute(
        """SELECT event_id, document_title, document_full_text, policy_category
           FROM policy_events
           WHERE event_id NOT IN (
               SELECT DISTINCT event_id FROM event_block_mapping
           )
           ORDER BY publish_date DESC"""
    ).fetchall()

    if not events:
        logger.info("所有事件已标注，无需重复运行")
        conn.close()
        return {"total": 0, "matched": 0, "strategy1": 0, "strategy2": 0, "strategy3": 0, "strategy4": 0, "strategy5": 0}

    stats = {"total": len(events), "matched": 0, "strategy1": 0, "strategy2": 0, "strategy3": 0, "strategy4": 0, "strategy5": 0}

    for event in events:
        eid = event["event_id"]
        title = event["document_title"] or ""
        content = event["document_full_text"] or ""
        category = event["policy_category"]

        # 按优先级运行各策略
        s1 = _match_blocks_by_name(conn, eid, title, content)
        stats["strategy1"] += 1 if s1 > 0 else 0

        if s1 == 0:
            s2 = _match_zones_to_blocks(conn, eid, title)
            stats["strategy2"] += 1 if s2 > 0 else 0
            if s2 == 0:
                s3 = _match_metro_to_blocks(conn, eid, title)
                stats["strategy3"] += 1 if s3 > 0 else 0
                if s3 == 0:
                    s4 = _match_district_to_blocks(conn, eid, title)
                    stats["strategy4"] += 1 if s4 > 0 else 0
                    if s4 == 0 and category in ("PURCHASE_POLICY", "TAX_ADJUSTMENT", "REGULATION"):
                        # 全市性政策兜底
                        s5 = _match_shanghai_wide(conn, eid)
                        stats["strategy5"] += 1 if s5 > 0 else 0

        total_matched = s1 + s2 + s3 + s4 + (s5 if 's5' in dir() else 0)
        if total_matched > 0:
            stats["matched"] += 1

    conn.commit()
    conn.close()

    logger.info(
        "匹配完成: %d/%d 事件标注 | S1精确=%d S2增长区=%d S3地铁=%d S4行政区=%d S5全市=%d",
        stats["matched"], stats["total"],
        stats["strategy1"], stats["strategy2"], stats["strategy3"],
        stats["strategy4"], stats["strategy5"],
    )
    return stats


# ── CLI ──

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    from src.storage.database import init_db
    init_db()
    stats = match_all()
    print(f"\n标注完成: {stats['matched']}/{stats['total']} 个事件已关联板块")
    print(f"  精确匹配(S1): {stats['strategy1']} 个")
    print(f"  增长区(S2): {stats['strategy2']} 个")
    print(f"  地铁(S3): {stats['strategy3']} 个")
    print(f"  行政区(S4): {stats['strategy4']} 个")
    print(f"  全市性(S5): {stats['strategy5']} 个")
