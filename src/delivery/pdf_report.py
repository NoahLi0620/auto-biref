"""PDF 日报生成器

将 SQLite 中的数据渲染为格式化 PDF 日报，支持中文。
字体使用 Windows 系统自带的微软雅黑 + 黑体，无需额外安装。
"""

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from fpdf import FPDF

from src.storage.database import DB_PATH
from src.delivery.report import _load_thresholds, _detect_anomalies, _get_latest, SECTOR_LABELS

logger = logging.getLogger("delivery.pdf_report")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"

# 系统字体
FONT_REGULAR = "C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = "C:/Windows/Fonts/simhei.ttf"


class RadarPDF(FPDF):
    """自定义 PDF 类，带页眉页脚"""

    def __init__(self):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.add_font("CJK", "", FONT_REGULAR, uni=True)
        self.add_font("CJK", "B", FONT_BOLD, uni=True)
        self.set_auto_page_break(True, 18)

    def header(self):
        self.set_font("CJK", "B", 9)
        self.set_text_color(120, 120, 120)
        self.cell(0, 6, "上海房产经济雷达 · 事实日报", align="L")
        self.cell(0, 6, f"{datetime.now():%Y-%m-%d}", align="R", new_x="LMARGIN", new_y="NEXT")
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(3)

    def footer(self):
        self.set_y(-15)
        self.set_font("CJK", "", 7)
        self.set_text_color(160, 160, 160)
        self.cell(0, 8, f"第 {self.page_no()} 页  |  仅事实陈述，不做投资建议", align="C")

    def section_title(self, title: str):
        self.set_font("CJK", "B", 12)
        self.set_text_color(30, 60, 120)
        self.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(200, 200, 200)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(4)

    def body_text(self, text: str, size: int = 9):
        self.set_font("CJK", "", size)
        self.set_text_color(40, 40, 40)
        self.multi_cell(0, 5.5, text, align="L")

    def metric_table(self, headers: list[str], rows: list[list[str]], col_widths: list[float] = None):
        """渲染一个简单表格"""
        if not rows:
            self.body_text("（暂无数据）")
            self.ln(2)
            return

        # 计算列宽
        usable = self.w - self.l_margin - self.r_margin
        if col_widths is None:
            col_widths = [usable / len(headers)] * len(headers)

        # 表头
        self.set_font("CJK", "B", 8)
        self.set_fill_color(240, 244, 250)
        self.set_text_color(30, 60, 120)
        for i, h in enumerate(headers):
            self.cell(col_widths[i], 7, h, border=1, fill=True, align="C" if i > 0 else "L")
        self.ln()

        # 数据行
        self.set_font("CJK", "", 8)
        self.set_text_color(40, 40, 40)
        for row_idx, row in enumerate(rows):
            if row_idx % 2 == 1:
                self.set_fill_color(248, 248, 252)
            else:
                self.set_fill_color(255, 255, 255)
            for i, cell in enumerate(row):
                align = "C" if i > 0 else "L"
                self.cell(col_widths[i], 6.5, str(cell)[:40], border=1, fill=True, align=align)
            self.ln()
        self.ln(3)

    def anomaly_item(self, text: str, severity: str = "info"):
        color = { "warning": (200, 50, 30), "info": (80, 120, 180) }.get(severity, (80, 120, 180))
        prefix = "[!] " if severity == "warning" else "[i] "
        self.set_x(self.l_margin)
        self.set_font("CJK", "", 8)
        self.set_text_color(*color)
        # Strip emoji and special chars that CJK fonts lack
        clean = text.replace("⚠", "!").replace("ℹ", "i").replace("→", "->")
        short = (clean[:180] + "...") if len(clean) > 180 else clean
        self.multi_cell(self.w - self.l_margin - self.r_margin, 5.5, f"{prefix}{short}")


def generate_pdf() -> str:
    """生成 PDF 日报，返回文件路径"""
    now = datetime.now()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    # ── 采集基础数据 ──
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
    beike_avg = _get_latest(conn, "beike_avg_price")
    beike_median = _get_latest(conn, "beike_median_price")

    anomalies = _detect_anomalies(conn)

    # 政策动态
    policy_rows = []
    for row in conn.execute(
        "SELECT source, url, raw_content FROM raw_data "
        "WHERE source IN ('zjw_notice', 'zjw_regulation') "
        "ORDER BY fetched_at DESC LIMIT 10"
    ):
        policy_rows.append(row)

    # 社区价格
    comm_rows = list(conn.execute(
        "SELECT recorded_at, value FROM indicators WHERE indicator_id='beike_community_price' ORDER BY value DESC"
    ))

    # GDP 分行业
    gdp_q_title = gdp_q[1] if gdp_q else None
    sectors = {}
    if gdp_q_title:
        for eng_key, cn_label in SECTOR_LABELS.items():
            row = conn.execute(
                "SELECT value FROM indicators WHERE indicator_id=? AND recorded_at=?",
                (f"gdp_{eng_key}", gdp_q_title),
            ).fetchone()
            if row:
                g = conn.execute(
                    "SELECT value FROM indicators WHERE indicator_id=? AND recorded_at=?",
                    (f"gdp_{eng_key}_growth", gdp_q_title),
                ).fetchone()
                sectors[cn_label] = { "amount": row["value"], "growth": g["value"] if g else None }

    # 数据源状态
    source_rows = list(conn.execute(
        "SELECT source, COUNT(*) as cnt, MAX(fetched_at) as last FROM raw_data GROUP BY source"
    ))

    # 租金数据（一次性查出所有区的完整数据）
    rent_rows = []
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
        yield_row = conn.execute(
            "SELECT value FROM indicators WHERE indicator_id='creprice_rental_yield' AND recorded_at=?",
            (district_tag,)
        ).fetchone()
        rent_rows.append({
            "district": district_tag.split("|")[0],
            "rent": r["value"],
            "total": total["value"] if total else None,
            "price": price["value"] if price else None,
            "yield_val": yield_row["value"] if yield_row else None,
        })

    conn.close()

    # ═══════════════════════════════════════════════
    # 生成 PDF
    # ═══════════════════════════════════════════════
    pdf = RadarPDF()
    pdf.add_page()

    usable_w = pdf.w - pdf.l_margin - pdf.r_margin

    # ── 标题 ──
    pdf.set_font("CJK", "B", 20)
    pdf.set_text_color(20, 40, 80)
    pdf.cell(0, 12, "上海房产经济雷达", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("CJK", "", 11)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 8, "事实日报 · 仅陈述事实，不做投资建议", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("CJK", "", 8)
    pdf.cell(0, 5, f"生成时间: {now:%Y-%m-%d %H:%M}  |  数据更新: {now:%Y-%m-%d}", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # ── 1. 信贷环境 ──
    pdf.section_title("1. 信贷环境")
    credit_headers = ["指标", "最新值", "更新时间"]
    credit_rows = []
    if lpr_1y:
        credit_rows.append(["1年期 LPR", f"{lpr_1y[0]}%", str(lpr_1y[1])])
    if lpr_5y:
        credit_rows.append(["5年期以上 LPR", f"{lpr_5y[0]}%", str(lpr_5y[1])])
    if housing_rate:
        credit_rows.append(["房贷加权平均利率", f"{housing_rate[0]}%", str(housing_rate[1])])
    pdf.metric_table(credit_headers, credit_rows)

    # ── 2. 上海房价指数 ──
    pdf.section_title("2. 上海房价指数（上年=100）")
    price_headers = ["指标", "最新值", "数据年份", "同比变动"]
    price_rows = []
    if new_home_pi:
        d1 = "涨" if new_home_pi[0] > 100 else "跌"
        price_rows.append(["新建商品住宅", str(new_home_pi[0]), str(new_home_pi[1]), f"同比{d1}{abs(new_home_pi[0]-100):.1f}%"])
    if second_hand_pi:
        d2 = "涨" if second_hand_pi[0] > 100 else "跌"
        price_rows.append(["二手住宅", str(second_hand_pi[0]), str(second_hand_pi[1]), f"同比{d2}{abs(second_hand_pi[0]-100):.1f}%"])
    pdf.metric_table(price_headers, price_rows)

    # ── 3. 宏观经济 ──
    pdf.section_title("3. 上海宏观经济")
    macro_headers = ["指标", "最新值", "数据年份"]
    macro_rows = []
    if gdp_annual:
        macro_rows.append(["GDP", f"{gdp_annual[0]:.2f} 亿元", str(gdp_annual[1])])
    if gdp_growth:
        macro_rows.append(["GDP 增速", f"{gdp_growth[0]}%", str(gdp_growth[1])])
    if cpi:
        macro_rows.append(["CPI", str(cpi[0]), str(cpi[1])])
    if population:
        macro_rows.append(["常住人口", f"{population[0]} 万人", str(population[1])])
    if income:
        macro_rows.append(["人均可支配收入", f"{income[0]} 元", str(income[1])])
    if gdp_q:
        macro_rows.append(["最新季度GDP", f"{gdp_q[0]:.2f} 亿元", str(gdp_q[1])])
    pdf.metric_table(macro_headers, macro_rows)

    # ── 3.1 GDP分行业 ──
    if sectors and gdp_q_title:
        pdf.section_title(f"3.1 {gdp_q_title} — 分行业增加值")
        sector_headers = ["行业", "增加值（亿元）", "同比增速"]
        sector_rows = []
        for label, data in sorted(sectors.items(), key=lambda x: -x[1]["amount"]):
            g_str = f"{data['growth']:+.1f}%" if data["growth"] is not None else "—"
            sector_rows.append([label, f"{data['amount']:.2f}", g_str])
        pdf.metric_table(sector_headers, sector_rows)

    # ── 4. 各区租金行情 ──
    pdf.section_title("4. 上海各区租金行情 (creprice 实测)")
    if rent_rows:
        rent_headers = ["区", "整租（元/月/㎡）", "平均总价（元/月）", "房价（万/㎡）", "回报率"]
        rw = [usable_w * 0.12, usable_w * 0.25, usable_w * 0.24, usable_w * 0.20, usable_w * 0.16]
        rent_table_rows = []
        for r in rent_rows:
            rent_table_rows.append([
                r["district"],
                f"{r['rent']:.2f}",
                f"{r['total']:,.0f}" if r["total"] else "?",
                f"{r['price']:.2f}" if r["price"] else "?",
                f"{r['yield_val']:.2f}%" if r["yield_val"] else "?",
            ])
        pdf.metric_table(rent_headers, rent_table_rows, rw)
    else:
        pdf.body_text("暂无租金数据。运行 python run.py 采集。")
    pdf.ln(2)

    # ── 5. 贝壳社区价格 ──
    pdf.section_title("5. 贝壳二手房社区价格")
    if beike_avg or beike_median:
        pdf.body_text(f"采样均价: {beike_avg[0]:,.0f} 元/㎡  |  中位数: {beike_median[0]:,.0f} 元/㎡  |  共 {len(comm_rows)} 个社区")
    pdf.ln(2)

    if comm_rows:
        comm_headers = ["排名", "小区", "均价（元/㎡）", "数据月份"]
        cw = [10, usable_w * 0.45, 28, 22]
        all_rows = []
        for i, row in enumerate(comm_rows):
            parts = row["recorded_at"].split("|")
            name = parts[0][:16] if parts else "?"
            month = parts[1] if len(parts) > 1 else "?"
            month_str = f"{month[:4]}-{month[4:]}" if len(month) == 6 else month
            all_rows.append([str(i+1), name, f"{row['value']:,.0f}", month_str])
        pdf.metric_table(comm_headers, all_rows, cw)

    # ── 5. 政策动态 ──
    pdf.section_title("6. 政策动态（上海市住建委）")
    if policy_rows:
        for i, p in enumerate(policy_rows[:8]):
            source_label = "[规范性文件]" if "regulation" in p["source"] else "[通知]"
            title = (p["raw_content"] or "无标题")[:80].replace("|", "/")
            pdf.body_text(f"{source_label} {title}", 7)
            url = p["url"] or ""
            if url:
                pdf.set_x(pdf.l_margin)
                pdf.set_font("CJK", "", 6)
                pdf.set_text_color(60, 100, 180)
                pdf.cell(0, 4, url, link=url, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1.5)
    else:
        pdf.body_text("暂无新政策或通知。")
    pdf.ln(2)

    # ── 6. 异常检测 ──
    pdf.section_title("7. 异常检测")
    if anomalies:
        for a in anomalies:
            pdf.anomaly_item(a["description"], a.get("severity", "info"))
    else:
        pdf.body_text("当前无超出阈值的异常变动。各指标均在正常范围内。")
    pdf.ln(3)

    # ── 8. 区域增长雷达 ──
    pdf.section_title("8. 区域增长潜力雷达")
    pdf.body_text("评分维度：政策关注度(30%) + 地铁基建(25%) + 价格洼地(20%) + 产业定位(15%) + 开发强度(10%)", 8)
    pdf.ln(2)
    try:
        from src.analysis.growth_radar import analyze as growth_analyze
        gr = growth_analyze()
        growth_headers = ["排名", "区域", "得分", "等级", "房价", "地铁", "增长催化剂"]
        gw = [10, 12, 10, 28, 14, 12, usable_w * 0.55]
        growth_rows = []
        for r in gr["rankings"][:16]:
            price_str = f"{r['price']:.1f}万" if r["price"] else "?"
            metro_str = f"{r['metro_lines']}条" if r["metro_lines"] else "—"
            zones_str = ", ".join(r["growth_zones"][:2]) if r["growth_zones"] else "—"
            growth_rows.append([
                str(len(growth_rows) + 1), r["district"], str(r["score"]),
                r["grade"], price_str, metro_str, zones_str,
            ])
        pdf.metric_table(growth_headers, growth_rows, gw)

        # A-level detail
        a_level = [r for r in gr["rankings"] if r["grade"].startswith("A")]
        if a_level:
            pdf.ln(2)
            pdf.set_font("CJK", "B", 9)
            pdf.set_text_color(30, 60, 120)
            pdf.cell(0, 6, "重点关注 A 级区域:", new_x="LMARGIN", new_y="NEXT")
            for r in a_level:
                pdf.body_text(f"  • {r['district']}: " + "; ".join(r["signals"]), 8)
    except Exception as e:
        pdf.body_text(f"增长雷达暂不可用: {e}", 8)
    pdf.ln(2)

    # ── 9. 数据源状态 ──
    pdf.section_title("9. 数据源状态")
    source_labels = {
        "tjj_tjgb": "上海市统计局·公报",
        "tjj_ydsj2": "上海市统计局·季度GDP",
        "pbc_lpr": "中国人民银行·LPR",
        "pbc_housing_rate": "中国人民银行·房贷利率",
        "zjw_notice": "上海市住建委·通知",
        "zjw_regulation": "上海市住建委·规范性文件",
        "beike_xiaoqu": "贝壳找房·小区列表",
    }
    source_lines = []
    for row in source_rows:
        label = source_labels.get(row["source"], row["source"])
        source_lines.append(f"  • {label}: {row['cnt']} 条记录，最近更新 {row['last'][:16]}")
    source_lines.append(f"  • 贝壳找房·社区价格: {len(comm_rows)} 条指标")
    pdf.body_text("\n".join(source_lines), 8)

    # ── 保存 ──
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"daily_{now:%Y%m%d_%H%M}.pdf"
    filepath = REPORTS_DIR / filename
    pdf.output(str(filepath))
    logger.info("PDF 日报已生成: %s", filepath)
    return str(filepath)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    path = generate_pdf()
    print(f"PDF 已生成: {path}")
