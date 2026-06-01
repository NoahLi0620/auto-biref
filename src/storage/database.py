"""数据库初始化和管理"""

import hashlib
import logging
import sqlite3
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "radar.db"

logger = logging.getLogger("storage.database")

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    url TEXT,
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    raw_content TEXT,
    content_hash TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS indicators (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    indicator_id TEXT NOT NULL,
    source TEXT NOT NULL,
    value REAL,
    unit TEXT,
    recorded_at TEXT NOT NULL,
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(indicator_id, source, recorded_at)
);

CREATE TABLE IF NOT EXISTS anomalies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    indicator_id TEXT NOT NULL,
    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    description TEXT,
    severity TEXT DEFAULT 'info'
);
"""

# ── 事件研究框架 (Event Study Framework) ──
# 用于政策事件→板块超额收益的回测分析

EVENT_STUDY_SCHEMA = """
-- 政策事件主表
CREATE TABLE IF NOT EXISTS policy_events (
    event_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    publish_date        DATE NOT NULL,
    effective_date      DATE,
    issuer_level        INTEGER NOT NULL,       -- 1=国务院/中央, 2=部委, 3=市政府, 4=市级部门, 5=区政府, 6=区级部门
    issuer_name         TEXT NOT NULL,
    document_number     TEXT,
    document_title      TEXT NOT NULL,
    document_url        TEXT,
    document_full_text  TEXT,
    policy_category     TEXT NOT NULL,           -- 见 policy_category_dim
    policy_subcategory  TEXT,
    signal_strength     INTEGER,                -- 1-5
    is_binding          INTEGER DEFAULT 1,      -- 1=约束性, 0=预期性
    source_system       TEXT,
    crawled_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    parsed_at           TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_pe_date ON policy_events(publish_date);
CREATE INDEX IF NOT EXISTS idx_pe_issuer ON policy_events(issuer_level);
CREATE INDEX IF NOT EXISTS idx_pe_category ON policy_events(policy_category);

-- 板块维度表
CREATE TABLE IF NOT EXISTS blocks (
    block_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    block_name          TEXT NOT NULL UNIQUE,
    block_name_en       TEXT,
    district_id         INTEGER NOT NULL,
    district_name       TEXT NOT NULL,
    center_lat          REAL,
    center_lng          REAL,
    distance_to_pp_km   REAL,                   -- 到人民广场
    distance_to_lj_km   REAL,                   -- 到陆家嘴
    ring_road           INTEGER,                -- 1=内环内, 2=内中环, 3=中外环, 4=外环外
    block_type          TEXT,
    is_new_city         INTEGER DEFAULT 0,
    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 事件-板块关联表 (多对多)
CREATE TABLE IF NOT EXISTS event_block_mapping (
    mapping_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id            INTEGER NOT NULL,
    block_id            INTEGER NOT NULL,
    relevance_score     REAL,                   -- 0-1
    impact_direction    INTEGER,                -- +1=利好, -1=利空, 0=中性
    mention_count       INTEGER DEFAULT 0,
    mention_context     TEXT,
    tagged_by           TEXT DEFAULT 'rule',    -- 'rule', 'llm', 'human'
    tagged_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    confidence          REAL,
    UNIQUE(event_id, block_id)
);
CREATE INDEX IF NOT EXISTS idx_ebm_block ON event_block_mapping(block_id);

-- 板块价格面板数据 (每月每板块一行 — 事件研究的label)
CREATE TABLE IF NOT EXISTS block_price_panel (
    panel_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    block_id            INTEGER NOT NULL,
    year_month          DATE NOT NULL,           -- 月份首日
    avg_price_sqm       REAL,
    median_price_sqm    REAL,
    price_index         REAL,
    transaction_count   INTEGER,
    listing_count       INTEGER,
    new_listing_count   INTEGER,
    avg_days_on_market  INTEGER,
    price_yoy           REAL,
    price_mom           REAL,
    excess_return_yoy   REAL,                   -- 相对全市的超额收益(年化)
    sample_size         INTEGER,
    data_source         TEXT DEFAULT 'beike',
    UNIQUE(block_id, year_month)
);
CREATE INDEX IF NOT EXISTS idx_bpp_month ON block_price_panel(year_month);

-- 政策类型维度表
CREATE TABLE IF NOT EXISTS policy_category_dim (
    category_code       TEXT PRIMARY KEY,
    category_name       TEXT NOT NULL,
    expected_lead_time  INTEGER,                -- 预期领先反应月数
    historical_hit_rate REAL,                   -- 历史兑现率(回测后填充)
    description         TEXT
);

-- 事件研究结果表 (回测产出)
CREATE TABLE IF NOT EXISTS event_study_results (
    result_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id            INTEGER NOT NULL,
    block_id            INTEGER NOT NULL,
    window_start_months INTEGER,
    window_end_months   INTEGER,
    car_value           REAL,                   -- 累积超额收益
    car_tstat           REAL,
    car_pvalue          REAL,
    benchmark           TEXT DEFAULT 'shanghai_avg',
    computed_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (event_id) REFERENCES policy_events(event_id),
    FOREIGN KEY (block_id) REFERENCES blocks(block_id)
);

-- 板块→贝壳社区映射表 (用于ETL聚合)
CREATE TABLE IF NOT EXISTS block_community_mapping (
    mapping_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    block_id            INTEGER NOT NULL,
    community_code      TEXT NOT NULL,           -- 贝壳小区code
    community_name      TEXT NOT NULL,
    FOREIGN KEY (block_id) REFERENCES blocks(block_id)
);
CREATE INDEX IF NOT EXISTS idx_bcm_code ON block_community_mapping(community_code);
"""


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_connection()
    conn.executescript(SCHEMA)
    conn.executescript(EVENT_STUDY_SCHEMA)
    conn.commit()
    conn.close()


def save_raw(source: str, url: str, content: str, category: str = "") -> bool:
    """保存原始数据。返回 True 表示新增，False 表示已存在（去重）。"""
    content_hash = hashlib.md5(url.encode()).hexdigest()
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO raw_data (source, category, url, raw_content, content_hash) VALUES (?, ?, ?, ?, ?)",
            (source, category, url, content, content_hash),
        )
        conn.commit()
        logger.info("raw_data 写入成功: %s", source)
        return True
    except sqlite3.IntegrityError:
        logger.debug("raw_data 已存在，跳过: %s", source)
        return False
    finally:
        conn.close()


def save_indicator(
    indicator_id: str,
    source: str,
    value: float,
    recorded_at: str,
    unit: Optional[str] = None,
) -> bool:
    """保存指标值。每 (indicator_id, source, recorded_at) 唯一。"""
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO indicators (indicator_id, source, value, unit, recorded_at)
               VALUES (?, ?, ?, ?, ?)""",
            (indicator_id, source, value, unit, recorded_at),
        )
        conn.commit()
        logger.info("indicator 写入成功: %s = %s", indicator_id, value)
        return True
    except sqlite3.IntegrityError:
        logger.debug("indicator 已存在: %s @ %s", indicator_id, recorded_at)
        return False
    finally:
        conn.close()

