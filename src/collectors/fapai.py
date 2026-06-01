"""阿里法拍房采集器 (sf.taobao.com)

通过 Playwright 采集上海住宅法拍房数据：
- 法拍房源列表（起拍价、评估价、成交价）
- 折价率 = 成交价 / 评估价（反映市场情绪）
- 流拍率（无人报名/无人出价比例）

法拍数据是房价情绪的极端指标——折价率扩大 = 市场悲观。
"""

import logging
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright, Browser, Page

logger = logging.getLogger("collector.fapai")

BASE_URL = "https://sf.taobao.com"
SHANGHAI_URL = f"{BASE_URL}/item_list.htm?city=上海&category=住宅"


class FapaiCollector:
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

    def fetch_listings(self, max_items: int = 50) -> list[dict[str, Any]]:
        """抓取上海住宅法拍房源列表"""
        logger.info("获取上海法拍房源")
        if self.dry_run:
            return []

        results = []
        try:
            self.page.goto(SHANGHAI_URL, timeout=30000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(5000)

            # 尝试关闭弹窗
            try:
                close_btn = self.page.query_selector(".dialog-close, .close, [class*=close]")
                if close_btn:
                    close_btn.click()
                    self.page.wait_for_timeout(1000)
            except Exception:
                pass

            # 提取房源列表
            items = self.page.query_selector_all(".item, .J_Item, .product, .listing-item, .sf-item")
            for item in items[:max_items]:
                try:
                    text = item.inner_text().strip()
                    if not text:
                        continue

                    listing: dict[str, Any] = {"text": text[:400], "source": "fapai"}

                    # 起拍价
                    start_price_m = re.search(r"起拍价[：:\s]*([\d,.]+)\s*万", text)
                    if start_price_m:
                        listing["start_price_wan"] = float(start_price_m.group(1).replace(",", ""))

                    # 评估价
                    eval_price_m = re.search(r"评估价[：:\s]*([\d,.]+)\s*万", text)
                    if eval_price_m:
                        listing["eval_price_wan"] = float(eval_price_m.group(1).replace(",", ""))

                    # 成交价
                    deal_price_m = re.search(r"成交价[：:\s]*([\d,.]+)\s*万", text)
                    if deal_price_m:
                        listing["deal_price_wan"] = float(deal_price_m.group(1).replace(",", ""))

                    # 面积
                    area_m = re.search(r"(\d+\.?\d*)\s*㎡", text)
                    if area_m:
                        listing["area_sqm"] = float(area_m.group(1))

                    # 折价率
                    if listing.get("deal_price_wan") and listing.get("eval_price_wan") and listing["eval_price_wan"] > 0:
                        listing["discount_rate"] = round(listing["deal_price_wan"] / listing["eval_price_wan"] * 100, 1)

                    # 报名人数
                    bidders_m = re.search(r"(\d+)人报名", text)
                    if bidders_m:
                        listing["bidders"] = int(bidders_m.group(1))

                    # 出价次数
                    bids_m = re.search(r"(\d+)次出价", text)
                    if bids_m:
                        listing["bids"] = int(bids_m.group(1))

                    results.append(listing)
                except Exception as e:
                    logger.debug("解析法拍条目失败: %s", e)

        except Exception as e:
            logger.error("法拍列表获取失败: %s", e)

        # 汇总统计
        if results:
            discount_rates = [r["discount_rate"] for r in results if "discount_rate" in r]
            bidders_list = [r["bidders"] for r in results if "bidders" in r]
            logger.info("法拍: %d 条房源, 平均折价率=%.1f%%, 平均报名=%.1f人",
                         len(results),
                         sum(discount_rates) / len(discount_rates) if discount_rates else 0,
                         sum(bidders_list) / len(bidders_list) if bidders_list else 0)

        return results

    def run(self) -> dict[str, Any]:
        logger.info("=== Fapai Collector 开始 (dry_run=%s) ===", self.dry_run)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过 Playwright 启动")
            return {"listings": [], "summary": {}}

        result: dict[str, Any] = {"listings": [], "summary": {}}

        try:
            self._launch()
            listings = self.fetch_listings()
            result["listings"] = listings

            if listings:
                discount_rates = [r["discount_rate"] for r in listings if "discount_rate" in r]
                result["summary"] = {
                    "count": len(listings),
                    "avg_discount_rate": round(sum(discount_rates) / len(discount_rates), 1) if discount_rates else None,
                    "min_discount_rate": round(min(discount_rates), 1) if discount_rates else None,
                    "max_discount_rate": round(max(discount_rates), 1) if discount_rates else None,
                }
        except Exception as e:
            logger.error("法拍采集异常: %s", e)
        finally:
            self._close()

        logger.info("=== Fapai Collector 完成: %d 条, 汇总=%s ===",
                     len(result["listings"]), result["summary"])
        return result


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    c = FapaiCollector(dry_run=args.dry_run, headless=not args.dry_run)
    r = c.run()
    print(f"结果: {len(r['listings'])} 条, 汇总: {r['summary']}")
