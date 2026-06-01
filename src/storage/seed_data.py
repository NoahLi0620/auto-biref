"""初始化事件研究框架的种子数据

- 板块定义 (50+ blocks)
- 政策类型枚举 (policy_category_dim)
- 板块→贝壳社区映射 (block_community_mapping)
"""

import logging
import sqlite3
from pathlib import Path

from src.storage.database import get_connection, DB_PATH

logger = logging.getLogger("storage.seed")

# ── 上海板块定义 ──
# 覆盖内环到外环的50+主要板块
# ring_road: 1=内环内, 2=内中环, 3=中外环, 4=外环外
# block_type: 老城核心/滨江/CBD/科创/居住/工业转型/远郊新城/国际社区

BLOCKS = [
    # 黄浦 (district_id=1, 内环内核心)
    (1, "黄浦", "新天地", 1, "老城核心", 0, 1.0, 2.5),
    (1, "黄浦", "豫园", 1, "老城核心", 0, 0.8, 2.8),
    (1, "黄浦", "老西门", 1, "老城核心", 0, 1.5, 3.5),
    (1, "黄浦", "董家渡", 1, "滨江", 0, 2.0, 2.0),
    (1, "黄浦", "打浦桥", 1, "居住", 0, 2.5, 4.0),
    # 静安 (district_id=2)
    (2, "静安", "南京西路", 1, "CBD", 0, 1.5, 3.0),
    (2, "静安", "静安寺", 1, "CBD", 0, 2.0, 3.5),
    (2, "静安", "大宁", 2, "居住", 0, 5.0, 8.0),
    (2, "静安", "市北高新", 3, "科创", 0, 8.0, 10.0),
    (2, "静安", "不夜城", 2, "居住", 0, 3.0, 4.0),
    # 徐汇 (district_id=3)
    (3, "徐汇", "徐家汇", 1, "CBD", 0, 3.5, 6.0),
    (3, "徐汇", "衡山路", 1, "老城核心", 0, 2.0, 5.0),
    (3, "徐汇", "漕河泾", 2, "科创", 0, 9.0, 10.0),
    (3, "徐汇", "龙华", 2, "滨江", 0, 4.0, 4.5),
    (3, "徐汇", "长桥", 3, "居住", 0, 10.0, 7.0),
    (3, "徐汇", "华泾", 4, "居住", 0, 14.0, 8.0),
    # 长宁 (district_id=4)
    (4, "长宁", "古北", 2, "国际社区", 0, 6.0, 7.0),
    (4, "长宁", "天山", 2, "居住", 0, 5.0, 6.0),
    (4, "长宁", "虹桥开发区", 2, "居住", 0, 7.0, 8.0),
    (4, "长宁", "西郊", 3, "居住", 0, 9.0, 9.0),
    # 虹口 (district_id=5)
    (5, "虹口", "北外滩", 1, "滨江", 0, 2.0, 1.5),
    (5, "虹口", "四川北路", 1, "居住", 0, 2.5, 3.0),
    (5, "虹口", "凉城", 2, "居住", 0, 6.0, 7.0),
    (5, "虹口", "曲阳", 2, "居住", 0, 5.0, 6.0),
    # 杨浦 (district_id=6)
    (6, "杨浦", "五角场", 2, "居住", 0, 8.0, 9.0),
    (6, "杨浦", "东外滩", 2, "滨江", 0, 4.0, 3.0),
    (6, "杨浦", "新江湾城", 3, "国际社区", 0, 10.0, 10.0),
    (6, "杨浦", "控江", 2, "居住", 0, 6.0, 7.0),
    # 普陀 (district_id=7)
    (7, "普陀", "长寿路", 1, "居住", 0, 3.0, 4.0),
    (7, "普陀", "桃浦", 3, "工业转型", 0, 12.0, 12.0),
    (7, "普陀", "万里", 2, "居住", 0, 8.0, 9.0),
    (7, "普陀", "长风", 2, "居住", 0, 6.0, 7.0),
    (7, "普陀", "真如", 2, "居住", 0, 7.0, 8.0),
    # 浦东 (district_id=8)
    (8, "浦东", "陆家嘴", 1, "CBD", 0, 2.0, 0.5),
    (8, "浦东", "前滩", 2, "滨江", 0, 8.0, 5.0),
    (8, "浦东", "张江", 3, "科创", 0, 14.0, 10.0),
    (8, "浦东", "金桥", 3, "科创", 0, 12.0, 8.0),
    (8, "浦东", "北蔡", 3, "居住", 0, 11.0, 8.0),
    (8, "浦东", "三林", 3, "居住", 0, 10.0, 7.0),
    (8, "浦东", "临港", 4, "远郊新城", 1, 60.0, 45.0),
    (8, "浦东", "花木", 2, "居住", 0, 7.0, 5.0),
    (8, "浦东", "唐镇", 4, "居住", 0, 20.0, 15.0),
    (8, "浦东", "川沙", 4, "远郊新城", 0, 30.0, 20.0),
    (8, "浦东", "世博", 2, "滨江", 0, 6.0, 4.0),
    # 闵行 (district_id=9)
    (9, "闵行", "莘庄", 3, "居住", 0, 16.0, 14.0),
    (9, "闵行", "七宝", 3, "居住", 0, 14.0, 12.0),
    (9, "闵行", "紫竹", 4, "科创", 0, 25.0, 20.0),
    (9, "闵行", "大零号湾", 3, "科创", 0, 18.0, 16.0),
    (9, "闵行", "虹桥枢纽", 3, "居住", 0, 12.0, 10.0),
    (9, "闵行", "颛桥", 4, "居住", 0, 20.0, 18.0),
    # 宝山 (district_id=10)
    (10, "宝山", "大华", 2, "居住", 0, 9.0, 10.0),
    (10, "宝山", "吴淞", 4, "工业转型", 0, 18.0, 15.0),
    (10, "宝山", "南大", 3, "工业转型", 0, 12.0, 12.0),
    (10, "宝山", "顾村", 4, "居住", 0, 20.0, 18.0),
    # 嘉定 (district_id=11)
    (11, "嘉定", "嘉定新城", 4, "远郊新城", 1, 30.0, 28.0),
    (11, "嘉定", "南翔", 4, "居住", 0, 22.0, 20.0),
    (11, "嘉定", "安亭", 4, "工业转型", 0, 35.0, 32.0),
    (11, "嘉定", "江桥", 3, "居住", 0, 15.0, 12.0),
    # 松江 (district_id=12)
    (12, "松江", "松江新城", 4, "远郊新城", 1, 35.0, 32.0),
    (12, "松江", "九亭", 4, "居住", 0, 20.0, 18.0),
    (12, "松江", "泗泾", 4, "居住", 0, 25.0, 22.0),
    # 青浦 (district_id=13)
    (13, "青浦", "青浦新城", 4, "远郊新城", 1, 40.0, 35.0),
    (13, "青浦", "徐泾", 4, "居住", 0, 22.0, 18.0),
    (13, "青浦", "西岑", 4, "科创", 0, 50.0, 45.0),
    # 奉贤 (district_id=14)
    (14, "奉贤", "奉贤新城", 4, "远郊新城", 1, 45.0, 42.0),
    (14, "奉贤", "南桥", 4, "居住", 0, 45.0, 42.0),
    # 金山 (district_id=15)
    (15, "金山", "金山新城", 4, "远郊新城", 0, 60.0, 55.0),
    (15, "金山", "石化", 4, "工业转型", 0, 62.0, 58.0),
    # 崇明 (district_id=16)
    (16, "崇明", "城桥", 4, "远郊新城", 0, 50.0, 40.0),
    (16, "崇明", "陈家镇", 4, "远郊新城", 0, 55.0, 45.0),
]

# ── 政策类型枚举 ──

POLICY_CATEGORIES = [
    ("NATIONAL_ZONE",     "国家级新区/特区/自贸区", 60, "国务院批复设立的国家级开发区域，信号最强"),
    ("METRO_APPROVAL",    "地铁线路发改委批复",     48, "尚未开工的地铁规划获批，领先房价2-4年"),
    ("METRO_OPENING",     "地铁开通运营",           0,  "已反映到价格中，超额收益窗口短"),
    ("METRO_CONSTRUCTION","地铁开工建设",           36, "开工到通车期间的预期效应"),
    ("INDUSTRIAL_ANCHOR", "重大产业项目落地",       36, "500亿+企业总部/工厂落位，直接带来高收入就业"),
    ("SCIENCE_PLATFORM",  "国家科创平台",           48, "国家实验室/综合性国家科学中心"),
    ("SCHOOL_RELOCATION", "重点学校跨区办学",       24, "市重点中小学分校落地，学区溢价期"),
    ("HOSPITAL_BRANCH",   "三甲医院分院",           24, "公共配套改善信号"),
    ("LAND_SUPPLY",       "土地出让公告",           6,  "具体地块拍卖，反映开发商预期"),
    ("NEW_TOWN_PLAN",     "新城/新区规划发布",      48, "五大新城/临港级别的总体规划发布"),
    ("REGULATION",        "行业管理规范",           0,  "住建委的工程质量类/招投标类文件，预期无α"),
    ("PURCHASE_POLICY",   "限购/信贷/税收政策",     3,  "需求侧调控，对价格有快速直接效应"),
    ("TAX_ADJUSTMENT",    "房产税/契税调整",        3,  "持有成本变化，影响投资预期"),
    ("INFRASTRUCTURE",     "重大基础设施建设",       36, "机场/高铁站/快速路/跨江通道"),
]

# ── 社区→板块映射（基于既有贝壳社区数据） ──
# 将现有40+贝壳社区按板块归类
COMMUNITY_BLOCK_MAP = [
    # 黄浦
    ("民心小区", "豫园"), ("东淮海公寓", "豫园"), ("永新花苑", "打浦桥"),
    ("卢湾都市花园", "打浦桥"), ("瀚林世家", "老西门"), ("东海园", "老西门"),
    ("电影华苑", "新天地"), ("爱建园", "打浦桥"),
    # 静安
    ("静安城", "不夜城"), ("慧芝湖花园", "大宁"), ("新湖明珠城", "不夜城"),
    # 徐汇
    ("万科华尔兹", "衡山路"), ("上钞苑", "长桥"), ("东方曼哈顿", "徐家汇"),
    # 长宁
    ("古北首席", "古北"), ("虹叶茗园", "虹桥开发区"),
    # 虹口
    ("虹叶花苑", "四川北路"),
    # 杨浦
    ("控江二村", "控江"),
    # 浦东
    ("中粮前滩海景壹号", "前滩"), ("大华锦绣华城", "北蔡"),
    ("世茂滨江花园", "陆家嘴"), ("仁恒滨江园", "陆家嘴"),
    ("沪东新村", "金桥"), ("锦博苑", "花木"),
    ("临沂大楼", "世博"), ("世博花园", "世博"),
    ("中芯花园18弄", "张江"),
    # 闵行
    ("上海康城", "莘庄"), ("罗秀苑", "颛桥"), ("嘉和花苑", "莘庄"), ("罗阳一村", "颛桥"),
    # 宝山
    ("丰水宝邸(东苑)", "大华"), ("宝城一村", "吴淞"), ("好旺花苑", "大华"),
    ("宝安新苑", "顾村"), ("枫庭丽苑", "顾村"),
    # 嘉定
    ("恒嘉花园", "嘉定新城"), ("保利西子湾", "南翔"), ("翔顺公寓", "南翔"),
    ("运旺新村阳光世家", "江桥"),
    # 松江
    ("奥林匹克花园", "九亭"), ("九城湖滨国际", "九亭"), ("同润菲诗艾伦", "泗泾"),
    # 青浦
    ("沁风雅泾", "徐泾"),
    # 奉贤
    ("阳升公寓", "南桥"),
    # 金山
    ("石化三村", "石化"), ("石化六村", "石化"),
    # 崇明
    ("凤辰乐苑", "陈家镇"),
    # 普陀
    ("黄陵小区", "万里"), ("东二小区", "长寿路"), ("福华花苑", "长寿路"),
    ("中远两湾城", "长寿路"),
    # 西郊
    ("西郊紫薇花园", "西郊"),
]


def seed():
    """初始化所有种子数据"""
    from src.storage.database import init_db
    init_db()  # 确保event study表存在
    conn = get_connection()
    c = conn.cursor()

    # 1. 板块定义
    c.execute("DELETE FROM blocks")
    for row in BLOCKS:
        district_id, district_name, block_name, ring_road, block_type, is_new_city, dist_pp, dist_lj = row
        c.execute(
            """INSERT INTO blocks (district_id, district_name, block_name, ring_road, block_type,
               is_new_city, distance_to_pp_km, distance_to_lj_km)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (district_id, district_name, block_name, ring_road, block_type, is_new_city, dist_pp, dist_lj),
        )
    logger.info("板块: %d 个", len(BLOCKS))

    # 2. 政策类型枚举
    c.execute("DELETE FROM policy_category_dim")
    for cat in POLICY_CATEGORIES:
        c.execute(
            "INSERT INTO policy_category_dim (category_code, category_name, expected_lead_time, description) VALUES (?, ?, ?, ?)",
            cat,
        )
    logger.info("政策类型: %d 个", len(POLICY_CATEGORIES))

    # 3. 社区→板块映射
    c.execute("DELETE FROM block_community_mapping")
    for community_name, block_name in COMMUNITY_BLOCK_MAP:
        block = c.execute("SELECT block_id FROM blocks WHERE block_name=?", (block_name,)).fetchone()
        if not block:
            logger.warning("板块不存在: %s (社区: %s)", block_name, community_name)
            continue
        # 从beike community_price数据中找到对应的code
        code_row = c.execute(
            "SELECT recorded_at FROM indicators WHERE indicator_id='beike_community_price' AND recorded_at LIKE ?",
            (f"{community_name}|%",),
        ).fetchone()
        code = community_name  # fallback
        if code_row:
            code = community_name

        c.execute(
            "INSERT INTO block_community_mapping (block_id, community_code, community_name) VALUES (?, ?, ?)",
            (block["block_id"], code, community_name),
        )
    logger.info("社区映射: %d 条", len(COMMUNITY_BLOCK_MAP))

    conn.commit()
    conn.close()
    logger.info("种子数据初始化完成")


def build_price_panel():
    """从贝壳社区价格数据聚合到板块价格面板"""
    conn = get_connection()
    c = conn.cursor()

    # 获取所有板块的社区列表
    blocks = c.execute(
        """SELECT b.block_id, b.block_name, bcm.community_name
           FROM blocks b
           JOIN block_community_mapping bcm ON b.block_id = bcm.block_id"""
    ).fetchall()

    # 按板块分组，聚合社区价格
    block_prices = {}
    for block in blocks:
        bid = block["block_id"]
        # 查找该社区的所有价格记录
        prices = c.execute(
            "SELECT value, recorded_at FROM indicators WHERE indicator_id='beike_community_price' AND recorded_at LIKE ?",
            (f"{block['community_name']}|%",),
        ).fetchall()
        for p in prices:
            month_tag = p["recorded_at"].split("|")[1] if "|" in p["recorded_at"] else None
            if not month_tag or len(month_tag) != 6:
                continue
            ym = f"{month_tag[:4]}-{month_tag[4:]}-01"
            if bid not in block_prices:
                block_prices[bid] = {}
            if ym not in block_prices[bid]:
                block_prices[bid][ym] = []
            block_prices[bid][ym].append(p["value"])

    # 写入面板
    inserted = 0
    for bid, months in block_prices.items():
        for ym, prices in months.items():
            if not prices:
                continue
            avg = sum(prices) / len(prices)
            median = sorted(prices)[len(prices) // 2]
            try:
                c.execute(
                    """INSERT OR REPLACE INTO block_price_panel
                       (block_id, year_month, avg_price_sqm, median_price_sqm, sample_size, data_source)
                       VALUES (?, ?, ?, ?, ?, 'beike')""",
                    (bid, ym, round(avg, 2), round(median, 2), len(prices)),
                )
                inserted += 1
            except Exception as e:
                logger.warning("写入面板失败: %s", e)

    conn.commit()
    conn.close()
    logger.info("板块价格面板: %d 条月度记录 (覆盖 %d 个板块)", inserted, len(block_prices))
    return inserted


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    seed()
    n = build_price_panel()
    print(f"面板数据: {n} 条")
