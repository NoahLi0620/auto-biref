"""区域增长潜力雷达 (Area Growth Radar)

方法论：
张江从农田→10万/㎡的五阶段驱动力（政策→交通→产业→人才→价格发现）
→ 量化为可复现的5维评分模型。

每个维度的原始数据、来源和计算过程在报告中透明展示。
"""

import logging
import sqlite3
from pathlib import Path
from typing import Any, Optional

import yaml

from src.storage.database import DB_PATH, get_connection

logger = logging.getLogger("analysis.growth_radar")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

SHANGHAI_DISTRICTS = [
    "黄浦", "静安", "徐汇", "长宁", "虹口", "杨浦", "普陀",
    "浦东", "闵行", "宝山", "嘉定", "松江", "青浦", "奉贤", "金山", "崇明",
]

DISTRICT_ALIASES = {
    "浦东新区": "浦东", "黄浦区": "黄浦", "静安区": "静安", "徐汇区": "徐汇",
    "长宁区": "长宁", "虹口区": "虹口", "杨浦区": "杨浦", "普陀区": "普陀",
    "闵行区": "闵行", "宝山区": "宝山", "嘉定区": "嘉定", "松江区": "松江",
    "青浦区": "青浦", "奉贤区": "奉贤", "金山区": "金山", "崇明区": "崇明",
}


# ── 配置加载 ──

def _load_growth_zones_config() -> dict:
    path = PROJECT_ROOT / "config" / "growth_zones.yaml"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}

def _load_metro_config() -> dict:
    path = PROJECT_ROOT / "config" / "metro_construction.yaml"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


# ── 维度计算（每个返回原始数据+得分） ──

def _dimension_policy(conn: sqlite3.Connection) -> dict:
    """维度1: 政策关注度 — 各区在政府文档中的出现次数"""
    mentions = {d: 0 for d in SHANGHAI_DISTRICTS}

    # 构建每个短名的所有匹配模式
    def match_patterns(d: str) -> list[str]:
        return [d, f"{d}区", f"{d}新区", f"{d}新"]

    sources_used = []
    for r in conn.execute(
        "SELECT source, raw_content FROM raw_data "
        "WHERE source IN ('zjw_notice', 'zjw_regulation', 'tjj_tjfx', 'ghzyj_notice')"
    ):
        text = r["raw_content"] or ""
        src = r["source"]
        if src not in sources_used:
            sources_used.append(src)
        for d in SHANGHAI_DISTRICTS:
            for pattern in match_patterns(d):
                if pattern in text:
                    mentions[d] += 1
                    break  # 同一文档只计一次

    # 归一化到0-100
    vals = list(mentions.values())
    mx, mn = max(vals) if vals else 1, min(vals) if vals else 0
    scores = {}
    for d, v in mentions.items():
        scores[d] = round((v - mn) / (mx - mn) * 100) if mx > mn else 50

    return {
        "name": "政策关注度",
        "weight": 0.30,
        "description": "各区在住建委/规划局/统计局文档中被提及的频次",
        "data_sources": [f"raw_data.{s}" for s in sources_used] if sources_used else ["raw_data (暂无数据)"],
        "raw": mentions,
        "scores": scores,
    }


def _dimension_metro() -> dict:
    """维度2: 基建催化剂 — 各区在建地铁线路数"""
    config = _load_metro_config()
    lines = config.get("metro_lines", {})

    counts = {d: 0 for d in SHANGHAI_DISTRICTS}
    line_details = {d: [] for d in SHANGHAI_DISTRICTS}

    for line_name, info in lines.items():
        for d in info.get("districts", []):
            if d in counts:
                counts[d] += 1
                line_details[d].append(f"{line_name}({info.get('status','?')})")

    vals = list(counts.values())
    mx, mn = max(vals) if vals else 1, min(vals) if vals else 0
    scores = {}
    for d, v in counts.items():
        scores[d] = round((v - mn) / (mx - mn) * 100) if mx > mn else 50

    return {
        "name": "基建催化剂",
        "weight": 0.25,
        "description": "各区在建/规划轨交线路数，数据来源上海轨道交通建设规划",
        "data_sources": ["config/metro_construction.yaml (来源: 上海地铁官网 + ghzyj.sh.gov.cn 选线规划公示)"],
        "raw": counts,
        "details": line_details,
        "scores": scores,
    }


def _dimension_price(conn: sqlite3.Connection) -> dict:
    """维度3: 价格洼地 — 低房价=均值回归潜力大"""
    prices = {}
    for r in conn.execute(
        "SELECT recorded_at, value FROM indicators WHERE indicator_id='creprice_sale_price'"
    ):
        raw_name = r["recorded_at"].split("|")[0]
        d = DISTRICT_ALIASES.get(raw_name, raw_name)
        if d in SHANGHAI_DISTRICTS:
            prices[d] = r["value"]

    # 反转：价格越低得分越高
    vals = list(prices.values())
    mx, mn = max(vals) if vals else 1, min(vals) if vals else 0
    scores = {}
    for d in SHANGHAI_DISTRICTS:
        v = prices.get(d, 0)
        if v == 0:
            scores[d] = 50
        else:
            scores[d] = round((mx - v) / (mx - mn) * 100) if mx > mn else 50

    return {
        "name": "价格洼地",
        "weight": 0.20,
        "description": "当前房价越低，均值回归上升空间越大（反转评分）",
        "data_sources": ["indicators.creprice_sale_price (来源: creprice.cn 2026年4月)"],
        "raw": prices,
        "scores": scores,
    }


def _dimension_industry() -> dict:
    """维度4: 产业定位 — 官方增长区等级"""
    config = _load_growth_zones_config()
    zones = config.get("growth_zones", {})

    district_zones = {d: [] for d in SHANGHAI_DISTRICTS}
    district_tiers = {d: 3 for d in SHANGHAI_DISTRICTS}  # 3=无定位

    for zone_name, info in zones.items():
        for d in info.get("districts", []):
            t = info.get("tier", 3)
            if t < district_tiers.get(d, 3):
                district_tiers[d] = t
            district_zones[d].append(f"{zone_name}(T{t})")

    tier_to_score = {1: 100, 2: 60, 3: 20}
    scores = {d: tier_to_score.get(district_tiers[d], 20) for d in SHANGHAI_DISTRICTS}

    return {
        "name": "产业定位",
        "weight": 0.15,
        "description": "各区被官方规划列为核心产业区的等级（T1=国家级/市级核心，T2=市级重点，T3=无特殊定位）",
        "data_sources": ["config/growth_zones.yaml (来源: 上海市十五五规划纲要 2026.02)"],
        "raw": {d: district_tiers[d] for d in SHANGHAI_DISTRICTS},
        "zone_details": {d: district_zones[d] for d in SHANGHAI_DISTRICTS},
        "scores": scores,
    }


def _dimension_development(conn: sqlite3.Connection) -> dict:
    """维度5: 开发强度 — 近期新项目规划审批数"""
    counts = {d: 0 for d in SHANGHAI_DISTRICTS}

    for r in conn.execute(
        "SELECT raw_content FROM raw_data WHERE source='ghzyj_notice'"
    ):
        text = r["raw_content"] or ""
        for d in SHANGHAI_DISTRICTS:
            if d in text or f"{d}区" in text:
                counts[d] += 1

    vals = list(counts.values())
    mx, mn = max(vals) if vals else 1, min(vals) if vals else 0
    scores = {}
    for d, v in counts.items():
        scores[d] = round((v - mn) / (mx - mn) * 100) if mx > mn else 50

    return {
        "name": "开发强度",
        "weight": 0.10,
        "description": "近期规划局新项目审批公示中各区出现的频次",
        "data_sources": ["raw_data.ghzyj_notice (来源: ghzyj.sh.gov.cn/nw2268/)"],
        "raw": counts,
        "scores": scores,
    }


# ── 综合分析 ──

def analyze(conn: Optional[sqlite3.Connection] = None) -> dict[str, Any]:
    """运行完整增长潜力分析，返回透明数据"""
    should_close = conn is None
    if conn is None:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row

    try:
        # 计算各维度
        dims = [
            _dimension_policy(conn),
            _dimension_metro(),
            _dimension_price(conn),
            _dimension_industry(),
            _dimension_development(conn),
        ]

        # 加权综合
        results = []
        for district in SHANGHAI_DISTRICTS:
            total = 0
            dim_scores = {}
            for dim in dims:
                s = dim["scores"].get(district, 0)
                w = dim["weight"]
                total += s * w
                dim_scores[dim["name"]] = {"raw": dim.get("raw", {}).get(district), "score": s}

            # 额外细节
            metro_detail = dims[1].get("details", {}).get(district, [])
            zone_detail = dims[3].get("zone_details", {}).get(district, [])

            grade = ""
            if total >= 65:
                grade = "A (高增长潜力)"
            elif total >= 50:
                grade = "B (中等增长潜力)"
            elif total >= 35:
                grade = "C (低增长潜力)"
            else:
                grade = "D (缺乏催化剂)"

            results.append({
                "district": district,
                "score": round(total),
                "grade": grade,
                "dimensions": dim_scores,
                "metro_lines": metro_detail,
                "growth_zones": zone_detail,
            })

        results.sort(key=lambda x: -x["score"])

        logger.info("增长雷达完成: Top3=%s", [(r["district"], r["score"]) for r in results[:3]])
        return {
            "rankings": results,
            "dimensions": dims,
            "config": {
                "weights": {d["name"]: d["weight"] for d in dims},
                "data_sources": [d["data_sources"] for d in dims],
            },
        }

    finally:
        if should_close:
            conn.close()
