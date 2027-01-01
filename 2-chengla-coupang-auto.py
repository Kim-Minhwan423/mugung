import os
import sys
import re
import time
import logging
import base64
import json
from collections import Counter
from seleniumbase import Driver

# Selenium
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
)
from selenium.webdriver.common.by import By

from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


# Google Sheets
import gspread
from oauth2client.service_account import ServiceAccountCredentials

###############################################################################
# 1. 로깅 설정
###############################################################################


def open_google_sheet_with_retry(client, sheet_name, retries=5):
    for attempt in range(1, retries + 1):
        try:
            doc = client.open(sheet_name)
            return doc
        except Exception as e:
            print(f"[경고] 구글 시트 연결 실패 (시도 {attempt}/{retries}) → {e}")
            time.sleep(3)
    raise RuntimeError(f"구글 시트 연결 실패: {sheet_name}")

def setup_logging(log_filename='script.log'):
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    # 콘솔 로그
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(logging.INFO)
    stream_formatter = logging.Formatter('%(message)s')
    stream_handler.setFormatter(stream_formatter)
    logger.addHandler(stream_handler)

    # 파일 로그
    file_handler = logging.FileHandler(log_filename, encoding='utf-8')
    file_handler.setLevel(logging.INFO)
    file_formatter = logging.Formatter('%(message)s')
    file_handler.setFormatter(file_formatter)
    logger.addHandler(file_handler)

###############################################################################
# 2. 환경 변수 불러오기
###############################################################################
def get_environment_variables():
    coupang_id = os.getenv("CHENGLA_COUPANG_ID")
    coupang_pw = os.getenv("CHENGLA_COUPANG_PW")
    service_account_json_b64 = os.getenv("SERVICE_ACCOUNT_JSON_BASE64")

    if not coupang_id or not coupang_pw:
        raise ValueError("CHENGLA_COUPANG_ID 혹은 CHENGLA_COUPANG_PW 환경변수가 설정되지 않았습니다.")
    if not service_account_json_b64:
        raise ValueError("SERVICE_ACCOUNT_JSON_BASE64 환경변수가 설정되지 않았습니다.")

    return coupang_id, coupang_pw, service_account_json_b64

###############################################################################
# 3. Chrome 드라이버 세팅
###############################################################################
def get_chrome_driver():
    driver = Driver(
        browser="chrome",
        uc=True,
        headless=True,
        window_size="1280,960"
    )

    logging.info("[INFO] SeleniumBase 초기화 완료")
    return driver

###############################################################################
# 4. 쿠팡이츠 로그인 & 팝업 닫기
###############################################################################
def login_coupang_eats(driver, user_id, password):
    driver.get("https://store.coupangeats.com/merchant/login")
    logging.info("쿠팡이츠 상점 로그인 페이지 접속 완료")
    time.sleep(3)

    # 아이디 입력
    username_input = WebDriverWait(driver, 10).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, "#loginId"))
    )
    username_input.clear()
    username_input.send_keys(user_id)
    logging.info("아이디 입력")
    time.sleep(1)

    # 비밀번호 입력
    password_input = driver.find_element(By.CSS_SELECTOR, "#password")
    password_input.clear()
    password_input.send_keys(password)
    logging.info("비밀번호 입력")
    time.sleep(1)

    # 로그인 성공할 때까지 버튼 계속 누르기
    for attempt in range(1, 10):
        try:
            login_button = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR,
                    "#merchant-login > div > div.center-form > div > div > div > form > button"))
            )
            login_button.click()
            logging.info("로그인 버튼 클릭")

            # ✅ URL이 변경될 때까지 대기
            WebDriverWait(driver, 15).until(
                lambda d: "management" in d.current_url
            )
            logging.info("로그인 성공! URL 변경 감지됨 → " + driver.current_url)
            return

        except TimeoutException:
            logging.warning(f"로그인 확인 실패 ({attempt}/3)")
            if "management" in driver.current_url:
                return
            time.sleep(1)
    raise RuntimeError("쿠팡이츠 로그인 실패")

def close_coupang_popup(driver):

    popup_selectors = [
        "#merchant-onboarding-body > div.dialog-modal-wrapper.ewcwfst11.css-1fltowx.e1gf2dph0 > div > div > div > div.css-1qxt55j.ewcwfst2 > button.css-ralha4.ewcwfst1",
        "#merchant-onboarding-body > div.dialog-modal-wrapper.css-g20w7n.e1gf2dph0 > div > div > div > button",
    ]

    for idx, selector in enumerate(popup_selectors, start=1):
        try:
            time.sleep(5)
            logging.info(f"[팝업{idx}] 클릭 시도")

            element = WebDriverWait(driver, 2).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
            )

            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
            time.sleep(0.5)

            driver.execute_script("arguments[0].click();", element)

            logging.info(f"[팝업{idx}] 클릭 성공")
            time.sleep(1)  # ✅ 1초 대기

        except TimeoutException:
            logging.info(f"[팝업{idx}] 없음 또는 클릭 불가 → 스킵")
        except Exception as e:
            logging.info(f"[팝업{idx}] 예외 발생 → {e}")

    # 매출관리 버튼
    try:
        order_management_button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "#merchant-management > div.css-1l8q109.e1qi3h640 > nav > div.css-p1lk7q.esf794x2 > ul > li:nth-child(5) > a")
            )
        )
        order_management_button.click()
        logging.info("매출관리 버튼 클릭")
        time.sleep(3)
    except TimeoutException:
        raise RuntimeError("매출관리가 나타나지 않아 스킵")

    # 펼쳐보기 버튼
    try:
        float_dropdown_button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "#merchant-management > div.css-1l8q109.e1qi3h640 > div > div.management-scroll > div.css-15wkh1f.e1qyck0i0 > div > div.order-page > div.sales-search-row.css-iwjvr0.e1d5jyyc0 > div.sales-search-filters-date-picker.css-18vw3vd.e4pgcj010 > div > div > svg")
            )
        )
        float_dropdown_button.click()
        logging.info("펼쳐보기 버튼 클릭")
        time.sleep(2)
    except TimeoutException:
        raise RuntimeError("펼처보기가 나타나지 않아 스킵")

###############################################################################
# 5. '오늘' 버튼 + '조회' 버튼
###############################################################################
def click_today_and_search(driver):
    # 오늘 버튼
    try:
        today_button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                "#merchant-management > div.css-1l8q109.e1qi3h640 > div > div.management-scroll > div.css-15wkh1f.e1qyck0i0 > div > div.order-page > div.sales-search-row.css-iwjvr0.e1d5jyyc0 > div.sales-search-filters-date-picker.css-18vw3vd.e4pgcj010 > div > div.css-mc9tgf.e4pgcj05 > div.css-h5a8xm.e4pgcj04 > span:nth-child(1) > label > svg"
            ))
        )
        today_button.click()
        logging.info("오늘 버튼 클릭")
        time.sleep(2)
    except TimeoutException:
        raise RuntimeError("오늘 버튼을 찾지 못했습니다.")

    # 조회 버튼
    try:
        search_button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                "#merchant-management > div.css-1l8q109.e1qi3h640 > div > div.management-scroll > div.css-15wkh1f.e1qyck0i0 > div > div.order-page > div.sales-search-row.css-iwjvr0.e1d5jyyc0 > div.sales-search-filters-date-picker.css-18vw3vd.e4pgcj010 > button"
            ))
        )
        search_button.click()
        logging.info("조회 버튼 클릭")
        time.sleep(3)
    except TimeoutException:
        raise RuntimeError("조회 버튼을 찾지 못했습니다.")

###############################################################################
# 6. 매출액 추출
###############################################################################
def get_today_revenue(driver):
    revenue_selector = (
        "#merchant-management > div.css-1l8q109.e1qi3h640 > div > div.management-scroll > div.css-15wkh1f.e1qyck0i0 > div > div.order-page > div.summary-wrapper > div > div.body-txt.summary-row > div.h1-txt > span:nth-child(1)"
    )
    try:
        revenue_element = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, revenue_selector))
        )
    except TimeoutException:
        raise RuntimeError("매출액 요소를 찾지 못했습니다.")

    revenue_text = revenue_element.text
    logging.info(f"조회된 매출액 텍스트: {revenue_text}")

    cleaned = revenue_text.replace(",", "").replace("원", "").strip()
    try:
        revenue_int = int(cleaned)
        logging.info(f"매출액(정수) = {revenue_int}")
        return revenue_int
    except ValueError:
        raise ValueError(f"매출액 변환 실패: {revenue_text}")

###############################################################################
# 7. 주문 목록 스크래핑 (페이지 버튼 이동, 무한)
###############################################################################
def expand_and_parse_order(driver, order_index):
    row_selector = (
        f"ul.order-search-result-content.row > li:nth-child({order_index})"
    )
    row = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, row_selector))
    )

    if "expanded" not in (row.get_attribute("class") or "").split():
        button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                row_selector + " > section.order-item div.order-price > button.order-expand-btn"
            ))
        )
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
        button.click()
        logging.info(f"{order_index}번째 주문 펼치기 버튼 클릭 성공")

    return parse_expanded_order(driver, order_index)


def parse_expanded_order(driver, order_index):
    try:
        expanded_section = WebDriverWait(driver, 10).until(
            EC.visibility_of_element_located((
                By.CSS_SELECTOR,
                f"ul.order-search-result-content.row > "
                f"li:nth-child({order_index}).expanded > "
                "section.order-details.initial-order-detail"
            ))
        )

    except (NoSuchElementException, TimeoutException):
        raise RuntimeError(
            f"{order_index}번째 주문 상세 확인 실패"
        )

    item_elements = WebDriverWait(driver, 10).until(
        EC.presence_of_all_elements_located((
            By.CSS_SELECTOR,
            f"ul.order-search-result-content.row > li:nth-child({order_index}).expanded "
            "section.order-details ul.order-items > li"
        ))
    )

    results = []

    for idx, item_el in enumerate(item_elements, start=1):
        try:
            name_el = item_el.find_element(
                By.CSS_SELECTOR,
                "div.order-detail-item > div.col-7"
            )

            qty_el = item_el.find_element(
                By.CSS_SELECTOR,
                "div.order-detail-item > div.col-2.text-nowrap"
            )

            raw_name = name_el.text.strip()
            lines = raw_name.split('\n')
            item_name = lines[0]

            item_qty = qty_el.text.strip()

            results.append((item_name, item_qty))

            logging.info(
                f"  - ({idx}) 품목명='{item_name}', "
                f"판매량='{item_qty}'"
            )

        except Exception as e:
            raise RuntimeError(
                f"{order_index}번째 주문의 {idx}번 품목 파싱 실패"
            ) from e

    return results

def scrape_orders_in_page(driver):
    rows = driver.find_elements(
        By.CSS_SELECTOR,
        "ul.order-search-result-content.row > li"
    )

    all_items = []

    if not rows:
        raise RuntimeError(
            "주문 목록이 비어 있습니다. 실제 무주문 여부 확인 필요"
        )

    logging.info(f"현재 페이지 주문 {len(rows)}건")

    for i in range(1, len(rows) + 1):

        # 주문 취소 여부 확인
        row = driver.find_element(
            By.CSS_SELECTOR,
            f"ul.order-search-result-content.row > li:nth-child({i})"
        )

        order_status = row.find_element(
            By.CSS_SELECTOR,
            "section.order-item div.order-price > span.d-block"
        ).text.strip()

        if order_status == "주문취소":
            logging.info(f"{i}번째 주문 취소 건 - 집계 제외")
            continue

        # 정상 주문 상세 확인
        items = expand_and_parse_order(driver, i)

        time.sleep(1)

        if not items:
            raise RuntimeError(
                f"{i}번째 주문 수집 실패: 시트 입력 중단"
            )

        all_items.extend(items)

    return all_items
    
def scrape_all_pages_by_buttons(driver):
    all_data = []
    current_page = 1

    while True:
        if current_page > 100:
            raise RuntimeError("페이지 수집 상한 초과")
        logging.info(f"\n=== [PAGE {current_page}] ===")
        items_in_this_page = scrape_orders_in_page(driver)
        all_data.extend(items_in_this_page)

        next_page = current_page + 1
        success = go_to_page_button(driver, next_page)
        if not success:
            logging.info(f"{next_page}페이지 버튼이 없어 종료")
            break

        current_page = next_page
        time.sleep(1)

    return all_data

def go_to_page_button(driver, page_number):
    selector = "ul.order-search-result-content.row"

    # 현재 페이지 주문 목록 저장
    old = driver.find_element(By.CSS_SELECTOR, selector)
    old_text = old.text

    # 다음 페이지 버튼
    next_button_selector = (
        'button[data-at="next-btn"]'
    )

    try:
        next_button = WebDriverWait(driver, 5).until(
            EC.presence_of_element_located((
                By.CSS_SELECTOR,
                next_button_selector
            ))
        )

    except TimeoutException:
        raise RuntimeError("다음 페이지 버튼 확인 실패")

    # 마지막 페이지 여부 확인
    button_class = next_button.get_attribute("class") or ""

    if (
        "hide-btn" in button_class.split()
        or not next_button.is_displayed()
        or not next_button.is_enabled()
        or next_button.get_attribute("aria-disabled") == "true"
    ):
        logging.info("마지막 페이지 도달")
        return False

    # 다음 페이지 버튼 클릭
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center'});",
        next_button
    )

    time.sleep(0.5)

    next_button.click()

    # 페이지 변경 확인
    WebDriverWait(driver, 15).until(
        lambda d: (
            any(
                button.text.strip() == str(page_number)
                for button in d.find_elements(
                    By.CSS_SELECTOR, "ul > li > button.active"
                )
            )
            and d.find_element(By.CSS_SELECTOR, selector).text != old_text
            and bool(d.find_elements(By.CSS_SELECTOR, selector + " > li"))
        )
    )

    logging.info(f"{page_number}페이지 변경 확인")

    return True

###############################################################################
# 8. 구글 시트
###############################################################################
def get_gspread_client_from_b64(service_account_json_b64):
    json_bytes = base64.b64decode(service_account_json_b64)
    json_str = json_bytes.decode('utf-8')
    json_keyfile = json.loads(json_str)

    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_dict(json_keyfile, scope)
    client = gspread.authorize(creds)
    return client

def update_sheets(doc, mugeung_sheet, revenue, item_cell_map, item_quantity_map):
    day = int(mugeung_sheet.acell("E1").value)
    if not 1 <= day <= 31:
        raise ValueError(f"E1 일자 오류: {day}")

    matches = [
        cell.row for cell in mugeung_sheet.range("U3:U33")
        if str(cell.value).strip() == str(day)
    ]
    if len(matches) != 1:
        raise RuntimeError(f"U열 일자 {day} 검색 결과: {len(matches)}건")

    totals = Counter()
    for name, qty in item_quantity_map.items():
        if name not in item_cell_map:
            logging.warning(f"[재고] 미매핑 메뉴: {name} / {qty}")
            continue
        totals[item_cell_map[name]] += qty

    row = matches[0]
    updates = [{"range": f"'청라'!X{row}", "values": [[revenue]]}]
    for col in ("G", "R", "AH", "AS", "BD"):
        updates.append({
            "range": f"'재고'!{col}38:{col}45",
            "values": [[totals.get(f"{col}{r}", "")] for r in range(38, 46)]
        })

    doc.values_batch_update({
        "valueInputOption": "RAW",
        "data": updates
    })
    logging.info(f"[청라] X{row} 매출액 {revenue:,}원 입력 완료")
    logging.info(f"[재고] {len(totals)}개 셀 입력 완료 (0은 공란)")


###############################################################################
# 9. 메인 실행 흐름
###############################################################################
def main():
    setup_logging('script.log')

    coupang_id, coupang_pw, service_account_json_b64 = get_environment_variables()
    driver = get_chrome_driver()

    all_order_items = []
    today_revenue = 0

    try:
        # 1) 로그인
        login_coupang_eats(driver, user_id=coupang_id, password=coupang_pw)
        close_coupang_popup(driver)

        # 2) 오늘/조회
        click_today_and_search(driver)

        # 3) 매출액
        today_revenue = get_today_revenue(driver)
        logging.info(f"[결과] 오늘 매출액: {today_revenue}")

        # 4) 주문 스크래핑
        all_order_items = scrape_all_pages_by_buttons(driver)
        logging.info(f"[결과] 수집된 메뉴 아이템 총 {len(all_order_items)}개")

    except Exception as e:
        logging.error(f"에러 발생: {e}")
        logging.exception("실행 실패")
        raise

    finally:
        driver.quit()
        logging.info("WebDriver 종료")

    # 5) 구글 시트
    try:
        client = get_gspread_client_from_b64(service_account_json_b64)
        doc = open_google_sheet_with_retry(client, "청라 일일/월말 정산서")
        mugeung_sheet = doc.worksheet("청라")

        # 재고
        item_cell_map = {
            '백골뱅이숙회': 'G45',
            '얼큰소국밥': 'R38',
            '낙지비빔밥': 'AH38',
            '낙지볶음': 'AH40',
            '낙지파전': 'AH39',
            '우삼겹김치전': 'R39',
            '두부김치제육': 'R40',
            '육회비빔밥': 'G42',
            '숙주갈비탕': 'G38',
            '갈비찜덮밥': 'G39',
            '육전': 'R44',
            '육회': 'G43',
            '육사시미': 'G44',
            '갈비수육': 'G40',
            '소갈비찜': 'G41',
            '코카콜라 355ml': 'AH42',
            '스프라이트 355ml': 'AH43',
            '토닉워터 300ml': 'AH44',
            '제로콜라 355ml': 'AH41',
            '만월 360ml': 'AS39',
            '문배술25 375ml': 'AS40',
            '배도가 로아 화이트 350ml': 'AS43',
            '황금보리 375ml': 'AS38',
            '사곡양조 왕율주 360ml': 'AS41',
            '왕주 375ml': 'AS42',
            '청하 300ml': 'BD38',
            '참이슬 후레쉬 360ml': 'BD39',
            '처음처럼 360ml': 'BD40',
            '새로 360ml': 'BD42',
            '진로이즈백 360ml': 'BD41',
            '카스 500ml': 'BD43',
            '테라 500ml': 'BD44',
            '캘리 500ml': 'BD45',
            '소성주 750ml': 'AS45'
        }

        item_quantity_map = Counter()
        for item_name, qty_text in all_order_items:
            match = re.fullmatch(r"\s*(\d+)\s*개?\s*", qty_text)
            if not match or int(match.group(1)) <= 0:
                raise ValueError(f"수량 확인 실패: {item_name} / {qty_text}")
            item_quantity_map[item_name.strip()] += int(match.group(1))

        logging.info(f"[집계] 총 판매 수량: {sum(item_quantity_map.values())}개")
        for name, qty in item_quantity_map.items():
            logging.info(f"[집계] {name}: {qty}개")

        if today_revenue > 0 and not item_quantity_map:
            raise RuntimeError("매출은 있으나 주문 데이터가 없습니다.")
        update_sheets(doc, mugeung_sheet, today_revenue, item_cell_map, item_quantity_map)

    except Exception as e:
        logging.error(f"구글 시트 연동 에러: {e}")
        logging.exception("실행 실패")
        raise

if __name__ == "__main__":
    main()
