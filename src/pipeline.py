"""主 Pipeline：编排采集 → 清洗 → 存储 → 分析 → 推送流程"""

import logging
import re

from src.collectors.beike import BeikeCollector
from src.collectors.creprice import CrepriceCollector
from src.collectors.fapai import FapaiCollector
from src.collectors.fgw import FGWCollector
from src.collectors.ghzyj import GHZYJCollector
from src.collectors.landchina import LandchinaCollector
from src.collectors.pbc import PBCCollector
from src.collectors.tjj import TJJCollector
from src.collectors.zjw import ZJWCollector
from src.processors.policy_etl import extract_from_raw
from src.storage.database import init_db, save_indicator, save_raw
from src.storage.seed_data import build_price_panel
from src.storage.seed_policies import seed as seed_policies

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pipeline")


def _extract_year(title: str) -> str:
    m = re.search(r"(\d{4})年", title)
    return m.group(1) if m else "unknown"


INDICATOR_UNITS = {
    "gdp": "亿元",
    "gdp_growth": "%",
    "new_home_price_index": "指数",
    "second_hand_price_index": "指数",
    "cpi": "指数",
    "population": "万人",
    "disposable_income": "元",
}


def collect_tjj(dry_run: bool) -> None:
    logger.info("=== 采集: 上海市统计局 ===")
    tjj = TJJCollector(dry_run=dry_run)
    result = tjj.run()

    # 统计公报
    for b in result.get("bulletins", []):
        year = _extract_year(b.get("title", ""))
        if not dry_run:
            saved = save_raw("tjj_tjgb", b["url"], b["text"], category="macro_economy")
            if saved:
                for key, value in b.get("indicators", {}).items():
                    if value is not None:
                        save_indicator(key, "tjj", value, year, INDICATOR_UNITS.get(key))

    # 季度 GDP
    for q in result.get("quarterly_gdp", []):
        if not dry_run:
            save_raw("tjj_ydsj2", q["url"], q["text"], category="macro_economy")
            title = q.get("title", "")
            gdp_amount = q.get("gdp_amount")
            gdp_growth = q.get("gdp_growth")
            if gdp_amount is not None:
                save_indicator("gdp_quarterly", "tjj", gdp_amount, title, "亿元")
            if gdp_growth is not None:
                save_indicator("gdp_quarterly_growth", "tjj", gdp_growth, title, "%")
            for sector, data in q.get("sectors", {}).items():
                save_indicator(f"gdp_{sector}", "tjj", data["amount"], title, "亿元")
                save_indicator(f"gdp_{sector}_growth", "tjj", data["growth"], title, "%")

    # 房地产市场年度综述
    rev = result.get("real_estate_review") or {}
    if rev and not dry_run:
        year = rev.get("year", "unknown")
        save_raw("tjj_tjfx", rev["url"], rev["text"], category="housing")
        for key, value in rev.get("indicators", {}).items():
            if value is not None:
                unit_map = {
                    "real_estate_investment": "亿元",
                    "housing_investment": "亿元",
                    "construction_area": "万平方米",
                    "new_start_area": "万平方米",
                    "completed_area": "万平方米",
                    "new_home_sales_area": "万平方米",
                    "housing_sales_area": "万平方米",
                    "new_home_avg_price": "元/平",
                    "market_home_avg_price": "元/平",
                }
                save_indicator(key, "tjj", value, year, unit_map.get(key))

    # 月度房地产开发经营
    for m in result.get("monthly_real_estate", []):
        if not dry_run:
            period = m.get("period", "unknown")
            save_raw("tjj_sjxx_re", m["url"], m["text"], category="housing")
            for key, value in m.get("indicators", {}).items():
                if value is not None:
                    save_indicator(key, "tjj", value, period, "万平方米" if "area" in key else "%")

    # 月度 CPI
    for c in result.get("monthly_cpi", []):
        if not dry_run:
            period = c.get("period", "unknown")
            save_raw("tjj_sjxx_cpi", c["url"], c["text"], category="macro_economy")
            for key, value in c.get("indicators", {}).items():
                if value is not None:
                    save_indicator(key, "tjj", value, period, "%")


def collect_pbc(dry_run: bool) -> None:
    logger.info("=== 采集: 中国人民银行 ===")
    pbc = PBCCollector(dry_run=dry_run)
    result = pbc.run()

    for item in result.get("lpr", []):
        date_str = item.get("date", "")
        if not dry_run:
            saved = save_raw("pbc_lpr", item["url"], item["text"], category="finance")
            if saved:
                if item.get("lpr_1y") is not None:
                    save_indicator("lpr_1y", "pbc", item["lpr_1y"], date_str, "%")
                if item.get("lpr_5y") is not None:
                    save_indicator("lpr_5y", "pbc", item["lpr_5y"], date_str, "%")

    for item in result.get("housing_rates", []):
        period = item.get("period", item.get("title", ""))
        if not dry_run:
            saved = save_raw("pbc_housing_rate", item["url"], item["text"], category="finance")
            if saved and item.get("rate") is not None:
                save_indicator("housing_loan_rate", "pbc", item["rate"], period, "%")


def collect_zjw(dry_run: bool) -> None:
    logger.info("=== 采集: 上海市住建委 ===")
    zjw = ZJWCollector(dry_run=dry_run)
    result = zjw.run()

    for item in result.get("notices", []):
        if not dry_run:
            save_raw(item["source"], item["url"], item["title"], category="policy")

    for item in result.get("regulations", []):
        if not dry_run:
            save_raw(item["source"], item["url"], item["title"], category="policy")

    for item in result.get("policies", []):
        if not dry_run:
            save_raw(item["source"], item["url"], item["title"], category="policy")


def collect_beike(dry_run: bool) -> None:
    logger.info("=== 采集: 贝壳找房 ===")
    beike = BeikeCollector(dry_run=dry_run)
    result = beike.run()

    if dry_run:
        return

    # 城市级聚合指标
    city = result.get("city", {})
    month_tag = result.get("community_trends", [{}])[0].get("dates", ["unknown"])[0] if result.get("community_trends") else "unknown"

    if city.get("avg_price") is not None:
        save_indicator("beike_avg_price", "beike", city["avg_price"], month_tag, "元/平")
    if city.get("median_price") is not None:
        save_indicator("beike_median_price", "beike", city["median_price"], month_tag, "元/平")
    if city.get("sample_count"):
        save_indicator("beike_sample_count", "beike", city["sample_count"], month_tag, "个")

    # 小区价格 + 板块标签 + 租金估算
    for trend in result.get("community_trends", []):
        name = trend.get("name", trend.get("code", "unknown"))
        district = trend.get("district", "未分类")
        prices = trend.get("prices", [])
        dates = trend.get("dates", [])
        if prices and prices[0]:
            record_tag = f"{name}|{dates[0] if dates else month_tag}"
            save_indicator("beike_community_price", "beike", prices[0], record_tag, "元/平")
            save_indicator("beike_community_district", "beike", prices[0], f"{name}|{district}", "元/平")
            if trend.get("est_monthly_rent"):
                save_indicator("beike_est_monthly_rent", "beike", trend["est_monthly_rent"], f"{name}|{dates[0] if dates else month_tag}", "元/月")
            if trend.get("est_rental_yield"):
                save_indicator("beike_est_rental_yield", "beike", trend["est_rental_yield"], record_tag, "%")


def collect_landchina(dry_run: bool) -> None:
    logger.info("=== 采集: 上海土地市场 ===")
    lc = LandchinaCollector(dry_run=dry_run)
    result = lc.run()
    for item in result.get("lands", []):
        if not dry_run and item.get("text"):
            save_raw("landchina", "https://www.landchina.com", item["text"], category="land")


def collect_fapai(dry_run: bool) -> None:
    logger.info("=== 采集: 阿里法拍房 ===")
    fc = FapaiCollector(dry_run=dry_run)
    result = fc.run()
    for item in result.get("listings", []):
        if not dry_run and item.get("text"):
            save_raw("fapai", "https://sf.taobao.com", item["text"], category="housing")
    summary = result.get("summary", {})
    if summary.get("avg_discount_rate") is not None and not dry_run:
        save_indicator("fapai_avg_discount_rate", "fapai", summary["avg_discount_rate"], "latest", "%")
    if summary.get("count", 0) > 0 and not dry_run:
        save_indicator("fapai_count", "fapai", summary["count"], "latest", "套")


def collect_creprice(dry_run: bool) -> None:
    logger.info("=== 采集: 中国房价行情网（租金） ===")
    cc = CrepriceCollector(dry_run=dry_run)
    result = cc.run()

    if dry_run:
        return

    for d in result.get("districts", []):
        name = d.get("name", "unknown")
        month_tag = "202604"

        if d.get("rent_per_sqm"):
            save_indicator("creprice_rent_per_sqm", "creprice", d["rent_per_sqm"], f"{name}|{month_tag}", "元/月/㎡")
        if d.get("avg_total_rent"):
            save_indicator("creprice_avg_total_rent", "creprice", d["avg_total_rent"], f"{name}|{month_tag}", "元/月")
        if d.get("rental_yield"):
            save_indicator("creprice_rental_yield", "creprice", d["rental_yield"], f"{name}|{month_tag}", "%")
        if d.get("rent_mom") is not None:
            save_indicator("creprice_rent_mom", "creprice", d["rent_mom"], f"{name}|{month_tag}", "%")
        if d.get("sale_price_wan"):
            save_indicator("creprice_sale_price", "creprice", d["sale_price_wan"], f"{name}|{month_tag}", "万元/㎡")

    summary = result.get("city_summary", {})
    if summary.get("avg_rent_per_sqm"):
        save_indicator("creprice_city_rent_avg", "creprice", summary["avg_rent_per_sqm"], month_tag, "元/月/㎡")
    if summary.get("avg_rental_yield"):
        save_indicator("creprice_city_yield_avg", "creprice", summary["avg_rental_yield"], month_tag, "%")
    if summary.get("avg_monthly_rent"):
        save_indicator("creprice_city_monthly_avg", "creprice", summary["avg_monthly_rent"], month_tag, "元/月")


def collect_fgw(dry_run: bool) -> None:
    logger.info("=== 采集: 上海市发改委（政策事件） ===")
    fc = FGWCollector(dry_run=dry_run)
    fc.run()


def collect_ghzyj(dry_run: bool) -> None:
    logger.info("=== 采集: 上海市规划资源局（增长雷达） ===")
    gc = GHZYJCollector(dry_run=dry_run)
    result = gc.run()
    for notice in result.get("notices", []):
        if not dry_run:
            save_raw(notice["source"], notice["url"], notice["title"], category="planning")
    mention_counts = result.get("mention_counts", {})
    for district, count in mention_counts.get("districts", {}).items():
        if count > 0 and not dry_run:
            save_indicator("ghzyj_district_mentions", "ghzyj", count, district, "条")
    for zone, count in mention_counts.get("growth_zones", {}).items():
        if count > 0 and not dry_run:
            save_indicator("ghzyj_zone_mentions", "ghzyj", count, zone, "条")


def run(dry_run: bool = False) -> None:
    init_db()
    if not dry_run:
        try:
            seed_policies()
        except Exception as e:
            logger.warning("种子政策导入失败: %s", e)
    logger.info("Pipeline 启动 (dry_run=%s)", dry_run)

    collect_tjj(dry_run)
    collect_pbc(dry_run)
    collect_zjw(dry_run)
    collect_beike(dry_run)
    collect_ghzyj(dry_run)
    collect_fgw(dry_run)
    # 政策ETL: 将raw_data中的文档迁移到policy_events
    if not dry_run:
        try:
            n = extract_from_raw()
            logger.info("政策ETL: %d 条事件入库", n)
        except Exception as e:
            logger.warning("政策ETL失败: %s", e)
    # 以下需要 Playwright，仅在非 dry-run 时运行
    if not dry_run:
        collect_landchina(dry_run)
        collect_fapai(dry_run)
        collect_creprice(dry_run)

    # 更新板块价格面板
    try:
        n = build_price_panel()
        logger.info("板块价格面板更新: %d 条", n)
    except Exception as e:
        logger.warning("板块面板更新失败: %s", e)

    # 事件→板块关联标注
    try:
        from src.analysis.event_block_matcher import match_all
        stats = match_all()
        logger.info("事件→板块标注: %d/%d 已关联", stats["matched"], stats["total"])
    except Exception as e:
        logger.warning("事件标注失败: %s", e)

    logger.info("Pipeline 完成")
