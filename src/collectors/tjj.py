"""上海市统计局数据采集器

覆盖栏目：
- tjgb/  年度统计公报（房价指数、GDP、人口等）
- ydsj2/ 季度 GDP 分行业数据
- tjfx/  房地产市场年度综述（均价、成交面积、投资额、新开工等）
- sjxx/  月度数据（房地产开发经营、CPI、PPI）
"""

import logging
import re
from datetime import date
from typing import Any, Optional

import requests
from bs4 import BeautifulSoup

from src.config import get_sources

logger = logging.getLogger("collector.tjj")

BASE_URL = "https://tjj.sh.gov.cn"


class TJJCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        )

    def fetch_bulletin_list(self) -> list[dict[str, str]]:
        """获取统计公报列表页，返回 [(标题, URL), ...]"""
        url = f"{BASE_URL}/tjgb/"
        logger.info("获取公报列表: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        items = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if not title or len(title) < 10:
                continue
            # 只收集"统计公报"类
            if "统计公报" not in title and "经济普查" not in title:
                continue
            full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
            items.append({"title": title, "url": full_url, "source": "tjj_tjgb"})

        logger.info("找到 %d 篇公报", len(items))
        return items

    def fetch_bulletin(self, url: str) -> dict[str, Any]:
        """抓取一篇统计公报，提取关键指标"""
        logger.info("抓取公报: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        content_div = soup.find("div", class_="content") or soup.find("article")
        if not content_div:
            body = soup.find("body")
            text = body.get_text(separator="\n", strip=True) if body else ""
        else:
            text = content_div.get_text(separator="\n", strip=True)

        return {
            "url": url,
            "text": text,
            "chars": len(text),
            "indicators": self._extract_indicators(text),
        }

    def _extract_indicators(self, text: str) -> dict[str, Optional[float]]:
        """从公报文本中提取关键房产/经济指标"""
        indicators: dict[str, Optional[float]] = {}

        patterns = {
            "gdp": r"地区生产总值[^\d]*([\d,.]+)\s*亿元",
            "gdp_growth": r"比上年增长\s*([\d.]+)%",
            "new_home_price_index": r"新建商品住宅销售价格指数[^\d]*(\d+\.?\d*)",
            "second_hand_price_index": r"二手住宅销售价格指数[^\d]*(\d+\.?\d*)",
            "cpi": r"居民消费价格指数[^\d]*(\d+\.?\d*)",
            "real_estate_added_value": r"房地产业增加值[^\d]*([\d,.]+)\s*亿元",
            "population": r"至年末.*?全市常住人口[^\d]*(\d+\.?\d*)",
            "disposable_income": r"居民人均可支配收入[^\d]*([\d,.]+)\s*元",
        }

        for key, pat in patterns.items():
            m = re.search(pat, text)
            if m:
                try:
                    indicators[key] = float(m.group(1).replace(",", ""))
                except ValueError:
                    indicators[key] = None
            else:
                indicators[key] = None

        logger.info("提取指标: %s", {k: v for k, v in indicators.items() if v is not None})
        return indicators

    def fetch_quarterly_gdp(self) -> list[dict[str, Any]]:
        """获取季度 GDP 数据列表"""
        url = f"{BASE_URL}/ydsj2/"
        logger.info("获取季度GDP列表: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        items = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if "上海市生产总值" not in title:
                continue
            if not re.search(r"\d{4}年", title):
                continue  # 跳过索引页链接
            full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
            items.append({"title": title, "url": full_url, "source": "tjj_ydsj2"})

        logger.info("找到 %d 条季度GDP记录", len(items))
        return items

    def fetch_quarterly_gdp_detail(self, url: str) -> dict[str, Any]:
        """解析单条季度 GDP 页面"""
        logger.info("抓取季度GDP: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        content = soup.find("div", id="container") or soup.find("article")
        text = content.get_text(separator=" ", strip=True) if content else ""

        # 合并多余空白以便正则匹配
        text = re.sub(r"\s+", " ", text)

        result: dict[str, Any] = {"url": url, "text": text, "sectors": {}}

        total_m = re.search(r"地区生产总值\s+([\d,.]+)\s+([\d.-]+)", text)
        if total_m:
            result["gdp_amount"] = float(total_m.group(1).replace(",", ""))
            result["gdp_growth"] = float(total_m.group(2))

        sector_map = {
            "工业": "industry",
            "建筑业": "construction",
            "批发和零售业": "wholesale_retail",
            "金融业": "finance",
            "房地产业": "real_estate",
            "信息传输、软件和信息技术服务业": "it_services",
            "住宿和餐饮业": "hotel_restaurant",
            "交通运输、仓储和邮政业": "transport",
            "租赁和商务服务业": "leasing_business",
        }
        for cn_name, en_key in sector_map.items():
            m = re.search(rf"{cn_name}\s+([\d,.]+)\s+([\d.-]+)", text)
            if m:
                result["sectors"][en_key] = {
                    "amount": float(m.group(1).replace(",", "")),
                    "growth": float(m.group(2)),
                }

        logger.info("季度GDP: 总量=%s, 增长=%s", result.get("gdp_amount"), result.get("gdp_growth"))
        return result

    # ── 房地产市场综述 ──────────────────────────

    def fetch_real_estate_review_list(self) -> list[dict[str, str]]:
        """获取 tjfx 栏目的房地产市场年度综述链接"""
        url = f"{BASE_URL}/tjfx/"
        logger.info("获取房地产市场综述列表: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        items = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if "房地产市场综述" in title:
                full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                year_match = re.search(r"(\d{4})年", title)
                year = year_match.group(1) if year_match else "unknown"
                items.append({"title": title, "url": full_url, "year": year, "source": "tjj_tjfx"})

        logger.info("找到 %d 篇房地产市场综述", len(items))
        return items

    def fetch_real_estate_review(self, url: str) -> dict[str, Any]:
        """解析房地产市场综述页面，提取关键供需指标"""
        logger.info("抓取房地产市场综述: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        for s in soup.select("script, style"):
            s.decompose()
        text = soup.get_text(separator="", strip=True)
        text = re.sub(r"\s+", "", text)

        indicators: dict[str, Optional[float]] = {}

        patterns = {
            "real_estate_investment": r"房地产开发投资\s*([\d,.]+)\s*亿元",
            "housing_investment": r"住宅投资\s*([\d,.]+)\s*亿元",
            "construction_area": r"施工面积\s*([\d,.]+)\s*万平方米",
            "new_start_area": r"新开工面积\s*([\d,.]+)\s*万平方米",
            "completed_area": r"竣工面积\s*([\d,.]+)\s*万平方米",
            "new_home_sales_area": r"新建商品房销售面积\s*([\d,.]+)\s*万平方米",
            "housing_sales_area": r"住宅销售面积\s*([\d,.]+)\s*万平方米",
            "new_home_avg_price": r"新建住宅销售均价\s*(\d+)\s*元/平方米",
            "market_home_avg_price": r"市场化新建住宅均价为\s*(\d+)\s*元/平方米",
        }

        growth_patterns = {
            "real_estate_investment_growth": r"房地产开发投资.*?比上年(?:增长|下降)\s*([\d.]+)%",
            "housing_investment_growth": r"住宅投资.*?(?:增长|下降)\s*([\d.]+)%",
            "construction_area_growth": r"施工面积.*?比上年(?:增长|下降)\s*([\d.]+)%",
            "new_start_area_growth": r"新开工面积.*?(?:增长|下降)\s*([\d.]+)%",
            "completed_area_growth": r"竣工面积.*?(?:增长|下降)\s*([\d.]+)%",
            "new_home_sales_area_growth": r"新建商品房销售面积.*?比上年(?:增长|下降)\s*([\d.]+)%",
            "housing_sales_area_growth": r"住宅销售面积.*?(?:增长|下降)\s*([\d.]+)%",
        }

        for key, pat in patterns.items():
            m = re.search(pat, text)
            if m:
                try:
                    indicators[key] = float(m.group(1).replace(",", ""))
                except ValueError:
                    indicators[key] = None
            else:
                indicators[key] = None

        for key, pat in growth_patterns.items():
            m = re.search(pat, text)
            if m:
                try:
                    val = float(m.group(1))
                    # 判断是下降还是增长
                    ctx_start = max(0, m.start() - 15)
                    ctx = text[ctx_start:m.start()]
                    if "下降" in ctx:
                        val = -val
                    indicators[key] = val
                except ValueError:
                    indicators[key] = None
            else:
                indicators[key] = None

        logger.info("房地产市场综述指标: %s", {k: v for k, v in indicators.items() if v is not None})
        return {"url": url, "text": text[:800], "indicators": indicators}

    # ── 月度数据 ────────────────────────────────

    def fetch_monthly_list(self, keyword: str = "房地产开发") -> list[dict[str, str]]:
        """获取 sjxx 月度数据列表，可按关键字筛选"""
        url = f"{BASE_URL}/sjxx/"
        logger.info("获取月度数据列表: %s (keyword=%s)", url, keyword)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        items = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if keyword not in title or len(title) < 10:
                continue
            full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
            # 提取月份
            month_match = re.search(r"(\d{4}年\d+月|\d{4}年\d+季度|\d{4}年1?\d月)", title)
            period = month_match.group(1) if month_match else title[:20]
            items.append({"title": title, "url": full_url, "period": period, "source": "tjj_sjxx"})

        logger.info("找到 %d 条月度数据 (keyword=%s)", len(items), keyword)
        return items

    def fetch_monthly_real_estate(self, url: str) -> dict[str, Any]:
        """解析月度房地产开发经营数据"""
        logger.info("抓取月度房地产数据: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        for s in soup.select("script, style"):
            s.decompose()
        text = soup.get_text(separator="", strip=True)
        text = re.sub(r"\s+", "", text)

        indicators: dict[str, Optional[float]] = {}

        patterns = {
            "monthly_construction_area": r"商品房施工面积\s*([\d,.]+)\s*万平方米",
            "monthly_housing_construction": r"住宅施工面积\s*([\d,.]+)\s*万平方米",
            "monthly_new_start_area": r"商品房新开工面积\s*([\d,.]+)\s*万平方米",
            "monthly_housing_new_start": r"住宅新开工面积\s*([\d,.]+)\s*万平方米",
            "monthly_completed_area": r"商品房竣工面积\s*([\d,.]+)\s*万平方米",
            "monthly_housing_completed": r"住宅竣工面积\s*([\d,.]+)\s*万平方米",
            "monthly_sales_area": r"商品房销售面积\s*([\d,.]+)\s*万平方米",
            "monthly_housing_sales": r"住宅销售面积\s*([\d,.]+)\s*万平方米",
        }

        growth_patterns = {
            "monthly_construction_growth": r"商品房施工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_housing_construction_growth": r"住宅施工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_new_start_growth": r"商品房新开工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_housing_new_start_growth": r"住宅新开工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_completed_growth": r"商品房竣工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_housing_completed_growth": r"住宅竣工面积.*?(?:下降|增长)\s*([\d.]+)%",
            "monthly_sales_growth": r"商品房销售面积.*?(?:与去年同期持平|下降|增长)\s*([\d.]+)?%?",
            "monthly_housing_sales_growth": r"住宅销售面积.*?(?:与去年同期持平|下降|增长)\s*([\d.]+)?%?",
        }

        for key, pat in patterns.items():
            m = re.search(pat, text)
            if m:
                try:
                    indicators[key] = float(m.group(1).replace(",", ""))
                except ValueError:
                    indicators[key] = None
            else:
                indicators[key] = None

        for key, pat in growth_patterns.items():
            m = re.search(pat, text)
            if m:
                ctx_start = max(0, m.start() - 20)
                ctx = text[ctx_start:m.start()]
                if "持平" in ctx:
                    indicators[key] = 0.0
                elif m.group(1):
                    try:
                        val = float(m.group(1))
                        if "下降" in ctx:
                            val = -val
                        indicators[key] = val
                    except ValueError:
                        indicators[key] = None
            else:
                indicators[key] = None

        logger.info("月度房地产指标: %s", {k: v for k, v in indicators.items() if v is not None})
        return {"url": url, "text": text[:800], "indicators": indicators}

    def fetch_monthly_cpi(self, url: str) -> dict[str, Any]:
        """解析月度 CPI 页面"""
        logger.info("抓取月度CPI: %s", url)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        for s in soup.select("script, style"):
            s.decompose()
        text = soup.get_text(separator="", strip=True)
        text = re.sub(r"\s+", "", text)

        indicators: dict[str, Optional[float]] = {}

        # 同比
        yoy_m = re.search(r"同比(?:上涨|下降)\s*([\d.]+)%", text)
        if yoy_m:
            val = float(yoy_m.group(1))
            ctx_start = max(0, yoy_m.start() - 5)
            if "下降" in text[ctx_start:yoy_m.start()]:
                val = -val
            indicators["cpi_yoy"] = val

        # 环比
        mom_m = re.search(r"环比(?:上涨|下降)\s*([\d.]+)%", text)
        if mom_m:
            val = float(mom_m.group(1))
            ctx_start = max(0, mom_m.start() - 5)
            if "下降" in text[ctx_start:mom_m.start()]:
                val = -val
            indicators["cpi_mom"] = val

        # 居住价格
        housing_m = re.search(r"居住价格.*?(?:上涨|下降)\s*([\d.]+)%", text)
        if housing_m:
            val = float(housing_m.group(1))
            ctx_start = max(0, housing_m.start() - 5)
            if "下降" in text[ctx_start:housing_m.start()]:
                val = -val
            indicators["cpi_housing_yoy"] = val

        logger.info("月度CPI: %s", {k: v for k, v in indicators.items() if v is not None})
        return {"url": url, "text": text[:800], "indicators": indicators}

    # ── 主流程 ───────────────────────────────────

    def run(self) -> dict[str, Any]:
        """完整采集流程"""
        logger.info("=== TJJ Collector 开始 (dry_run=%s) ===", self.dry_run)

        result: dict[str, Any] = {
            "bulletins": [],
            "quarterly_gdp": [],
            "real_estate_review": {},
            "monthly_real_estate": [],
            "monthly_cpi": [],
        }

        if self.dry_run:
            # 仅探测可获取性
            reviews = self.fetch_real_estate_review_list()
            logger.info("DRY-RUN: %d 篇房地产市场综述可获取", len(reviews))
            monthly_re = self.fetch_monthly_list("房地产开发")
            logger.info("DRY-RUN: %d 条月度房地产数据可获取", len(monthly_re))
            monthly_cpi = self.fetch_monthly_list("居民消费价格")
            logger.info("DRY-RUN: %d 条月度CPI可获取", len(monthly_cpi))
            return result

        # 1. 统计公报
        bulletins = self.fetch_bulletin_list()
        if bulletins:
            latest = bulletins[0]
            data = self.fetch_bulletin(latest["url"])
            data["title"] = latest["title"]
            result["bulletins"].append(data)

        # 2. 季度 GDP
        gdp_list = self.fetch_quarterly_gdp()
        if gdp_list:
            for item in gdp_list[:4]:
                data = self.fetch_quarterly_gdp_detail(item["url"])
                data["title"] = item["title"]
                result["quarterly_gdp"].append(data)

        # 3. 房地产市场年度综述
        reviews = self.fetch_real_estate_review_list()
        if reviews:
            try:
                result["real_estate_review"] = self.fetch_real_estate_review(reviews[0]["url"])
                result["real_estate_review"]["title"] = reviews[0]["title"]
                result["real_estate_review"]["year"] = reviews[0]["year"]
            except Exception as e:
                logger.error("房地产市场综述抓取失败: %s", e)

        # 4. 月度房地产开发经营数据
        monthly_re = self.fetch_monthly_list("房地产开发")
        if monthly_re:
            try:
                data = self.fetch_monthly_real_estate(monthly_re[0]["url"])
                data["title"] = monthly_re[0]["title"]
                data["period"] = monthly_re[0]["period"]
                result["monthly_real_estate"].append(data)
            except Exception as e:
                logger.error("月度房地产数据抓取失败: %s", e)

        # 5. 月度 CPI
        monthly_cpi = self.fetch_monthly_list("居民消费价格")
        if monthly_cpi:
            try:
                data = self.fetch_monthly_cpi(monthly_cpi[0]["url"])
                data["title"] = monthly_cpi[0]["title"]
                data["period"] = monthly_cpi[0]["period"]
                result["monthly_cpi"].append(data)
            except Exception as e:
                logger.error("月度CPI抓取失败: %s", e)

        logger.info("=== TJJ Collector 完成 ===")
        return result
