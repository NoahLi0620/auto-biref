"""政策事件 ETL

从 raw_data 中提取 ZJW 和 GHZYJ 文档，迁移到 policy_events 表，
并基于规则自动标注 issuer_level、policy_category、is_binding。
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from src.storage.database import get_connection

logger = logging.getLogger("processors.policy_etl")

# ── 发文机关→层级映射 ──
ISSUER_LEVEL_MAP = {
    "国务院": 1, "中共中央": 1, "中央": 1,
    "发改委": 2, "住建部": 2, "自然资源部": 2, "交通运输部": 2, "教育部": 2,
    "国家发展改革委": 2, "住房城乡建设部": 2,
    "市政府": 3, "上海市人民政府": 3,
    "市住建委": 4, "市规划资源局": 4, "市发改委": 4, "市交通委": 4, "市教委": 4,
    "上海市住房和城乡建设管理委员会": 4, "上海市规划和自然资源局": 4,
    "区住建委": 5, "区规划局": 5, "区政府": 5,
    "区级部门": 6,
}

# ── 关键词→政策类型 ──
CATEGORY_PATTERNS = [
    (["临港", "新片区", "自贸区", "保税区", "国家级新区"], "NATIONAL_ZONE"),
    (["轨道交通", "地铁", "轨交", "线路", "19号线", "20号线", "21号线", "23号线", "示范区线", "崇明线", "南汇支线", "站点", "车站"],
     "METRO_CONSTRUCTION"),
    (["地铁开通", "通车", "试运营"], "METRO_OPENING"),
    (["产业基地", "产业园", "产业区", "开发区", "高新区", "芯片", "半导体", "生物医药", "人工智能", "智能制造", "大飞机"],
     "INDUSTRIAL_ANCHOR"),
    (["国家实验室", "科学中心", "科创中心", "科技创新", "张江科学城", "大零号湾", "西岑科创"],
     "SCIENCE_PLATFORM"),
    (["学校", "学区", "教育", "中小学", "市重点", "分校", "办学"], "SCHOOL_RELOCATION"),
    (["三甲", "医院", "医疗", "分院"], "HOSPITAL_BRANCH"),
    (["土地出让", "地块", "拍卖", "挂牌出让", "招拍挂", "基准地价"], "LAND_SUPPLY"),
    (["新城规划", "新城建设", "总体规划", "控制性详细规划", "总规", "分区规划", "单元规划"], "NEW_TOWN_PLAN"),
    (["工程质量", "招投标", "竣工验收", "施工许可", "材料认定", "标准规范", "暂停.*交易服务"],
     "REGULATION"),
    (["限购", "限贷", "首付", "契税", "房产税", "信贷政策", "购房资格", "认房认贷"],
     "PURCHASE_POLICY"),
    (["契税", "房产税", "增值税", "个人所得税", "印花税"], "TAX_ADJUSTMENT"),
    (["机场", "高铁站", "快速路", "跨江通道", "隧道", "桥梁", "枢纽"],
     "INFRASTRUCTURE"),
    (["安置住房", "保障房", "共有产权", "租赁住房", "公租房", "廉租房"], "REGULATION"),
]

# ── 来源→默认发布机关 ──
SOURCE_ISSUER = {
    "zjw_notice": ("上海市住房和城乡建设管理委员会", 4),
    "zjw_regulation": ("上海市住房和城乡建设管理委员会", 4),
    "ghzyj_notice": ("上海市规划和自然资源局", 4),
    "tjj_tjfx": ("上海市统计局", 4),
}


def _extract_date(text: str, url: str) -> Optional[str]:
    """从文本或URL中提取发布日期"""
    # URL中的日期: /20260415/ 或 /202604/
    m = re.search(r"/(\d{8})/", url)
    if m:
        d = m.group(1)
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    # 文本中的日期
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    # 发布/印发日期
    m = re.search(r"(\d{4})年(\d{1,2})月", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-01"
    return None


def _extract_document_number(text: str) -> Optional[str]:
    """提取文号"""
    m = re.search(r"[（(](\d{4})[）)]\s*(\d+)号", text)
    if m:
        return f"〔{m.group(1)}〕{m.group(2)}号"
    # 常见格式: 沪府发〔2019〕23号, 国发〔2019〕23号
    m = re.search(r"([一-龥]+发)[〔（(]\s*(\d{4})\s*[〕）)]\s*(\d+)\s*号", text)
    if m:
        return f"{m.group(1)}〔{m.group(2)}〕{m.group(3)}号"
    return None


def _classify_category(text: str) -> str:
    """基于关键词匹配分类政策类型"""
    for keywords, category in CATEGORY_PATTERNS:
        for kw in keywords:
            if kw in text:
                return category
    return "REGULATION"


def _determine_binding(text: str, category: str) -> int:
    """判断是约束性还是预期性"""
    # 规划类文件中"要""将""拟"是预期性，"批复""同意""批准"是约束性
    binding_keywords = ["批复", "同意", "批准", "通过", "施行", "生效", "公布", "发布"]
    non_binding_keywords = ["规划纲要", "远景", "展望", "目标", "愿景", "征求意见"]
    for kw in non_binding_keywords:
        if kw in text:
            return 0
    for kw in binding_keywords:
        if kw in text:
            return 1
    # 某些类型默认约束性强
    if category in ("NATIONAL_ZONE", "METRO_APPROVAL", "METRO_OPENING", "PURCHASE_POLICY", "TAX_ADJUSTMENT"):
        return 1
    return 1  # default to binding


def _compute_signal_strength(issuer_level: int, is_binding: int, category: str) -> int:
    """计算信号强度 1-5"""
    # 基础分：层级越高信号越强
    base = {1: 5, 2: 4, 3: 4, 4: 3, 5: 2, 6: 1}.get(issuer_level, 3)
    # 约束性加分
    if is_binding:
        base += 1
    # 某些类型天然强信号
    strong_categories = ["NATIONAL_ZONE", "METRO_APPROVAL", "PURCHASE_POLICY", "NEW_TOWN_PLAN"]
    if category in strong_categories:
        base += 1
    return min(5, max(1, base))


def _extract_effective_date(text: str) -> Optional[str]:
    """提取实施日期"""
    m = re.search(r"自(\d{4})年(\d{1,2})月(\d{1,2})日[起开]?施行", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"自.{0,10}(\d{4})年(\d{1,2})月(\d{1,2})日[起开]?施行", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return None


def extract_from_raw() -> int:
    """从 raw_data 提取政策事件，去重插入 policy_events"""
    conn = get_connection()
    c = conn.cursor()

    # 只处理政策相关来源
    rows = c.execute(
        """SELECT id, source, url, raw_content, fetched_at
           FROM raw_data
           WHERE source IN ('zjw_notice', 'zjw_regulation', 'ghzyj_notice', 'tjj_tjfx')
           ORDER BY fetched_at"""
    ).fetchall()

    inserted = 0
    skipped = 0

    for row in rows:
        text = (row["raw_content"] or "").strip()
        if len(text) < 20:
            skipped += 1
            continue

        # 去重：检查URL是否已存在
        existing = c.execute(
            "SELECT event_id FROM policy_events WHERE document_url=?",
            (row["url"],)
        ).fetchone()
        if existing:
            skipped += 1
            continue

        # 提取字段
        publish_date = _extract_date(text, row["url"]) or row["fetched_at"][:10]
        effective_date = _extract_effective_date(text)
        issuer_name, issuer_level = SOURCE_ISSUER.get(
            row["source"], ("未知", 4)
        )
        document_number = _extract_document_number(text)
        category = _classify_category(text)
        is_binding = _determine_binding(text, category)
        signal_strength = _compute_signal_strength(issuer_level, is_binding, category)

        # 提取/截断标题
        title = text[:200] if len(text) > 200 else text

        try:
            c.execute(
                """INSERT INTO policy_events
                   (publish_date, effective_date, issuer_level, issuer_name,
                    document_number, document_title, document_url, document_full_text,
                    policy_category, signal_strength, is_binding, source_system)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    publish_date, effective_date, issuer_level, issuer_name,
                    document_number, title, row["url"], text,
                    category, signal_strength, is_binding, row["source"],
                ),
            )
            inserted += 1
        except Exception as e:
            logger.warning("插入失败: %s - %s", row["url"][:60], e)
            skipped += 1

    conn.commit()

    # 统计
    category_stats = {}
    for r in c.execute(
        "SELECT policy_category, COUNT(*) as n FROM policy_events GROUP BY policy_category"
    ):
        category_stats[r["policy_category"]] = r["n"]

    conn.close()
    logger.info(
        "ETL完成: %d 条插入, %d 条跳过. 分类: %s",
        inserted, skipped, category_stats,
    )
    return inserted


# ── CLI ──

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    from src.storage.database import init_db
    init_db()
    n = extract_from_raw()
    print(f"\n迁移完成: {n} 条政策事件入库")

    # 展示分类结果
    import sqlite3
    conn2 = sqlite3.connect(str(Path(__file__).resolve().parent.parent.parent / "data" / "radar.db"))
    conn2.row_factory = sqlite3.Row
    print("\n=== 政策事件总结 ===")
    for r in conn2.execute("SELECT policy_category, COUNT(*) as n FROM policy_events GROUP BY policy_category ORDER BY n DESC"):
        cat_name = conn2.execute("SELECT category_name FROM policy_category_dim WHERE category_code=?", (r["policy_category"],)).fetchone()
        label = cat_name["category_name"] if cat_name else r["policy_category"]
        print(f"  {label}: {r['n']} 条")
    print(f"\n发文字号样例:")
    for r in conn2.execute("SELECT document_number, document_title FROM policy_events WHERE document_number IS NOT NULL LIMIT 3"):
        print(f"  {r['document_number']}: {r['document_title'][:80]}")
    conn2.close()
