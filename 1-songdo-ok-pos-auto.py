import argparse
import html
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
import base64
import json
import logging
import os
import re
import time
from collections import Counter

import gspread
from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchFrameException, StaleElementReferenceException, TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

LOG = logging.getLogger("songdo")
TIMEOUT = 20
LOGIN = "https://okasp.okpos.co.kr/login/login_form.jsp"
BUTTON = "#loginForm > div:nth-child(4) > div:nth-child(5) > img"
TOP = "#divTopFrameHead > div:nth-child(2) > div:nth-child(2)"
POPUP = "body > div:nth-child(3) > div:nth-child(2) > button:nth-child(1)"
FRAME = "iframe[id^='myTab1PageFrm']"
ROOT = '//*[@id="mySheet1-table"]/tbody/tr[3]'
DAILY_ROWS = ROOT + "/td[2]/div/div[1]/table/tbody/tr"
ITEM_ROWS = ROOT + "/td/div/div[1]/table/tbody/tr"

CODE_TO_CELL = {
    "000001": "C38", "000056": "C38",
    "000002": "C39", "000059": "C39",
    "000057": "C42", "000003": "C42",
    "000058": "AB38", "000004": "AB38",
    "000009": "N41", "000074": "N41",

    "000005": "N38", "000006": "N45", "000007": "C40",
    "000008": "C41", "000010": "C44", "000011": "C43",
    "000012": "AB40", "000013": "N40", "000014": "N44",
    "000015": "AB39", "000016": "N39",

    "000026": "AO39", "000027": "AO40", "000028": "AO43",
    "000029": "AO42", "000030": "AO41", "000031": "AO38",

    "000032": "AZ38", "000033": "AZ39", "000034": "AZ40",
    "000035": "AZ42", "000036": "AZ41", "000037": "AZ43",
    "000038": "AZ44", "000039": "AZ45", "000040": "AO45",

    "000041": "AB42", "000042": "AB41", "000043": "AB43",
    "000044": "AB44", "000045": "AB45", "000046": "C45"
}

# 금액으로 계산해야 하는 상품
SPECIAL_PRICES = {
    "000041": 2000, "000042": 2000, "000043": 2000,
    "000044": 3000,
    "000026": 28000, "000027": 28000,
    "000028": 22000,
    "000030": 18000, "000031": 18000
}


def require(key):
    value = os.getenv(key)
    if not value:
        raise RuntimeError(f"환경변수 누락: {key}")
    return value


def open_book():
    # JSON을 메모리에서만 사용. 인증키나 JSON 원문은 출력하지 않는다.
    try:
        key = json.loads(base64.b64decode(require("SERVICE_ACCOUNT_JSON_BASE64")))
        client = gspread.service_account_from_dict(key)
    except (ValueError, TypeError, KeyError):
        raise RuntimeError("서비스 계정 인증 정보 형식 오류") from None
    key_id = os.getenv("SONGDO_SPREADSHEET_ID", "").strip()
    book = client.open_by_key(key_id) if key_id else client.open("송도 일일/월말 정산서")
    book.worksheet("송도")
    book.worksheet("재고")
    return book


def number(row, col, label):
    if len(row) < col:
        raise ValueError(f"{label}: {col}열 누락")
    text = row[col-1].strip()
    if not re.fullmatch(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        raise ValueError(f"{label}: 빈칸 또는 숫자 형식 오류")
    return int(text.replace(",", ""))


def parse_daily(rows):
    if len(rows) < 2:
        raise ValueError("일별종합 2행 누락")
    row = rows[1]
    total = number(row, 4, "총매출")
    tables = number(row, 9, "테이블 수")
    cash = number(row, 21, "현금")
    receipt = number(row, 22, "현금영수증")
    card = total - cash - receipt
    if min(total, tables, cash, receipt, card) < 0:
        raise ValueError("일별종합 음수 또는 결제 합계 불일치. 원본 확인 필요")
    return {"E3": card, "E5": cash, "E6": receipt, "D33": tables, "E33": total}


# 합의된 매핑에서 제외할 비재고 상품만 확인 후 명시적으로 등록합니다.
IGNORE_CODES = set()
KST = timezone(timedelta(hours=9))
SALES = {"E33": "총매출", "E3": "카드", "E5": "현금", "E6": "현금영수증", "D33": "테이블 수"}
CELLS = sorted(set(CODE_TO_CELL.values()))
TARGETS = [f"'송도'!{c}" for c in SALES] + [f"'재고'!{c}" for c in CELLS]


class Halt(RuntimeError):
    """사용자가 확인해야 할 정산 조건."""


@dataclass
class Products:
    totals: Counter = field(default_factory=Counter)
    unknown: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    mapped_rows: int = 0
    blank_rows: int = 0


def parse_items(rows):
    product = Products()
    for i, row in enumerate(rows[1:], 2):
        if not any(v.strip() for v in row):
            product.blank_rows += 1
            continue
        col = 6 if i == 2 else 5
        code = "".join(row[col - 1].split()) if len(row) >= col else ""
        if not re.fullmatch(r"[0-9]{6}", code):
            # 제목·합계는 제외하되 다른 열에서 코드를 발견하면 덮어쓰지 않는다.
            if any("".join(v.split()) in CODE_TO_CELL for v in row):
                raise ValueError(f"{i}행 상품코드 열 위치 변경")
            if any(v.strip() in ("기본", "일반") for v in row[:col - 1]):
                raise ValueError(f"{i}행 상품코드 누락 또는 형식 오류")
            if len(row) >= col+2 and re.fullmatch(r"-?[\d,]+", row[col+1].strip()):
                if not any(k in " ".join(row[:col+1]) for k in ("합계", "총계", "소계")):
                    raise ValueError(f"{i}행 상품 여부 확인 필요")
            continue
        if code not in CODE_TO_CELL:
            if code not in IGNORE_CODES:
                name = row[col].strip()[:60] if len(row) > col else ""
                try:
                    qty = number(row, col+2, "미등록 수량")
                except ValueError:
                    qty = None
                try:
                    amount = number(row, col+3, "미등록 금액")
                except ValueError:
                    amount = None
                product.unknown.append((code, name, qty, amount))
            continue
        cell = CODE_TO_CELL[code]
        if code in SPECIAL_PRICES:
            price = SPECIAL_PRICES[code]
            amount = number(row, col+3, f"{i}행 {code} 금액")
            qty, rem = divmod(amount, price)
            if rem:
                product.issues.append(f"{code} 판매금액이 기준단가의 배수가 아님")
        else:
            qty = number(row, col+2, f"{i}행 {code} 수량")
        if qty < 0:
            raise ValueError(f"{i}행 {code} 음수 수량 확인 필요")
        product.mapped_rows += 1
        product.totals[cell] += qty
    if not product.mapped_rows and not product.unknown:
        raise ValueError("확인 가능한 상품 행이 없음")
    return product


def start_chrome():
    profile_dir = os.getenv("CHROME_PROFILE_DIR", "").strip()
    use_uc = os.getenv("CHROME_USE_UC", "true").lower() == "true"
    headless = os.getenv("CHROME_HEADLESS", "false").lower() == "true"
    custom_ua = os.getenv("CHROME_USER_AGENT", "").strip()
    ver_env = os.getenv("CHROME_VERSION_MAIN", "").strip()
    version_main = int(ver_env) if ver_env.isdigit() else None

    def _apply_common(opts, is_uc=False):
        env_binary = os.getenv("CHROME_BINARY", "").strip()
        default_win = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        if env_binary:
            opts.binary_location = env_binary
        elif os.name == "nt" and Path(default_win).exists():
            opts.binary_location = default_win

        if profile_dir:
            Path(profile_dir).mkdir(parents=True, exist_ok=True)
            opts.add_argument(f"--user-data-dir={profile_dir}")

        opts.add_argument("--window-size=1180,980")
        opts.add_argument("--lang=ko-KR")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-infobars")

        if headless:
            opts.add_argument("--headless=new")
            opts.add_argument("--disable-gpu")

        if custom_ua:
            opts.add_argument(f"--user-agent={custom_ua}")

        if not is_uc:
            opts.add_experimental_option("excludeSwitches", ["enable-automation"])
            opts.add_experimental_option("useAutomationExtension", False)
            opts.add_argument("--disable-blink-features=AutomationControlled")

        if os.getenv("CHROME_NO_SANDBOX", "").lower() == "true":
            opts.add_argument("--no-sandbox")

    if use_uc:
        try:
            import undetected_chromedriver as uc
            options = uc.ChromeOptions()
            _apply_common(options, is_uc=True)
            driver = uc.Chrome(
                options=options,
                use_subprocess=True,
                version_main=version_main,
            )
            LOG.info(
                "Chrome 실행 (uc | version_main=%s | headless=%s | profile=%s)",
                version_main or "auto", headless, profile_dir or "임시",
            )
            return driver
        except Exception as exc:
            LOG.warning("uc 실행 실패 (%s) -> Selenium 폴백", type(exc).__name__)

    options = webdriver.ChromeOptions()
    _apply_common(options, is_uc=False)
    service = ChromeService(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=options)

    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            "source": """
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = window.chrome || { runtime: {} };
                Object.defineProperty(navigator, 'languages', { get: () => ['ko-KR', 'ko', 'en-US', 'en'] });
                Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            """
        },
    )
    LOG.info("Chrome 실행 (selenium | headless=%s | profile=%s)", headless, profile_dir or "임시")
    return driver

def wait(driver, condition, label, seconds=TIMEOUT):
    try:
        return WebDriverWait(
            driver, seconds, poll_frequency=0.35,
            ignored_exceptions=(StaleElementReferenceException, NoSuchFrameException),
        ).until(condition)
    except TimeoutException as exc:
        raise RuntimeError(f"{label} 대기 시간 초과 ({seconds}초)") from exc


BLOCK_MARKERS = (
    "Attention Required! | Cloudflare",
    "Just a moment...",
    "Sorry, you have been blocked",
    "Enable JavaScript and cookies to continue",
    "cf-browser-verification",
    "cf_chl_opt",
    "challenges.cloudflare.com/turnstile",
)


def _page_has_block_marker(driver):
    title = driver.execute_script("return document.title || '';") or ""
    if any(m in title for m in BLOCK_MARKERS):
        return True
    html_src = driver.page_source or ""
    return any(m in html_src for m in BLOCK_MARKERS)


def _raise_block(driver, scope):
    try:
        url = driver.current_url
    except WebDriverException:
        url = "<unknown>"
    try:
        title = driver.execute_script("return document.title || '';") or ""
    except WebDriverException:
        title = "<unknown>"
    LOG.error("CF 차단 감지 | scope=%s | url=%s | title=%s", scope, url, title)
    raise RuntimeError(f"Cloudflare 차단 확인 ({scope}) - url={url}")


def check_block(driver):
    driver.switch_to.default_content()
    if _page_has_block_marker(driver):
        _raise_block(driver, "root")
    for frame_id in ("LoginActionFrame", "MainFrm", "MyMenuFrm"):
        frames = driver.find_elements(By.ID, frame_id)
        if not frames:
            continue
        try:
            driver.switch_to.frame(frames[0])
            if _page_has_block_marker(driver):
                _raise_block(driver, frame_id)
        except WebDriverException as exc:
            if isinstance(exc, RuntimeError):
                raise
        finally:
            driver.switch_to.default_content()

def login_ready(driver):
    check_block(driver)
    return (driver.find_elements(By.CSS_SELECTOR, TOP)
            and driver.find_elements(By.ID, "MyMenuFrm")
            and driver.find_elements(By.ID, "MainFrm"))


def login(driver, user, password):
    driver.get(LOGIN)
    check_block(driver)
    for element_id, value in (("user_id", user), ("user_pwd", password)):
        field = wait(driver, EC.visibility_of_element_located((By.ID, element_id)), element_id)
        field.clear()
        field.send_keys(value)
    wait(driver, EC.element_to_be_clickable((By.CSS_SELECTOR, BUTTON)), "로그인 버튼").click()
    LOG.info("로그인 요청 완료")
    wait(driver, login_ready, "로그인 후 상단 메뉴와 프레임", 30)
    LOG.info("OKPOS 메인 화면 확인")


def open_reports(driver):
    driver.switch_to.default_content()

    clicked = set()

    def clear_popup(d):
        for btn in d.find_elements(By.CSS_SELECTOR, POPUP):
            if btn.is_displayed() and btn.is_enabled():
                if btn.id not in clicked:
                    btn.click()
                    clicked.add(btn.id)
                return False
        return not any(el.is_displayed() for el in
                       d.find_elements(By.CSS_SELECTOR, "[id^='divPopupBackground']"))

    wait(driver, clear_popup, "공지 팝업 닫기")
    wait(driver, EC.element_to_be_clickable((By.CSS_SELECTOR, TOP)), "즐겨찾기").click()
    wait(driver, EC.frame_to_be_available_and_switch_to_it("MyMenuFrm"), "즐겨찾기 프레임")
    menu = wait(driver, EC.presence_of_element_located((By.ID, "sd3")), "일별종합 메뉴")
    driver.execute_script("arguments[0].click();", menu)
    driver.switch_to.default_content()


def switch_report(driver, tab):
    driver.switch_to.default_content()
    wait(driver, EC.frame_to_be_available_and_switch_to_it("MainFrm"), "메인 프레임")
    title = wait(driver, EC.presence_of_element_located(
        (By.ID, f"myTab1_tabTitle_{tab}")), f"탭 {tab}")
    driver.execute_script("arguments[0].click();", title)

    def active_frame(d):
        visible = [f for f in d.find_elements(By.CSS_SELECTOR, FRAME) if f.is_displayed()]
        if len(visible) == 1:
            return visible[0]
        return False

    frame = wait(driver, active_frame, f"탭 {tab} 활성 프레임")
    driver.switch_to.frame(frame)
    wait(driver, lambda d: d.execute_script(
        "return document.readyState === 'complete' && typeof window.fnSearch === 'function';"
    ), f"탭 {tab} 조회 함수")


# 이미 표시된 이전 표를 즉시 채택하지 않도록 조회 후 표의 변경을 확인한다.
START_QUERY = """
const root = '#mySheet1-table';
if (window.__songdoWatch) window.__songdoWatch.disconnect();
window.__songdoChanged = false;
const watch = new MutationObserver(records => {
  for (const rec of records) {
    const node = rec.target.nodeType === 1 ? rec.target : rec.target.parentElement;
    const hasTable = n => n.nodeType === 1 && (n.matches(root) || n.querySelector(root));
    if ((node && node.closest(root)) || Array.from(rec.addedNodes).some(hasTable)) {
      window.__songdoChanged = true;
      break;
    }
  }
});
watch.observe(document.body, {subtree:true, childList:true, characterData:true});
window.__songdoWatch = watch;
if (arguments[0] === 0) window.fnSearch(); else window.fnSearch(1);
"""

READ_ROWS = """
if (!window.__songdoChanged || document.readyState !== 'complete'
    || (window.jQuery && window.jQuery.active > 0)) return null;
const result = document.evaluate(arguments[0], document, null,
                                 XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
const rows = [];
for (let i=0; i < result.snapshotLength; i++) {
  const row = result.snapshotItem(i);
  rows.push(Array.from(row.cells, cell => cell.textContent.trim()));
}
return rows;
"""


def query(driver, tab):
    label = "일별종합" if tab == 0 else "상품별 일매출"
    xpath = DAILY_ROWS if tab == 0 else ITEM_ROWS
    parse = parse_daily if tab == 0 else parse_items
    switch_report(driver, tab)
    LOG.info("%s 조회 시작", label)
    driver.execute_script(START_QUERY, tab)
    previous = None
    since = 0.0
    reason = "조회 후 표 변경을 확인하지 못했습니다."

    def stable(d):
        nonlocal previous, since, reason
        rows = d.execute_script(READ_ROWS, xpath)
        if not rows or len(rows) < 2:
            previous = None
            return False
        if rows != previous:
            previous, since = rows, time.monotonic()
            return False
        if time.monotonic() - since < 1.0:
            return False
        try:
            return (parse(rows), len(rows))
        except ValueError as exc:
            reason = str(exc)
            return False

    try:
        result, count = WebDriverWait(driver, 30, poll_frequency=0.4).until(stable)
    except TimeoutException as exc:
        raise RuntimeError(f"{label} 검증 실패: {reason}") from exc
    finally:
        driver.switch_to.default_content()
    LOG.info("%s 검증 완료 (표 %d행)", label, count)
    return result


@dataclass
class Audit:
    mode: str
    detail: bool
    started: float = field(default_factory=time.monotonic)
    date: str = field(default_factory=lambda: datetime.now(KST).date().isoformat())
    stage: str = "준비"
    status: str = "실패"
    write: str = "시트 미변경"
    sales: dict = field(default_factory=dict)
    products: Products = field(default_factory=Products)
    before: dict = field(default_factory=dict)
    changes: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    verified: int = 0
    planned: bool = False

    def step(self, name):
        self.stage = name
        LOG.info("%s", name)

    def summary(self):
        elapsed = time.monotonic() - self.started
        out = [
            "## 무궁 송도 · OKPOS 정산", "",
            "| 항목 | 결과 |", "|---|---|",
            f"| 실행일 (한국시간) | {self.date} |",
            f"| 모드 | {self.mode} |", f"| 결과 | {self.status} |",
            f"| 마지막 단계 | {self.stage} |", f"| 시트 | {self.write} |",
            f"| 처리 시간 | {elapsed:.1f}초 |",
        ]
        p = self.products
        if self.sales and self.detail:
            for c, title in SALES.items():
                suffix = "개" if c == "D33" else "원"
                out.append(f"| {title} | {self.sales[c]:,}{suffix} |")
            if self.sales["D33"]:
                avg = self.sales["E33"] / self.sales["D33"]
                out.append(f"| 테이블당 매출 | {avg:,.0f}원 |")
        if p.mapped_rows or p.unknown:
            out += [f"| 매핑된 상품 행 | {p.mapped_rows} |",
                    f"| 수량이 있는 재고 셀 | {sum(v>0 for v in p.totals.values())} |",
                    f"| 건너뛴 공백 행 | {p.blank_rows} |",
                    f"| 미등록 코드 수 | {len(set(r[0] for r in p.unknown))} |"]
        if self.planned:
            out += [f"| 변경 후보 | {len(self.changes)}셀 |",
                    f"| 저장 후 재검증 | {self.verified}셀 |"]
        if p.unknown:
            out += ["", "### 미등록 상품", ""]
            if self.detail:
                out += ["| 코드 | 상품명 | 수량 | 금액 |","|---|---|---:|---:|"]
                for code, name, qty, amt in p.unknown[:80]:
                    name = html.escape(re.sub(r"[^\w가-힣 ()+./-]", " ", name)).strip() or "확인 필요"
                    q = "?" if qty is None else f"{qty:,}"
                    a = "?" if amt is None else f"{amt:,}"
                    out.append(f"| {code} | {name} | {q} | {a} |")
            else:
                out.append(", ".join(sorted({r[0] for r in p.unknown})))
        if self.detail and self.changes:
            out += ["","### 변경 후보 (저장 여부는 위 결과 참조)", "",
                    "| 셀 | 기존 | 조회 |", "|---|---:|---:|"]
            for key, val in self.changes.items():
                old = self.before.get(key)
                out.append(f"| {key} | {'빈칸' if old is None else old} | {val} |")
        for label, lines in (("반영 보류 및 오류",self.blocks),("주의",self.warnings)):
            if lines:
                out += ["", f"### {label}", ""] + [f"- {v}" for v in lines[:80]]
        if not self.detail:
            out += ["", "매출액·상품명·셀별 수량은 기본 설정에서 숨깁니다."]
        result = "\n".join(out) + "\n"
        LOG.info("%s | %s | %.1f초", self.status, self.write, elapsed)
        target = os.getenv("GITHUB_STEP_SUMMARY")
        if target:
            with Path(target).open("a", encoding="utf-8") as f:
                f.write(result)
        else:
            print(result)


def sheet_snapshot(book):
    # FORMULA로 읽어 계산 결과가 숫자인 수식 셀도 덮어쓰지 않는다.
    data = book.values_batch_get(TARGETS, params={"valueRenderOption": "FORMULA"})
    ranges = data.get("valueRanges", [])
    if len(ranges) != len(TARGETS):
        raise Halt("시트 조회 응답의 범위 수가 다릅니다.")
    result = {}
    for address, part in zip(TARGETS, ranges):
        label = part.get("range", "").replace("'", "").replace("$", "")
        if label.split(":")[0] != address.replace("'", ""):
            raise Halt(f"{address} 응답 위치 불일치")
        grid = part.get("values", [])
        value = grid[0][0] if grid and grid[0] else None
        if value is None or value == "":
            n = None
        elif type(value) is int or (type(value) is float and value.is_integer()):
            n = int(value)
        elif isinstance(value, str) and re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value.strip()):
            n = int(value.replace(",", ""))
        else:
            raise Halt(f"{address}에 수식 또는 숫자 이외의 값이 있습니다. 자동 덮어쓰기 중단")
        if n is not None and n < 0:
            raise Halt(f"{address} 기존 값이 음수입니다.")
        result[address] = n
    return result


def compare(a):
    sales, p, old = a.sales, a.products, a.before
    if set(sales) != set(SALES) or set(old) != set(TARGETS):
        raise Halt("매출 또는 비교 범위 누락")
    if not set(p.totals).issubset(CELLS):
        raise Halt("매핑 범위 밖 재고 셀")
    if any(type(n) is not int or n < 0 for n in [*sales.values(), *p.totals.values()]):
        raise Halt("숫자 형식 또는 음수 확인 필요")
    if sales["E33"] != sales["E3"] + sales["E5"] + sales["E6"]:
        raise Halt("결제 합계 불일치")
    a.blocks.extend(p.issues)
    if p.unknown:
        a.blocks.append("미등록 코드가 있습니다. 상품 매핑 또는 비재고 제외 목록 확인 필요")
    if not p.mapped_rows:
        a.blocks.append("매핑된 상품 행 없음")
    if sales["E33"] and not any(p.totals.values()):
        a.blocks.append("매출은 있지만 재고 수량이 모두 0입니다.")
    if not sales["E33"] and any(p.totals.values()):
        a.blocks.append("총매출이 0이지만 판매수량이 있습니다.")
    if sales["E33"] and not sales["D33"]:
        a.warnings.append("총매출이 있으나 테이블 수가 0입니다.")
    for cell, val in sales.items():
        key = f"'송도'!{cell}"
        prior = old[key]
        if prior != val:
            a.changes[key] = val
        if prior and val < prior:
            msg = f"{SALES[cell]} 감소"
            if a.detail:
                msg += f" ({prior:,} → {val:,})"
            if cell in ("E33", "D33"):
                a.blocks.append(msg + " · 취소 또는 날짜 변경 확인 필요")
            else:
                a.warnings.append(msg)
    for cell in CELLS:
        key = f"'재고'!{cell}"
        prior = old[key]
        qty = p.totals.get(cell)
        if qty and prior != qty:
            a.changes[key] = qty
        if prior and (qty is None or qty < prior):
            condition = "조회에서 사라짐" if qty is None else "판매수량 감소"
            msg = f"{key} {condition}"
            if a.detail:
                msg += f" ({prior} → {qty if qty is not None else '행 없음'})"
            a.blocks.append(msg)
    a.planned = True


def sync_sheet(book, a):
    a.step("기존 매출·재고 비교")
    a.before = sheet_snapshot(book)
    compare(a)
    if a.blocks:
        raise Halt("이상 항목을 확인할 때까지 두 시트 모두 보존합니다.")
    if a.mode == "preview":
        a.status = "비교 완료"
        return
    if not a.changes:
        a.status = "변경 없음"
        return
    a.step("저장 직전 동시 변경 확인")
    if sheet_snapshot(book) != a.before:
        raise Halt("비교 도중 다른 작업이 시트를 변경했습니다.")
    if datetime.now(KST).date().isoformat() != a.date:
        raise Halt("작업 중 한국 날짜 변경. 조회일 확인 필요")
    payload = {"valueInputOption": "RAW", "data": [
        {"range": key, "values": [[val]]} for key, val in a.changes.items()
    ]}
    a.step("변경 셀 일괄 저장")
    a.write = "저장 요청 결과 미확인 · 재실행 전 시트 확인"
    try:
        response = book.values_batch_update(payload)
    except Exception as exc:
        # 전송 중 연결이 끊겨도 이미 반영됐을 수 있어 쓰기를 재전송하지 않는다.
        a.warnings.append(f"저장 응답 미확인 ({type(exc).__name__}). 재조회로 확인")
    else:
        if response.get("totalUpdatedCells") != len(a.changes):
            a.warnings.append("저장 응답 셀 수 불일치. 재조회로 확인")
    a.step("저장 후 원본 대조")
    after = sheet_snapshot(book)
    desired = {**a.before, **a.changes}
    mismatches = [k for k in TARGETS if after[k] != desired[k]]
    a.verified = sum(after[k] == val for k, val in a.changes.items())
    if mismatches:
        a.write = "저장 후 불일치 · 수동 확인 필요"
        raise Halt("불일치 셀 " + ", ".join(mismatches))
    a.write = f"변경 {len(a.changes)}셀 확인 · 전체 {len(TARGETS)}셀 대조 완료"
    a.status = "저장 확인 완료"


def run(a):
    a.step("환경변수 확인")
    user = require("SONGDO_OK_POS_ID")
    password = require("SONGDO_OK_POS_PW")
    if a.mode != "dry-run":
        require("SERVICE_ACCOUNT_JSON_BASE64")
    a.step("Chrome 실행")
    driver = start_chrome()
    try:
        LOG.info("Chrome %s 실행", driver.capabilities.get("browserVersion", ""))
        a.step("OKPOS 로그인")
        login(driver, user, password)
        a.step("매출 메뉴 열기")
        open_reports(driver)
        a.step("일별종합 조회")
        a.sales = query(driver, 0)
        a.step("상품별 일매출 조회")
        a.products = query(driver, 5)
    finally:
        try:
            driver.quit()
        except WebDriverException:
            a.warnings.append("Chrome 종료 상태 확인 필요")
    if a.mode == "dry-run":
        a.blocks.extend(a.products.issues)
        if a.products.unknown or a.blocks:
            raise Halt("상품 코드 또는 기준단가 확인 필요")
        a.status = "조회 완료 · Google Sheets 미접속"
        return
    a.step("Google Sheets 연결")
    sync_sheet(open_book(), a)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="시트 접속 없이 조회")
    group.add_argument("--mode", choices=("preview", "write"), default="preview")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="[%(levelname)s] %(message)s")
    LOG.setLevel(logging.INFO)
    a = Audit("dry-run" if args.dry_run else args.mode, os.getenv("OKPOS_DETAIL", "").lower() == "true")
    exit_code = 1
    try:
        run(a)
        exit_code = 0
    except Halt as exc:
        a.status = "반영 보류" if a.write == "시트 미변경" else "검증 실패"
        a.blocks.append(str(exc))
    except RuntimeError as exc:
        a.blocks.append(str(exc))
    except Exception as exc:
        a.blocks.append(f"{a.stage} 오류 ({type(exc).__name__})")
    finally:
        for reason in a.blocks:
            LOG.error("%s", reason)
        a.summary()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())



