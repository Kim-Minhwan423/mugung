"""무궁 송도 OKPOS 정산. 기존 YML은 실제 반영, --dry-run은 조회 전용."""
import argparse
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
    book = client.open("송도 일일/월말 정산서")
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


def parse_items(rows):
    totals = Counter()
    unknown = set()
    matched = 0
    for i, row in enumerate(rows[1:], 2):
        if not any(v.strip() for v in row):
            continue
        # 기존 IBSheet 표의 첫 상품 행은 이후 행보다 앞쪽에 셀이 하나 더 있다.
        col = 6 if i == 2 else 5
        code = "".join(row[col-1].split()) if len(row) >= col else ""
        if code not in CODE_TO_CELL:
            if any("".join(v.split()) in CODE_TO_CELL for v in row):
                raise ValueError(f"상품 {i}행: 상품코드 열 위치가 달라졌습니다.")
            if re.fullmatch(r"[0-9]{6}", code):
                unknown.add(code)
            elif len(row) >= col + 2 and row[col-1].strip() and any(
                v.strip() in ("기본", "일반") for v in row[:col-1]
            ):
                raise ValueError(f"상품 {i}행: 코드 형식 오류")
            continue
        if code in SPECIAL_PRICES:
            amount = number(row, col+3, f"{i}행 {code} 금액")
            if amount < 0:
                raise ValueError(f"{i}행 {code}: 음수 판매액 확인 필요")
            qty, remainder = divmod(amount, SPECIAL_PRICES[code])
            if remainder:
                LOG.warning("%s 금액이 단가의 배수가 아님. 기존 정수 나눗셈 적용", code)
        else:
            qty = number(row, col+2, f"{i}행 {code} 수량")
            if qty < 0:
                raise ValueError(f"{i}행 {code}: 음수 수량 확인 필요")
        totals[CODE_TO_CELL[code]] += qty
        matched += 1
    if unknown:
        LOG.warning("기존 매핑에 없어 제외한 코드: %s", ", ".join(sorted(unknown)))
    if not matched:
        raise ValueError("등록된 상품 행이 없어 시트 반영 중단")
    return {cell: qty for cell, qty in sorted(totals.items()) if qty != 0}


def build_payload(sales, items):
    if set(sales) != {"E3", "E5", "E6", "D33", "E33"}:
        raise ValueError("필수 매출 셀 누락")
    if not set(items).issubset(CODE_TO_CELL.values()):
        raise ValueError("미등록 재고 셀")
    if sales["E33"] > 0 and not any(items.values()):
        raise ValueError("매출은 있는데 유효 재고 수량이 없습니다.")
    data = []
    for tab, values in (("송도", sales), ("재고", items)):
        for cell, value in values.items():
            if type(value) is not int or value < 0:
                raise ValueError(f"{tab} {cell}: 값 확인 필요")
            if tab == "재고" and value == 0:
                continue
            data.append({"range": f"'{tab}'!{cell}", "values": [[value]]})
    return {"valueInputOption": "RAW", "data": data}


def start_chrome():
    options = webdriver.ChromeOptions()
    options.binary_location = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    service = ChromeService(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=options)


def wait(driver, condition, label, seconds=TIMEOUT):
    try:
        return WebDriverWait(
            driver, seconds, poll_frequency=0.35,
            ignored_exceptions=(StaleElementReferenceException, NoSuchFrameException),
        ).until(condition)
    except TimeoutException as exc:
        raise RuntimeError(f"{label} 대기 시간 초과 ({seconds}초)") from exc


def check_block(driver):
    title = driver.execute_script("return document.title || '';")
    if ("Attention Required! | Cloudflare" in title
            or "Sorry, you have been blocked" in driver.page_source):
        raise RuntimeError("Cloudflare 로그인 요청 차단 확인. 재시도 없이 종료")


def login_ready(driver):
    driver.switch_to.default_content()
    check_block(driver)
    frames = driver.find_elements(By.ID, "LoginActionFrame")
    if frames:
        try:
            driver.switch_to.frame(frames[0])
            check_block(driver)
        finally:
            driver.switch_to.default_content()
    return (driver.find_elements(By.CSS_SELECTOR, TOP)
            and driver.find_elements(By.ID, "MyMenuFrm")
            and driver.find_elements(By.ID, "MainFrm"))


def login(driver, user, password):
    driver.set_page_load_timeout(120)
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


def run(dry_run=False):
    user = require("SONGDO_OK_POS_ID")
    password = require("SONGDO_OK_POS_PW")
    book = None if dry_run else open_book()
    driver = start_chrome()
    try:
        LOG.info("Chrome %s 실행", driver.capabilities.get("browserVersion", ""))
        login(driver, user, password)
        open_reports(driver)
        sales = query(driver, 0)
        items = query(driver, 5)
        payload = build_payload(sales, items)
    finally:
        try:
            driver.quit()
        except WebDriverException:
            LOG.warning("Chrome 종료 상태를 확인할 수 없습니다.")

    LOG.info("매출 5셀, 재고 %d셀 검증 완료", len(items))
    if dry_run:
        LOG.info("조회 전용. Google Sheets 접속 및 변경 없음")
        return
    # 같은 스프레드시트의 두 탭을 한 번의 values.batchUpdate로 전송한다.
    LOG.info("구글시트 일괄 반영 요청")
    result = book.values_batch_update(payload)
    if result.get("totalUpdatedCells") != len(payload["data"]):
        raise RuntimeError("응답의 반영 셀 수 불일치. 재실행 전 시트를 확인하세요.")
    LOG.info("송도 매출 및 재고 업데이트 완료 (%d셀)", result["totalUpdatedCells"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="시트 변경 없이 조회만 수행")
    args = parser.parse_args()
    run(dry_run=args.dry_run)


