"""链家 Playwright 采集器

⚠️ 链家反爬强度高，headless 模式必然触发 CAPTCHA。

使用方式：
1. python -m src.collectors.lianjia_pw --login   # 打开浏览器手动过验证，保存 cookie
2. python -m src.collectors.lianjia_pw            # 用已保存的 cookie 自动采集

cookie 过期后需重新 --login。

数据内容：
- 二手房成交记录（chengjiao）— 逐套价格、面积、户型、楼层
- 在售房源（ershoufang）— 挂牌量
- 租金数据（zufang）— 社区级别租金

替代方案：贝壳找房 API（beike.py）提供同源数据（同一集团），无需 CAPTCHA，已接入主 pipeline。
"""

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright, Page, Browser

logger = logging.getLogger("collector.lianjia_pw")

BASE_URL = "https://sh.lianjia.com"
COOKIE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "lianjia_cookies.json"


class LianjiaPWCollector:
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
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        self.page = self._ctx.new_page()

        if not self.headless:
            return

        self.page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            window.chrome = {runtime: {}};
        """)

        if COOKIE_PATH.exists():
            try:
                cookies = json.loads(COOKIE_PATH.read_text(encoding="utf-8"))
                self._ctx.add_cookies(cookies)
                logger.info("已加载 %d 个 cookie", len(cookies))
            except Exception as e:
                logger.warning("Cookie 加载失败: %s", e)

    def _save_cookies(self) -> None:
        if self._ctx:
            cookies = self._ctx.cookies()
            COOKIE_PATH.parent.mkdir(parents=True, exist_ok=True)
            COOKIE_PATH.write_text(json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
            logger.info("已保存 %d 个 cookie 到 %s", len(cookies), COOKIE_PATH)

    def _close(self) -> None:
        if self.browser:
            self.browser.close()
        if self._pw:
            self._pw.stop()

    def _safe_goto(self, url: str, wait_selector: str = "body", timeout: int = 30000) -> bool:
        """安全导航，检测 CAPTCHA"""
        try:
            self.page.goto(url, timeout=timeout, wait_until="domcontentloaded")
            self.page.wait_for_selector(wait_selector, timeout=10000)
            # 检查是否被 CAPTCHA 拦截
            title = self.page.title()
            if "CAPTCHA" in title.upper() or "验证" in title:
                logger.warning("CAPTCHA 拦截: %s", url)
                return False
            return True
        except Exception as e:
            logger.warning("页面加载失败: %s — %s", url[:80], e)
            return False

    # ── 成交记录 ─────────────────────────────────

    def fetch_deal_records(self, district: str = "", max_pages: int = 3) -> list[dict]:
        """抓取二手房成交记录列表"""
        url = f"{BASE_URL}/chengjiao/"
        if district:
            url += f"{district}/"

        deals = []
        for pg in range(1, max_pages + 1):
            page_url = f"{url}pg{pg}/" if pg > 1 else url
            logger.info("抓取成交: %s", page_url)
            if not self._safe_goto(page_url):
                break

            time.sleep(2)  # 等待 JS 渲染

            # 提取成交列表
            items = self.page.query_selector_all(".listContent li, .info")
            for item in items:
                try:
                    title_el = item.query_selector(".title a, a.VIEWDATA")
                    title = title_el.inner_text() if title_el else ""
                    href = title_el.get_attribute("href") if title_el else ""

                    deal_date_el = item.query_selector(".dealDate")
                    deal_date = deal_date_el.inner_text() if deal_date_el else ""

                    price_el = item.query_selector(".totalPrice span, .totalPrice")
                    total_price = price_el.inner_text() if price_el else ""

                    unit_price_el = item.query_selector(".unitPrice span, .unitPrice")
                    unit_price = unit_price_el.inner_text() if unit_price_el else ""

                    if title:
                        deals.append({
                            "title": title.strip(),
                            "url": f"{BASE_URL}{href}" if href.startswith("/") else href,
                            "deal_date": deal_date.strip(),
                            "total_price": total_price.strip(),
                            "unit_price": unit_price.strip(),
                            "source": "lianjia_deal",
                        })
                except Exception as e:
                    logger.debug("解析成交条目失败: %s", e)

            logger.info("第%d页: %d 条成交", pg, len(deals))
            if len(items) < 10:
                break
            time.sleep(1)

        logger.info("成交记录共 %d 条", len(deals))
        return deals

    def fetch_deal_detail(self, url: str) -> dict[str, Any]:
        """抓取单条成交详情"""
        if not self._safe_goto(url):
            return {}

        detail: dict[str, Any] = {"url": url}

        try:
            # 基本属性
            for label_el in self.page.query_selector_all(".content .label"):
                label = label_el.inner_text().strip()
                value_el = label_el.query_selector("+ *")
                if value_el:
                    detail[label] = value_el.inner_text().strip()

            # 小区名
            community_el = self.page.query_selector(".communityName a, .resblockName")
            if community_el:
                detail["community"] = community_el.inner_text().strip()

            # 区域
            area_el = self.page.query_selector(".areaName .info a:last-child")
            if area_el:
                detail["district"] = area_el.inner_text().strip()
        except Exception as e:
            logger.debug("解析详情失败: %s", e)

        return detail

    # ── 在售房源 ─────────────────────────────────

    def fetch_listings_summary(self) -> dict[str, int]:
        """获取各区域在售房源数"""
        url = f"{BASE_URL}/ershoufang/"
        if not self._safe_goto(url):
            return {}

        result: dict[str, int] = {}

        # 页面顶部总套数
        total_el = self.page.query_selector(".resultDes .total span, .count")
        if total_el:
            try:
                result["total"] = int(total_el.inner_text().strip())
            except ValueError:
                pass

        # 区域筛选列表
        for link in self.page.query_selector_all("div[data-role='ershoufang'] a, .district a"):
            text = link.inner_text().strip()
            href = link.get_attribute("href") or ""
            if not text:
                continue
            # 提取套数（如 "浦东(12345)"）
            count_m = re.search(r"(\d+)", text)
            name = re.sub(r"\(\d+\)", "", text).strip()
            if count_m and len(name) > 1:
                result[name] = int(count_m.group(1))

        logger.info("在售房源: %s", {k: v for k, v in list(result.items())[:5]})
        return result

    # ── 租金 ─────────────────────────────────────

    def fetch_rental_prices(self, max_pages: int = 2) -> list[dict]:
        """抓取租房列表，提取租金"""
        url = f"{BASE_URL}/zufang/"
        if not self._safe_goto(url):
            return []

        rentals = []
        for pg in range(1, max_pages + 1):
            page_url = f"{url}pg{pg}/" if pg > 1 else url
            if not self._safe_goto(page_url):
                break

            time.sleep(2)

            items = self.page.query_selector_all(".content__list--item, .info")
            for item in items:
                try:
                    price_el = item.query_selector(".content__list--item-price em, .price")
                    price = price_el.inner_text() if price_el else ""

                    title_el = item.query_selector(".content__list--item--title a, .title a")
                    title = title_el.inner_text() if title_el else ""

                    area_el = item.query_selector(".content__list--item--des, .area")
                    area_text = area_el.inner_text() if area_el else ""

                    if price:
                        rentals.append({
                            "title": title.strip(),
                            "price": price.strip(),
                            "info": area_text.strip(),
                            "source": "lianjia_rent",
                        })
                except Exception:
                    pass

            time.sleep(1)
            if len(items) < 10:
                break

        logger.info("租金数据共 %d 条", len(rentals))
        return rentals

    # ── Cookie 管理 ──────────────────────────────

    def login(self) -> bool:
        """打开可见浏览器，让用户手动过 CAPTCHA，保存 cookie"""
        logger.info("=== 链家手动登录模式 ===")
        logger.info("浏览器窗口即将打开，请在浏览器中手动完成验证。")
        logger.info("验证通过后按 Enter 保存 cookie...")

        self.headless = False
        try:
            self._launch()
            self.page.goto(f"{BASE_URL}/chengjiao/", timeout=60000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(3000)

            title = self.page.title()
            if "CAPTCHA" not in title.upper():
                logger.info("无需验证或已通过，直接保存 cookie")
            else:
                logger.info("检测到 CAPTCHA，请在浏览器窗口中手动完成验证。")
                logger.info("完成后在此终端按 Enter 继续...")
                input()

            self._save_cookies()
            logger.info("Cookie 已保存，后续可自动采集。")
            return True
        except Exception as e:
            logger.error("登录失败: %s", e)
            return False
        finally:
            self._close()

    # ── 主流程 ───────────────────────────────────

    def run(self) -> dict[str, Any]:
        logger.info("=== Lianjia PW Collector 开始 (dry_run=%s, headless=%s) ===",
                     self.dry_run, self.headless)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过 Playwright 启动")
            if not COOKIE_PATH.exists():
                logger.info("DRY-RUN: 无 cookie 文件，提示先执行 --login")
            return {"deals": [], "listings": {}, "rentals": [], "deal_details": []}

        if self.headless and not COOKIE_PATH.exists():
            logger.warning("无 cookie 文件，无法在 headless 模式下运行。")
            logger.warning("请先执行: python -m src.collectors.lianjia_pw --login")
            return {"deals": [], "listings": {}, "rentals": [], "deal_details": []}

        result: dict[str, Any] = {
            "deals": [],
            "listings": {},
            "rentals": [],
            "deal_details": [],
        }

        try:
            self._launch()

            # 1. 在售房源概览
            try:
                result["listings"] = self.fetch_listings_summary()
            except Exception as e:
                logger.error("在售房源采集失败: %s", e)

            # 2. 成交记录
            try:
                result["deals"] = self.fetch_deal_records(max_pages=3)
                for deal in result["deals"][:5]:
                    detail = self.fetch_deal_detail(deal["url"])
                    if detail:
                        detail["title"] = deal.get("title", "")
                        result["deal_details"].append(detail)
            except Exception as e:
                logger.error("成交记录采集失败: %s", e)

            # 3. 租金
            try:
                result["rentals"] = self.fetch_rental_prices(max_pages=2)
            except Exception as e:
                logger.error("租金采集失败: %s", e)

            # 保存更新后的 cookie
            self._save_cookies()

        finally:
            self._close()

        logger.info("=== Lianjia PW Collector 完成: deals=%d, rentals=%d ===",
                     len(result["deals"]), len(result["rentals"]))
        return result


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="链家 Playwright 采集器")
    parser.add_argument("--login", action="store_true", help="打开浏览器手动过验证，保存 cookie")
    parser.add_argument("--dry-run", action="store_true", help="模拟运行")
    args = parser.parse_args()

    c = LianjiaPWCollector(dry_run=args.dry_run, headless=not args.login)

    if args.login:
        c.login()
    else:
        result = c.run()
        print(f"\n采集结果: deals={len(result['deals'])}, listings={len(result['listings'])}, rentals={len(result['rentals'])}")
