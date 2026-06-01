# 上海房产经济雷达 (Shanghai Radar)

个人投研系统 — 用一手数据消除上海房产/经济市场的信息差。

## 快速开始

```bash
pip install -r requirements.txt
cp .env.example .env   # 编辑 .env 填入 DeepSeek API Key
python -m src.storage.database   # 初始化数据库
python -m src.pipeline   # 运行 pipeline（dry-run 模式）
```

## 项目结构

```
shanghai-radar/
├── config/            # YAML 配置（数据源、指标）
├── src/
│   ├── collectors/    # 数据采集层
│   ├── processors/    # 数据清洗、结构化
│   ├── storage/       # SQLite 数据库
│   ├── analysis/      # 异常检测、趋势对比
│   ├── delivery/      # 日报推送
│   └── pipeline.py    # 主流程编排
├── data/raw/          # 原始数据（永久保存）
├── reports/           # 生成的简报
└── tests/
```

## 方法论

1. 只用一手数据源（政府数据、官方统计、权威机构原始报告）
2. 数据决定结论，不预设板块、不预设观点
3. AI 负责采集、清洗、结构化、异常检测；判断和决策由人做
