"""国家统计局 70城房价采集器

采集每月发布的"70个大中城市商品住宅销售价格变动情况"。
上海数据包含：新建商品住宅环比/同比/定基指数，二手住宅环比/同比/定基指数。

尝试多种路径：API 优先 → 页面解析 → Playwright 兜底
"""

import logging
import re
from typing import Any, Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("collector.nbs")

BASE_URL = "https://www.stats.gov.cn"


class NBSCollector:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        )

    def _get_html(self, url: str) -> BeautifulSoup:
        resp = self.session.get(url, timeout=30, verify=False)
        resp.encoding = resp.apparent_encoding
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")

    def find_latest_70city_page(self) -> Optional[str]:
        """从 zxfb 列表页找到最新的70城房价发布页"""
        logger.info("搜索最新70城房价发布页")
        soup = self._get_html(f"{BASE_URL}/sj/zxfb/")

        for a in soup.find_all("a"):
            text = a.get_text(strip=True)
            href = a.get("href", "")
            if "70" in text and "商品住宅" in text and "销售价格" in text:
                # 构建完整URL
                if href.startswith("http"):
                    url = href
                elif href.startswith("/"):
                    url = f"{BASE_URL}{href}"
                else:
                    url = f"{BASE_URL}/{href}"
                logger.info("找到70城页面: %s", text[:50])
                # 修正 URL 中的 ../
                url = url.replace("/./", "/")
                return url

        logger.warning("未在列表页找到70城数据链接")
        return None

    def parse_70city_page(self, url: str) -> dict[str, Any]:
        """解析70城房价页面，提取上海数据"""
        logger.info("解析70城页面: %s", url[-50:])
        soup = self._get_html(url)
        text = soup.get_text(separator=" ", strip=True)

        result: dict[str, Any] = {"url": url, "raw_length": len(text)}

        # 提取月份
        month_m = re.search(r"(\d{4})年(\d{1,2})月份", text)
        if month_m:
            result["period"] = f"{month_m.group(1)}-{month_m.group(2).zfill(2)}"

        # 上海新建商品住宅
        sh_new = {}
        # 环比
        m = re.search(r"上海.*?新建.*?环比[^\d]*([\d.-]+)%", text, re.DOTALL)
        if m:
            sh_new["mom"] = float(m.group(1))
        # 同比
        m = re.search(r"上海.*?新建.*?同比[^\d]*([\d.-]+)%", text, re.DOTALL)
        if m:
            sh_new["yoy"] = float(m.group(1))
        if sh_new:
            result["sh_new_house"] = sh_new

        # 上海二手住宅
        sh_used = {}
        m = re.search(r"上海.*?二手.*?环比[^\d]*([\d.-]+)%", text, re.DOTALL)
        if m:
            sh_used["mom"] = float(m.group(1))
        m = re.search(r"上海.*?二手.*?同比[^\d]*([\d.-]+)%", text, re.DOTALL)
        if m:
            sh_used["yoy"] = float(m.group(1))
        if sh_used:
            result["sh_used_house"] = sh_used

        logger.info("上海新建: %s, 二手: %s", sh_new, sh_used)
        return result

    def run(self) -> dict[str, Any]:
        logger.info("=== NBS Collector 开始 (dry_run=%s) ===", self.dry_run)

        result: dict[str, Any] = {"reports": []}

        if self.dry_run:
            url = self.find_latest_70city_page()
            if url:
                logger.info("DRY-RUN: 找到70城页面 %s", url[-40:])
            else:
                logger.info("DRY-RUN: 未找到70城页面")
            return result

        url = self.find_latest_70city_page()
        if url:
            data = self.parse_70city_page(url)
            result["reports"].append(data)

        logger.info("=== NBS Collector 完成 ===")
        return result
