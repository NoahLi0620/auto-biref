"""中国房价行情网租金采集器 (creprice.cn)

⚠️ creprice 有图片验证码，headless 频繁请求会触发。

使用方式：
1. python -m src.collectors.creprice --login   # 打开浏览器手动过验证，保存 cookie
2. python -m src.collectors.creprice           # 用已保存的 cookie 自动采集 16 区

数据内容（每区）：
- 整租单价（元/月/㎡）+ 环比
- 平均总价（元/月）
- 房价（万元/㎡）→ 计算租金回报率
- 单价区间

数据来源：禧泰数据，基于真实成交/挂牌样本。
"""

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright, Browser, Page

logger = logging.getLogger("collector.creprice")

BASE_URL = "https://www.creprice.cn"
COOKIE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "creprice_cookies.json"

SHANGHAI_DISTRICTS = {
    "PD": "浦东新区", "HP": "黄浦区", "XH": "徐汇区", "CN": "长宁区",
    "JA": "静安区", "PT": "普陀区", "HK": "虹口区", "YP": "杨浦区",
    "MH": "闵行区", "BS": "宝山区", "JD": "嘉定区", "SJ": "松江区",
    "QP": "青浦区", "FX": "奉贤区", "JS": "金山区", "CM": "崇明区",
}


class CrepriceCollector:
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

        if self.headless:
            self.page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )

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
            logger.info("已保存 %d 个 cookie", len(cookies))

    def _close(self) -> None:
        if self.browser:
            self.browser.close()
        if self._pw:
            self._pw.stop()

    def login(self) -> bool:
        """打开可见浏览器，手动过验证码"""
        logger.info("=== creprice 手动登录 ===")
        logger.info("浏览器即将打开，请在浏览器中手动完成验证码。")
        self.headless = False
        try:
            self._launch()
            self.page.goto(f"{BASE_URL}/district/PD.html?city=sh", timeout=60000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(3000)
            logger.info("如有验证码请在浏览器中完成，完成后按 Enter...")
            input()
            self._save_cookies()
            return True
        except Exception as e:
            logger.error("登录失败: %s", e)
            return False
        finally:
            self._close()

    def fetch_district(self, code: str, name: str) -> dict[str, Any]:
        """采集单个区的房价 + 租金数据"""
        result: dict[str, Any] = {"code": code, "name": name}

        url = f"{BASE_URL}/district/{code}.html?city=sh"
        logger.info("抓取 %s (%s)", name, url)

        try:
            self.page.goto(url, timeout=30000, wait_until="domcontentloaded")
            self.page.wait_for_timeout(4000)

            # ── 房价数据 ──
            text = self.page.inner_text("body")

            # 均价
            price_m = re.search(r"([\d,.]+)\s*万元/㎡", text)
            if price_m:
                result["sale_price_wan"] = float(price_m.group(1).replace(",", ""))

            # 环比
            price_mom_m = re.search(r"环比[：:]\s*\+?([\-\d.]+)%", text)
            if price_mom_m:
                result["sale_price_mom"] = float(price_mom_m.group(1))

            # ── 切换到整租 ──
            rent_tab = self.page.query_selector("text=整租")
            if rent_tab:
                rent_tab.click()
                self.page.wait_for_timeout(3000)

            rent_text = self.page.inner_text("body")

            # 租金单价
            rent_unit_m = re.search(r"([\d,.]+)\s*元/月/㎡", rent_text)
            if rent_unit_m:
                result["rent_per_sqm"] = float(rent_unit_m.group(1).replace(",", ""))

            # 租金环比
            rent_mom_m = re.search(r"环比[：:]\s*\+?([\-\d.]+)%", rent_text)
            if rent_mom_m:
                result["rent_mom"] = float(rent_mom_m.group(1))

            # 平均总价
            rent_total_m = re.search(r"平均总价[：:]\s*([\d,.]+)\s*元/月", rent_text)
            if rent_total_m:
                result["avg_total_rent"] = float(rent_total_m.group(1).replace(",", ""))

            # 单价区间
            range_m = re.search(r"单价区间[：:]\s*([\d,.]+)\s*[-–]\s*([\d,.]+)\s*元/月/㎡", rent_text)
            if range_m:
                result["rent_min"] = float(range_m.group(1).replace(",", ""))
                result["rent_max"] = float(range_m.group(2).replace(",", ""))

            # 计算租金回报率
            if result.get("rent_per_sqm") and result.get("sale_price_wan"):
                annual_rent = result["rent_per_sqm"] * 12
                sale_price = result["sale_price_wan"] * 10000
                result["rental_yield"] = round(annual_rent / sale_price * 100, 2)

            logger.info("%s: 房价=%.2f万/㎡, 租金=%.2f元/月/㎡, 总价=%.0f元/月, 回报率=%.2f%%",
                         name,
                         result.get("sale_price_wan", 0),
                         result.get("rent_per_sqm", 0),
                         result.get("avg_total_rent", 0),
                         result.get("rental_yield", 0))

        except Exception as e:
            logger.error("%s 采集失败: %s", name, e)

        return result

    def run(self) -> dict[str, Any]:
        logger.info("=== Creprice Collector 开始 (dry_run=%s) ===", self.dry_run)

        if self.dry_run:
            logger.info("DRY-RUN: 跳过 Playwright 启动（16 个区待采集）")
            return {"districts": [], "city_summary": {}}

        districts_data = []

        try:
            self._launch()

            for code, name in SHANGHAI_DISTRICTS.items():
                try:
                    data = self.fetch_district(code, name)
                    if data.get("rent_per_sqm"):
                        districts_data.append(data)
                except Exception as e:
                    logger.error("%s 异常: %s", name, e)
                time.sleep(1.5)  # 礼貌延迟

        finally:
            self._close()

        # 城市级汇总
        rents = [d["rent_per_sqm"] for d in districts_data if d.get("rent_per_sqm")]
        yields_list = [d["rental_yield"] for d in districts_data if d.get("rental_yield")]
        avg_rents = [d["avg_total_rent"] for d in districts_data if d.get("avg_total_rent")]

        summary = {}
        if rents:
            summary["avg_rent_per_sqm"] = round(sum(rents) / len(rents), 2)
            summary["min_rent_per_sqm"] = round(min(rents), 2)
            summary["max_rent_per_sqm"] = round(max(rents), 2)
        if yields_list:
            summary["avg_rental_yield"] = round(sum(yields_list) / len(yields_list), 2)
        if avg_rents:
            summary["avg_monthly_rent"] = round(sum(avg_rents) / len(avg_rents), 0)

        logger.info("=== Creprice Collector 完成: %d 个区, 汇总=%s ===",
                     len(districts_data), summary)

        return {"districts": districts_data, "city_summary": summary}


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--login", action="store_true", help="打开浏览器手动过验证码，保存 cookie")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--district", type=str, help="只采集某个区，如 PD")
    args = parser.parse_args()

    c = CrepriceCollector(dry_run=args.dry_run, headless=not args.dry_run and not args.login)

    if args.login:
        c.login()
    elif args.district:
        c._launch()
        data = c.fetch_district(args.district, SHANGHAI_DISTRICTS.get(args.district, args.district))
        c._close()
        print(data)
    else:
        r = c.run()
        if not args.dry_run:
            for d in r["districts"]:
                print(f"{d['name']}: 整租 {d.get('rent_per_sqm','?')}元/月/㎡, 总价 {d.get('avg_total_rent','?')}元/月, 回报率 {d.get('rental_yield','?')}%")
            print(f"\n汇总: {r['city_summary']}")
