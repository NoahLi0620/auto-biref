"""上海土地市场采集器 (landchina.com)

通过 Playwright 采集上海土地出让数据：
- 土地出让公告列表
- 地块成交结果（楼面价、溢价率、竞得人）
- 供应/成交面积月度统计

土地市场数据是房价的先行指标——楼面价涨则未来房价涨。
"""

import logging
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright, Browser, Page

logger = logging.getLogger("collector.landchina")

BASE_URL = "https://www.landchina.com"
SHANGHAI_LAND = f"{BASE_URL}/?tab=土地市场&city=上海"


class LandchinaCollector:
    def __init__(self, dry_run: bool = False, headless: bool = True):
        self.dry_run = dry_run
        self.headless = headless
        self.browser: Browser | None = None
        self.page: Page | None = None
        self._pw = None
        self._ctx = None

    def _launch(self) -> None:
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled"] if self.headless else [],
        )
        self._ctx = self.browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )
        self.page = self._ctx.new_page()

    def _close(self) -> None:
        if self.browser:
            self.browser.close()
        if self._pw:
            self._pw.stop()

    def fetch_land_list(self, max_pages: int = 2) -> list[dict[str, Any]]:
        """获取上海土地出让/成交列表"""
        logger.info("获取上海土地出让列表")
        if self.dry_run:
            return []

        results = []
        try:
            self.page.goto(BASE_URL, timeout=30000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(3000)

            # 搜索上海土地数据
            search_input = self.page.query_selector("input[placeholder*='搜索'], input[name='keyword'], #searchInput")
            if search_input:
                search_input.fill("上海")
                search_btn = self.page.query_selector("button[type='submit'], input[type='submit'], .search-btn")
                if search_btn:
                    search_btn.click()
                    self.page.wait_for_timeout(3000)

            # 提取结果列表
            items = self.page.query_selector_all(".land-item, .result-item, tr, .list-item")
            for item in items[:30]:
                try:
                    text = item.inner_text().strip()
                    if not text or len(text) < 10:
                        continue

                    # 提取关键字段
                    result: dict[str, Any] = {"text": text[:300], "source": "landchina"}

                    # 地块编号
                    code_m = re.search(r"[沪\d\-]+|(\d{4})\d+号", text)
                    if code_m:
                        result["land_code"] = code_m.group(0)

                    # 面积
                    area_m = re.search(r"(\d+\.?\d*)\s*(平方米|万平方|㎡|公顷|亩)", text)
                    if area_m:
                        result["area"] = area_m.group(1) + area_m.group(2)

                    # 价格
                    price_m = re.search(r"(\d+\.?\d*)\s*(万|亿)元", text)
                    if price_m:
                        result["price"] = price_m.group(0)

                    if result.get("land_code") or result.get("price"):
                        results.append(result)
                except Exception as e:
                    logger.debug("解析土地条目失败: %s", e)

        except Exception as e:
            logger.error("土地列表获取失败: %s", e)

        logger.info("获取 %d 条土地数据", len(results))
        return results

    def run(self) -> dict[str, Any]:
        logger.info("=== Landchina Collector 开始 (dry_run=%s) ===", self.dry_run)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过 Playwright 启动")
            return {"lands": []}

        result: dict[str, Any] = {"lands": []}

        try:
            self._launch()
            result["lands"] = self.fetch_land_list()
        except Exception as e:
            logger.error("土地采集异常: %s", e)
        finally:
            self._close()

        logger.info("=== Landchina Collector 完成: %d 条 ===", len(result["lands"]))
        return result


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    c = LandchinaCollector(dry_run=args.dry_run, headless=not args.dry_run)
    r = c.run()
    print(f"结果: {len(r['lands'])} 条")
