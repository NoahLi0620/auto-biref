"""数据采集入口脚本

用法:
  python run.py                # 正常采集
  python run.py --dry-run      # 模拟运行，不写库
  python run.py --report       # 采集 → 生成日报
  python run.py --pdf          # 采集 → 生成 PDF 日报
  python run.py --push         # 采集 → 生成日报 → 推送
"""

import argparse
import logging
import sqlite3
import sys
from datetime import datetime

from src.delivery.push import push_daily
from src.delivery.report import generate as generate_report
from src.pipeline import run as pipeline_run
from src.storage.database import DB_PATH, init_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("data/pipeline.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("runner")


def print_summary() -> None:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    print("\n" + "=" * 50)
    print(f"  上海房产经济雷达 — 数据快照 ({datetime.now():%Y-%m-%d %H:%M})")
    print("=" * 50)

    print("\n── 数据源 ──")
    for row in c.execute(
        "SELECT source, count(*) as cnt FROM raw_data GROUP BY source"
    ):
        print(f"  {row['source']}: {row['cnt']} 条原始数据")

    # 贝壳指标（仅存 indicators，不存 raw_data）
    for row in c.execute(
        "SELECT indicator_id, count(*) as cnt FROM indicators WHERE source='beike' GROUP BY indicator_id"
    ):
        print(f"  beike ({row['indicator_id']}): {row['cnt']} 条指标")

    print("\n── 5年期 LPR ──")
    for row in c.execute(
        "SELECT recorded_at, value FROM indicators WHERE indicator_id='lpr_5y' ORDER BY recorded_at DESC LIMIT 6"
    ):
        print(f"  {row['recorded_at']}: {row['value']}%")

    print("\n── 房贷加权平均利率 ──")
    for row in c.execute(
        "SELECT recorded_at, value FROM indicators WHERE indicator_id='housing_loan_rate' ORDER BY recorded_at DESC"
    ):
        print(f"  {row['recorded_at']}: {row['value']}%")

    print("\n── 上海房价指数 ──")
    for row in c.execute(
        "SELECT indicator_id, value, recorded_at FROM indicators WHERE indicator_id IN ('new_home_price_index', 'second_hand_price_index')"
    ):
        label = "新建商品住宅" if "new" in row["indicator_id"] else "二手住宅"
        print(f"  {label}: {row['value']} ({row['recorded_at']}年)")

    print("\n── GDP ──")
    for row in c.execute(
        "SELECT recorded_at, value FROM indicators WHERE indicator_id='gdp_quarterly' AND recorded_at LIKE '%年%' AND recorded_at NOT LIKE '%前三季度%' AND recorded_at NOT LIKE '%上半年%' AND recorded_at NOT LIKE '%1季度%' ORDER BY recorded_at DESC LIMIT 2"
    ):
        print(f"  {row['recorded_at']}: {row['value']} 亿元")

    conn.close()
    print()


def main():
    parser = argparse.ArgumentParser(description="上海房产经济雷达 — 数据采集")
    parser.add_argument("--dry-run", action="store_true", help="模拟运行，不写库")
    parser.add_argument("--report", action="store_true", help="采集后生成日报")
    parser.add_argument("--push", action="store_true", help="采集 → 日报 → 推送到微信/邮箱")
    parser.add_argument("--pdf", action="store_true", help="采集后生成 PDF 日报")
    args = parser.parse_args()

    init_db()

    try:
        pipeline_run(dry_run=args.dry_run)
    except Exception as e:
        logger.error("Pipeline 异常: %s", e, exc_info=True)

    if args.report or args.push:
        print_summary()

    if args.pdf:
        from src.delivery.pdf_report import generate_pdf
        pdf_path = generate_pdf()
        print(f"PDF 日报已生成: {pdf_path}")

    if args.push:
        logger.info("生成日报...")
        report = generate_report()
        logger.info("推送日报...")
        results = push_daily(report)
        for channel, ok in results.items():
            status = "成功" if ok else "失败/跳过"
            print(f"  [{channel}] {status}")


if __name__ == "__main__":
    main()
