"""事实日报生成器

从 SQLite 库提取最新数据，生成"事实陈述 + 异常检测"日报。
只陈述事实，不给出投资建议。
"""

import logging
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml

from src.storage.database import DB_PATH

logger = logging.getLogger("delivery.report")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"

SECTOR_LABELS = {
    "industry": "工业",
    "construction": "建筑业",
    "wholesale_retail": "批发和零售业",
    "finance": "金融业",
    "real_estate": "房地产业",
    "it_services": "信息技术服务业",
    "hotel_restaurant": "住宿和餐饮业",
    "transport": "交通运输仓储邮政",
    "leasing_business": "租赁和商务服务业",
}


def _load_thresholds() -> dict[str, Any]:
    path = PROJECT_ROOT / "config" / "indicators.yaml"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return {item["id"]: item for item in raw["indicators"]}


def _get_latest(conn: sqlite3.Connection, indicator_id: str) -> Optional[tuple]:
    row = conn.execute(
        "SELECT value, recorded_at FROM indicators WHERE indicator_id=? ORDER BY recorded_at DESC LIMIT 1",
        (indicator_id,),
    ).fetchone()
    return (row["value"], row["recorded_at"]) if row else None


def _get_previous(conn: sqlite3.Connection, indicator_id: str, current_at: str) -> Optional[float]:
    row = conn.execute(
        "SELECT value FROM indicators WHERE indicator_id=? AND recorded_at < ? ORDER BY recorded_at DESC LIMIT 1",
        (indicator_id, current_at),
    ).fetchone()
    return row["value"] if row else None


def _detect_anomalies(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    thresholds = _load_thresholds()
    anomalies = []
    now = datetime.now()

    # ═══ 第 0 层：数据过期检测 ═══
    for ind_id, cfg in thresholds.items():
        stale_days = cfg.get("threshold_stale_days")
        if not stale_days:
            continue
        try:
            last_fetch = conn.execute(
                "SELECT MAX(fetched_at) FROM indicators WHERE indicator_id=?", (ind_id,)
            ).fetchone()[0]
            if last_fetch:
                last_date = datetime.strptime(last_fetch[:10], "%Y-%m-%d")
                if (now - last_date).days > stale_days:
                    anomalies.append({
                        "indicator_id": ind_id,
                        "description": f"{cfg['name']}: 数据已过期 {(now - last_date).days} 天",
                        "severity": "warning",
                        "change": 0, "change_pct": 0,
                    })
        except (ValueError, TypeError):
            pass

    # ═══ 第 1 层：单指标变化阈值 ═══
    for ind_id, cfg in thresholds.items():
        latest = _get_latest(conn, ind_id)
        if not latest:
            continue
        value, recorded_at = latest
        prev = _get_previous(conn, ind_id, recorded_at)
        if prev is None:
            continue

        change = value - prev
        change_pct = (change / prev) * 100 if prev != 0 else 0

        desc = None
        if "threshold_change_bp" in cfg and abs(change) >= cfg["threshold_change_bp"] / 100:
            direction = "↑" if change > 0 else "↓"
            desc = f"{cfg['name']}: {prev}{cfg.get('unit','')} → {value}{cfg.get('unit','')}（{direction}{abs(change):.1f}bp）"
        elif "threshold_change_pct" in cfg and abs(change_pct) >= cfg["threshold_change_pct"]:
            direction = "↑" if change_pct > 0 else "↓"
            desc = f"{cfg['name']}: {prev}{cfg.get('unit','')} → {value}{cfg.get('unit','')}（{direction}{abs(change_pct):.1f}%）"
        elif "threshold_absolute" in cfg and abs(value) >= cfg["threshold_absolute"]:
            desc = f"{cfg['name']}: {value}{cfg.get('unit','')}，超过阈值 {cfg['threshold_absolute']}"

        if desc:
            anomalies.append({
                "indicator_id": ind_id,
                "description": desc,
                "severity": "warning",
                "change": change,
                "change_pct": change_pct,
            })

    # ═══ 第 2 层：跨指标对比检测 ═══
    # 信号1: 房贷利率 vs 5Y LPR（负加点）
    housing_rate = _get_latest(conn, "housing_loan_rate")
    lpr_5y = _get_latest(conn, "lpr_5y")
    if housing_rate and lpr_5y:
        spread = housing_rate[0] - lpr_5y[0]
        if spread < 0:
            anomalies.append({
                "indicator_id": "housing_vs_lpr",
                "description": f"⚠ 房贷利率 {housing_rate[0]}% < 5Y LPR {lpr_5y[0]}%（负加点 {spread*100:.0f}bp），银行亏本放贷，利率已近地板",
                "severity": "warning",
                "change": spread * 100, "change_pct": 0,
            })

    # 信号2: 新房 vs 二手剪刀差
    new_home = _get_latest(conn, "new_home_price_index")
    sec_hand = _get_latest(conn, "second_hand_price_index")
    if new_home and sec_hand:
        new_delta = new_home[0] - 100
        sec_delta = sec_hand[0] - 100
        scissors = new_delta - sec_delta
        if abs(scissors) >= 5:
            direction = "新房强于二手" if scissors > 0 else "二手强于新房"
            anomalies.append({
                "indicator_id": "new_vs_second",
                "description": f"⚠ 新房 {new_home[0]}（同比{new_delta:+.1f}%）vs 二手 {sec_hand[0]}（同比{sec_delta:+.1f}%），剪刀差 {abs(scissors):.1f}pp，{direction}——市场信号背离",
                "severity": "warning",
                "change": scissors, "change_pct": 0,
            })

    # 信号3: 建筑业 vs 房地产业背离
    gdp_q_title = _get_latest(conn, "gdp_quarterly")
    if gdp_q_title:
        construction_g = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='gdp_construction_growth' AND recorded_at=?",
            (gdp_q_title[1],)
        ).fetchone()
        realestate_g = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='gdp_real_estate_growth' AND recorded_at=?",
            (gdp_q_title[1],)
        ).fetchone()
        if construction_g and realestate_g:
            spread_g = realestate_g["value"] - construction_g["value"]
            if spread_g > 5:
                anomalies.append({
                    "indicator_id": "construction_vs_realestate",
                    "description": f"⚠ 房地产业 {realestate_g['value']:+.1f}% vs 建筑业 {construction_g['value']:+.1f}%（差 {spread_g:.1f}pp）——增量投资萎缩，存量服务增长，市场从开发转向存量",
                    "severity": "warning",
                    "change": spread_g, "change_pct": 0,
                })

    # 信号4: K型分化 — 社区价格最高最低比
    max_price = conn.execute(
        "SELECT MAX(value) FROM indicators WHERE indicator_id='beike_community_price'"
    ).fetchone()[0]
    min_price = conn.execute(
        "SELECT MIN(value) FROM indicators WHERE indicator_id='beike_community_price'"
    ).fetchone()[0]
    if max_price and min_price and min_price > 0:
        ratio = max_price / min_price
        if ratio > 10:
            anomalies.append({
                "indicator_id": "community_price_divide",
                "description": f"⚠ K型分化：最高价 {max_price:,.0f} vs 最低价 {min_price:,.0f} 元/㎡（{ratio:.1f}倍），上海不是单一市场而是16个不同市场",
                "severity": "warning",
                "change": ratio, "change_pct": 0,
            })

    # 信号5: 均值 > 中位数（右偏分布）
    avg_price = conn.execute(
        "SELECT AVG(value) FROM indicators WHERE indicator_id='beike_community_price'"
    ).fetchone()[0]
    # Get median from beike_median_price indicator
    median_price = _get_latest(conn, "beike_median_price")
    if avg_price and median_price and median_price[0] > 0:
        skew_ratio = (avg_price - median_price[0]) / median_price[0] * 100
        if skew_ratio > 5:
            anomalies.append({
                "indicator_id": "price_right_skew",
                "description": f"⚠ 均价 {avg_price:,.0f} > 中位数 {median_price[0]:,.0f}（右偏 {skew_ratio:.1f}%），少数豪宅拉高平均，用中位数判断更准确",
                "severity": "info",
                "change": skew_ratio, "change_pct": 0,
            })

    # ═══ 第 3 层：历史百分位检测 ═══
    _check_percentile(conn, anomalies, "housing_loan_rate", "房贷利率", 30, "当前处于历史低位，政策空间有限")
    _check_percentile(conn, anomalies, "gdp_real_estate_growth", "房地产业增速", 95, "远超历史均值，值得关注")

    # ═══ 第 4 层：政策信号密度 ═══
    policy_count = conn.execute(
        "SELECT COUNT(*) FROM raw_data WHERE source IN ('zjw_notice', 'zjw_regulation') AND fetched_at >= date('now', '-6 months')"
    ).fetchone()[0]
    if policy_count >= 5:
        anomalies.append({
            "indicator_id": "policy_density",
            "description": f"近6个月 {policy_count} 条住建委政策/通知——政策密集期，可能预示制度大调整",
            "severity": "info",
            "change": policy_count, "change_pct": 0,
        })

    # ═══ 持久化 ═══
    for a in anomalies:
        try:
            conn.execute(
                "INSERT INTO anomalies (indicator_id, description, severity) VALUES (?, ?, ?)",
                (a["indicator_id"], a["description"], a["severity"]),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            pass

    return anomalies


def _check_percentile(conn, anomalies, ind_id, name, high_pct, note):
    """检查指标是否超过历史高分位"""
    vals = [r[0] for r in conn.execute(
        "SELECT value FROM indicators WHERE indicator_id=? AND value IS NOT NULL ORDER BY recorded_at", (ind_id,)
    ).fetchall()]
    if len(vals) < 5:
        return
    latest = vals[-1]
    percentile = sum(1 for v in vals if v < latest) / len(vals) * 100
    if percentile >= high_pct:
        anomalies.append({
            "indicator_id": f"{ind_id}_pct",
            "description": f"{name} {latest} 处于历史 P{percentile:.0f}——{note}",
            "severity": "warning" if high_pct >= 90 else "info",
            "change": percentile, "change_pct": 0,
        })


def generate() -> str:
    now = datetime.now()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    # ── 基础数据 ──
    lpr_5y = _get_latest(conn, "lpr_5y")
    lpr_1y = _get_latest(conn, "lpr_1y")
    housing_rate = _get_latest(conn, "housing_loan_rate")
    new_home_pi = _get_latest(conn, "new_home_price_index")
    second_hand_pi = _get_latest(conn, "second_hand_price_index")
    cpi = _get_latest(conn, "cpi")
    gdp_annual = _get_latest(conn, "gdp")
    gdp_growth = _get_latest(conn, "gdp_growth")
    population = _get_latest(conn, "population")
    income = _get_latest(conn, "disposable_income")
    gdp_q = _get_latest(conn, "gdp_quarterly")

    anomalies = _detect_anomalies(conn)
    last_fetch = conn.execute("SELECT MAX(fetched_at) as t FROM raw_data").fetchone()["t"]

    # ── 政策动态 ──
    policy_items = []
    for row in conn.execute(
        "SELECT source, url, raw_content, fetched_at FROM raw_data "
        "WHERE source IN ('zjw_notice', 'zjw_regulation') "
        "ORDER BY fetched_at DESC LIMIT 20"
    ):
        policy_items.append(
            {
                "source": row["source"],
                "url": row["url"],
                "title": row["raw_content"],
                "date": row["fetched_at"],
            }
        )

    # ── 季度 GDP 分行业 ──
    gdp_q_title = gdp_q[1] if gdp_q else None
    sectors = {}
    for eng_key, cn_label in SECTOR_LABELS.items():
        row = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id=? AND recorded_at=?",
            (f"gdp_{eng_key}", gdp_q_title),
        ).fetchone()
        if row:
            row_g = conn.execute(
                "SELECT value FROM indicators WHERE indicator_id=? AND recorded_at=?",
                (f"gdp_{eng_key}_growth", gdp_q_title),
            ).fetchone()
            sectors[cn_label] = {
                "amount": row["value"],
                "growth": row_g["value"] if row_g else None,
            }

    # ── 贝壳社区价格 ──
    comm_prices = list(
        conn.execute(
            "SELECT recorded_at, value FROM indicators WHERE indicator_id='beike_community_price' "
            "ORDER BY value DESC"
        )
    )

    # ── 各区租金（关联查询全部在关闭前完成） ──
    rent_data = []
    for r in conn.execute(
        "SELECT recorded_at, value FROM indicators "
        "WHERE indicator_id='creprice_rent_per_sqm' ORDER BY value DESC"
    ):
        district_tag = r["recorded_at"]
        total = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='creprice_avg_total_rent' AND recorded_at=?",
            (district_tag,)
        ).fetchone()
        price = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='creprice_sale_price' AND recorded_at=?",
            (district_tag,)
        ).fetchone()
        yv = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='creprice_rental_yield' AND recorded_at=?",
            (district_tag,)
        ).fetchone()
        rent_data.append({
            "district": district_tag.split("|")[0],
            "rent": r["value"],
            "total": total["value"] if total else None,
            "price": price["value"] if price else None,
            "yield_val": yv["value"] if yv else None,
        })

    # ── 数据源状态 ──
    sources = list(
        conn.execute(
            "SELECT source, count(*) as cnt, MAX(fetched_at) as last FROM raw_data GROUP BY source"
        )
    )

    conn.close()

    # ═══════════════════════════════════════════════
    # 生成 Markdown
    # ═══════════════════════════════════════════════

    lines = []
    lines.append("# 上海房产经济雷达 · 日报")
    lines.append(f"**生成时间：** {now:%Y-%m-%d %H:%M}")
    lines.append(f"**数据更新时间：** {last_fetch or '无'}")
    lines.append("")
    lines.append("> 本报告仅陈述事实，不做分析，不做投资建议。")
    lines.append("")

    # ── 1. 信贷环境 ──
    lines.append("## 1. 信贷环境")
    lines.append("")
    lines.append("| 指标 | 最新值 | 更新时间 |")
    lines.append("|------|--------|----------|")
    if lpr_1y:
        lines.append(f"| 1年期 LPR | {lpr_1y[0]}% | {lpr_1y[1]} |")
    if lpr_5y:
        lines.append(f"| 5年期以上 LPR | {lpr_5y[0]}% | {lpr_5y[1]} |")
    if housing_rate:
        lines.append(f"| 房贷加权平均利率 | {housing_rate[0]}% | {housing_rate[1]} |")
    lines.append("")

    # ── 2. 上海房价 ──
    lines.append("## 2. 上海房价指数（上年=100）")
    lines.append("")
    lines.append("| 指标 | 最新值 | 数据年份 |")
    lines.append("|------|--------|----------|")
    if new_home_pi:
        direction = "涨" if new_home_pi[0] > 100 else "跌"
        lines.append(f"| 新建商品住宅 | {new_home_pi[0]}（同比{direction}{abs(new_home_pi[0]-100):.1f}%） | {new_home_pi[1]} |")
    if second_hand_pi:
        direction = "涨" if second_hand_pi[0] > 100 else "跌"
        lines.append(f"| 二手住宅 | {second_hand_pi[0]}（同比{direction}{abs(second_hand_pi[0]-100):.1f}%） | {second_hand_pi[1]} |")
    lines.append("")

    # ── 3. 宏观经济 ──
    lines.append("## 3. 上海宏观经济")
    lines.append("")
    lines.append("| 指标 | 最新值 | 数据年份 |")
    lines.append("|------|--------|----------|")
    if gdp_annual:
        lines.append(f"| GDP | {gdp_annual[0]} 亿元 | {gdp_annual[1]} |")
    if gdp_growth:
        lines.append(f"| GDP 增速 | {gdp_growth[0]}% | {gdp_growth[1]} |")
    if cpi:
        lines.append(f"| CPI | {cpi[0]} | {cpi[1]} |")
    if population:
        lines.append(f"| 常住人口 | {population[0]} 万人 | {population[1]} |")
    if income:
        lines.append(f"| 人均可支配收入 | {income[0]} 元 | {income[1]} |")
    if gdp_q:
        lines.append(f"| 最新季度 GDP | {gdp_q[0]} 亿元 | {gdp_q[1]} |")
    lines.append("")

    # ── 3.5 GDP 分行业 ──
    if sectors and gdp_q_title:
        lines.append(f"### 3.1 {gdp_q_title} — 分行业增加值")
        lines.append("")
        lines.append("| 行业 | 增加值（亿元） | 同比增速 |")
        lines.append("|------|--------------|----------|")
        for label, data in sorted(sectors.items(), key=lambda x: -x[1]["amount"]):
            growth_str = f"{data['growth']:+.1f}%" if data["growth"] is not None else "—"
            lines.append(f"| {label} | {data['amount']:.2f} | {growth_str} |")
        lines.append("")

    # ── 4. 租金行情 ──
    lines.append("## 4. 上海各区租金行情（creprice 实测）")
    lines.append("")
    if rent_data:
        lines.append("| 区 | 整租（元/月/㎡） | 平均总价（元/月） | 房价（万/㎡） | 回报率 |")
        lines.append("|------|-----------------|------------------|-------------|--------|")
        for r in rent_data:
            total_str = f"{r['total']:,.0f}" if r["total"] else "?"
            price_str = f"{r['price']:.2f}" if r["price"] else "?"
            yield_str = f"{r['yield_val']:.2f}%" if r["yield_val"] else "?"
            lines.append(f"| {r['district']} | {r['rent']:.2f} | {total_str} | {price_str} | {yield_str} |")
        lines.append("")

    # ── 5. 政策动态 ──
    lines.append("## 5. 政策动态（上海市住建委）")
    lines.append("")
    if policy_items:
        lines.append("| 类型 | 标题 |")
        lines.append("|------|------|")
        for p in policy_items[:15]:
            source_label = "规范性文件" if "regulation" in p["source"] else "通知"
            title = re.sub(r"\s+", " ", p["title"]).strip().replace("|", "/")
            # 截断过长标题
            display_title = title[:80] + "..." if len(title) > 80 else title
            lines.append(f"| {source_label} | [{display_title}]({p['url']}) |")
    else:
        lines.append("暂无新政策或通知。")
    lines.append("")

    # ── 6. 社区价格 ──
    lines.append("## 6. 社区二手房均价（贝壳采样）")
    lines.append("")
    if comm_prices:
        lines.append(f"共 {len(comm_prices)} 个社区有价格数据。")
        lines.append("")
        lines.append("| 排名 | 小区 | 均价（元/㎡） | 数据月份 |")
        lines.append("|------|------|-------------|----------|")
        # Top 10
        for i, row in enumerate(comm_prices[:10]):
            parts = row["recorded_at"].split("|")
            name = parts[0] if parts else "?"
            month = parts[1] if len(parts) > 1 else "?"
            month_str = f"{month[:4]}-{month[4:]}" if len(month) == 6 else month
            lines.append(f"| {i+1} | {name} | {row['value']:,.0f} | {month_str} |")
        if len(comm_prices) > 10:
            lines.append(f"| ... | ... | ... | ... |")
            # Bottom 5
            start = max(10, len(comm_prices) - 5)
            for i, row in enumerate(comm_prices[-5:]):
                parts = row["recorded_at"].split("|")
                name = parts[0] if parts else "?"
                month = parts[1] if len(parts) > 1 else "?"
                month_str = f"{month[:4]}-{month[4:]}" if len(month) == 6 else month
                rank = len(comm_prices) - 5 + i + 1
                lines.append(f"| {rank} | {name} | {row['value']:,.0f} | {month_str} |")
        lines.append("")
    else:
        lines.append("暂无贝壳社区价格数据。运行 `python run.py` 采集。")
        lines.append("")

    # ── 7. 异常检测 & 信号矩阵 ──
    lines.append("## 7. 异常检测 & 信号矩阵")
    lines.append("")
    if anomalies:
        warning_count = sum(1 for a in anomalies if a["severity"] == "warning")
        info_count = sum(1 for a in anomalies if a["severity"] == "info")
        lines.append(f"共检测到 **{len(anomalies)}** 个信号（{warning_count} 个警告 + {info_count} 个提示）：")
        lines.append("")
        lines.append("| 类型 | 信号 |")
        lines.append("|------|------|")
        for a in anomalies:
            icon = "⚠" if a["severity"] == "warning" else "ℹ"
            lines.append(f"| {icon} | **{a['description']}** |")
        lines.append("")

        # 信号汇总矩阵
        lines.append("### 信号方向汇总")
        lines.append("")
        warning_ids = [a["indicator_id"] for a in anomalies if a["severity"] == "warning"]
        if any("new_vs_second" in x or "housing_vs_lpr" in x or "construction" in x or "divide" in x or "skew" in x for x in warning_ids):
            lines.append("> **整体判断**：市场偏空，结构剧烈分化。核心区相对安全，远郊高风险。'上海房产'已不是单一资产类别。")
        lines.append("")
    else:
        lines.append("当前无超出阈值的异常变动。")
    lines.append("")

    # ── 8. 区域增长潜力雷达 ──
    lines.append("## 8. 区域增长潜力雷达")
    lines.append("")
    lines.append("> **方法论**：复盘张江农田→10万/㎡的五阶段驱动力（政策聚焦→地铁通车→产业集聚→人才锚点→价格发现），")
    lines.append("> 量化为5维评分模型。每个维度标注数据来源，每个分数可追溯到原始数据。")
    lines.append("")
    try:
        from src.analysis.growth_radar import analyze as growth_analyze
        growth_result = growth_analyze()

        # ── 8.1 排名总览 ──
        lines.append("### 8.1 综合排名")
        lines.append("")
        lines.append("| 排名 | 区域 | 综合得分 | 等级 | 政策(30%) | 地铁(25%) | 价格(20%) | 产业(15%) | 开发(10%) |")
        lines.append("|------|------|---------|------|-----------|-----------|-----------|-----------|-----------|")
        for r in growth_result["rankings"]:
            dims = r["dimensions"]
            lines.append(
                f"| {r['district']} | {r['score']} | {r['grade']} | "
                f"{dims['政策关注度']['score']} | {dims['基建催化剂']['score']} | "
                f"{dims['价格洼地']['score']} | {dims['产业定位']['score']} | "
                f"{dims['开发强度']['score']} |"
            )
        lines.append("")

        # ── 8.2 各维度原始数据 ──
        lines.append("### 8.2 政策关注度 — 原始数据")
        lines.append("")
        lines.append(f"**数据来源**：{' / '.join(growth_result['dimensions'][0]['data_sources'])}")
        lines.append("")
        lines.append("| 区域 | 提及次数 | 得分 |")
        lines.append("|------|---------|------|")
        policy_dim = growth_result["dimensions"][0]
        for d in sorted(policy_dim["raw"], key=lambda x: -policy_dim["raw"][x])[:8]:
            lines.append(f"| {d} | {policy_dim['raw'][d]} 次 | {policy_dim['scores'][d]} |")
        lines.append("")

        lines.append("### 8.3 基建催化剂 — 原始数据")
        lines.append("")
        lines.append(f"**数据来源**：{growth_result['dimensions'][1]['data_sources'][0]}")
        lines.append("")
        lines.append("| 区域 | 在建/规划线路 | 具体线路 | 得分 |")
        lines.append("|------|-------------|---------|------|")
        metro_dim = growth_result["dimensions"][1]
        for d in sorted(metro_dim["raw"], key=lambda x: -metro_dim["raw"][x])[:8]:
            lines_list = metro_dim.get("details", {}).get(d, [])
            lines_str = ", ".join(lines_list[:3]) if lines_list else "—"
            lines.append(f"| {d} | {metro_dim['raw'][d]} 条 | {lines_str} | {metro_dim['scores'][d]} |")
        lines.append("")

        lines.append("### 8.4 价格洼地 & 产业定位 — 原始数据")
        lines.append("")
        lines.append(f"**价格来源**：{growth_result['dimensions'][2]['data_sources'][0]}")
        lines.append(f"**产业来源**：{growth_result['dimensions'][3]['data_sources'][0]}")
        lines.append("")
        lines.append("| 区域 | 当前房价(万/㎡) | 价格得分 | 产业等级 | 产业得分 | 增长区名称 |")
        lines.append("|------|----------------|---------|---------|---------|-----------|")
        price_dim = growth_result["dimensions"][2]
        ind_dim = growth_result["dimensions"][3]
        for r in growth_result["rankings"]:
            price_raw = price_dim["raw"].get(r["district"], "?")
            price_str = f"{price_raw:.1f}" if isinstance(price_raw, (int, float)) else "?"
            ind_raw = ind_dim["raw"].get(r["district"], "?")
            tier_str = f"T{ind_raw}" if isinstance(ind_raw, int) else "?"
            zones_str = ", ".join(r["growth_zones"][:2]) if r["growth_zones"] else "—"
            lines.append(
                f"| {r['district']} | {price_str} | {price_dim['scores'][r['district']]} | "
                f"{tier_str} | {ind_dim['scores'][r['district']]} | {zones_str} |"
            )
        lines.append("")

        # ── 8.5 重点关注 ──
        a_level = [r for r in growth_result["rankings"] if r["grade"].startswith("A")]
        if a_level:
            lines.append("### 8.5 A 级区域详情")
            for r in a_level:
                lines.append(f"**{r['district']}** (综合得分 {r['score']}):")
                dims = r["dimensions"]
                lines.append(f"- 政策关注度: {dims['政策关注度']['score']}分 (提及 {dims['政策关注度']['raw']} 次)")
                lines.append(f"- 基建催化剂: {dims['基建催化剂']['score']}分 (线路: {', '.join(r['metro_lines'][:3]) if r['metro_lines'] else '—'})")
                lines.append(f"- 价格洼地: {dims['价格洼地']['score']}分 (当前 {dims['价格洼地']['raw']} 万/㎡)")
                lines.append(f"- 产业定位: {dims['产业定位']['score']}分 (增长区: {', '.join(r['growth_zones'][:3]) if r['growth_zones'] else '—'})")
                lines.append("")
        lines.append("")
    except Exception as e:
        lines.append(f"增长雷达暂不可用: {e}")
        lines.append("")

    # ── 9. 数据源状态 ──
    lines.append("## 9. 数据源状态")
    lines.append("")
    source_labels = {
        "tjj_tjgb": "上海市统计局·公报",
        "tjj_ydsj2": "上海市统计局·季度GDP",
        "pbc_lpr": "中国人民银行·LPR",
        "pbc_housing_rate": "中国人民银行·房贷利率",
        "zjw_notice": "上海市住建委·通知",
        "zjw_regulation": "上海市住建委·规范性文件",
        "beike_xiaoqu": "贝壳找房·小区列表",
    }
    for row in sources:
        label = source_labels.get(row["source"], row["source"])
        lines.append(f"- {label}: {row['cnt']} 条记录，最近更新 {row['last']}")
    lines.append("")

    report = "\n".join(lines)

    # 保存
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"daily_{now:%Y%m%d_%H%M}.md"
    filepath = REPORTS_DIR / filename
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(report)
    logger.info("日报已生成: %s", filepath)

    return report
