# 数据源可获取性审计报告

> 生成日期：2026-05-15
> 阶段：V1 Week 1 — 数据源可获取性测试 ✅ 完成

## 判定标准

| 判定 | 含义 |
|------|------|
| ✅ 可用 | 可合法抓取，数据结构清晰，可稳定获取，collector 已实现 |
| ⚠️ 部分可用 | 可访问但需 Playwright/动态渲染，或 URL 路径需补充调研 |
| ❌ 不可用 | DNS/IP 被封、法律禁止、或反爬无法突破 |

---

## 1. 上海市统计局 (tjj.sh.gov.cn)

**判定：✅ 可用 — collector 已实现**

### 可获取数据
| 栏目 | URL | 更新频率 | 历史回溯 | 数据格式 |
|------|-----|---------|---------|---------|
| 统计公报 | `tjj.sh.gov.cn/tjgb/` | 年度（每年3月发布） | 2021-2025 | HTML 结构化文本 |
| 季度GDP | `tjj.sh.gov.cn/ydsj2/` | 季度 | 2024 Q1 - 2026 Q1 | HTML + 表格 |
| 月度工业生产 | `tjj.sh.gov.cn/ydsj31/` | 月度 | 2025.3 - 2026.3 | HTML + 表格 |

### 已提取指标
GDP、GDP增速、新建商品住宅价格指数、二手住宅价格指数、CPI、人口、人均可支配收入、季度GDP分行业（9个行业 × 4个季度）

### 技术细节
- 静态 HTML，无需 JavaScript，requests + BeautifulSoup
- 无 CSRF/验证码，UTF-8
- 每個公报约 11,000 字符，章节结构固定

---

## 2. 中国人民银行 (pbc.gov.cn)

**判定：✅ 可用 — collector 已实现**

### 可获取数据
| 栏目 | URL | 更新频率 | 历史回溯 |
|------|-----|---------|---------|
| LPR 月度公告 | `pbc.gov.cn/.../3876551/` | 每月 20 日 | 12 条（2025.05 - 2026.04） |
| 房贷加权平均利率 | `pbc.gov.cn/.../5470606/` | 季度 | 4 条（2025 Q2 - 2026 Q1） |

### 已提取指标
1年期LPR、5年期以上LPR、商业性个人住房贷款加权平均利率

### 技术细节
- 静态 HTML，requests + BeautifulSoup
- URL 结构稳定，每条公告独立页面
- LPR 公告格式高度一致：`1年期LPR为X.X%，5年期以上LPR为X.X%`

---

## 3. 上海土地市场 (landchina.com + ghzyj.sh.gov.cn)

**判定：⚠️ 需 Playwright — 暂不可用**

### 全国站 (landchina.com)
- Vue.js SPA，数据通过 `api.landchina.com` 加载
- API 有鉴权保护，直接调用返回 `{"code": 301, "msg": "发生错误！请联系系统管理员！"}`
- 部分端点有 captcha 机制

### 上海站 (biz.ghzyj.sh.gov.cn/shtdsc/)
- 传统 JSP + jQuery 站点，SSL 老旧（需 legacy renegotiation 支持）
- 土地交易数据通过 JS 动态加载，无常驻 API 路径
- 搜索接口 `/shtdsc/wz/search.jspx` 可用但需要正确表单参数

### 已知 API 端点 (landchina.com)
```
/tGygg/transfer/list      — 出让公告列表
/tCjgs/deal/list          — 成交结果列表
/tGyjh/plan/list          — 供应计划列表
/tGyggZd/transfer/list    — 出让公告（另一版本）
/epstBulletin/market/list — 市场简报
/manage/ipSearch          — 搜索
```

### 结论
两个站点都需要 Playwright 获取数据，V1 阶段暂不实现。V2 优先处理。

---

## 4. 上海市住建委 (zjw.sh.gov.cn)

**判定：⚠️ 部分可用**

- 首页和公示公告页可达，静态 HTML
- 政策/统计栏目路径返回 404，需从首页 DOM 反向解析实际 URL
- 内容偏行政公告，数值型统计数据较少
- V1 低优先级

---

## 5. 上海网上房地产 (fangdi.com.cn)

**判定：❌ 不可用**

- DNS 解析失败，当前网络环境下域名不可达
- 替代方案：链家上海二手房数据（V2，需 Playwright）

---

## 6. 链家上海 (sh.lianjia.com)

**判定：待测试（V2 优先，需 Playwright 反爬）**

---

## 总结

| 优先级 | 数据源 | 判定 | 状态 |
|--------|--------|------|------|
| P0 | 上海市统计局 | ✅ | collector 已实现，已入库 |
| P0 | 中国人民银行 | ✅ | collector 已实现，已入库 |
| P1 | 上海土地市场 | ⚠️ | 需 Playwright，V2 处理 |
| P2 | 上海市住建委 | ⚠️ | URL 需补充调研 |
| P3 | 网上房地产 | ❌ | DNS 不可达 |
| — | 链家上海 | 待测 | V2 Playwright |
