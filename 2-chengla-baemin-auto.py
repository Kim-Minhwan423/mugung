import os
import re
import time
import uuid
import sys
import base64
import json
import datetime
import logging
import traceback

# Selenium
from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException
)
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# WebDriver Manager
from webdriver_manager.chrome import ChromeDriverManager

# Google Sheets
import gspread
from gspread_formatting import CellFormat, NumberFormat, format_cell_range
from oauth2client.service_account import ServiceAccountCredentials


###############################################################################
# 환경설정 및 상수
###############################################################################
ITEM_TO_CELL = {
    '백골뱅이숙회': 'E45',
    '얼큰소국밥': 'P38',
    '낙지비빔밥': 'AE38',
    '낙지볶음': 'AE40',
    '낙지파전': 'AE39',
    '우삼겹김치전': 'P39',
    '두부김치제육': 'P40',
    '육회비빔밥': 'E42',
    '숙주갈비탕': 'E38',
    '갈비찜덮밥': 'E39',
    '육전': 'P44',
    '육회': 'E43',
    '육사시미': 'E44',
    '갈비수육': 'E40',
    '소갈비찜': 'E41',
    '소불고기': 'P42',
    '코카콜라': 'AE42',
    '스프라이트': 'AE43',
    '토닉워터': 'AE44',
    '제로콜라': 'AE41',
    '만월': 'AR39',
    '문배술25': 'AR40',
    '로아 화이트': 'AR43',
    '황금보리': 'AR38',
    '왕율주': 'AR41',
    '왕주': 'AR42',
    '청하': 'BC38',
    '참이슬 후레쉬': 'BC39',
    '처음처럼': 'BC40',
    '새로': 'BC42',
    '진로이즈백': 'BC41',
    '카스': 'BC43',
    '테라': 'BC44',
    '켈리': 'BC45',
    '소성주막걸리': 'AR45'
}


###############################################################################
# 로깅 설정
###############################################################################
def setup_logging(log_filename='script.log'):
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    
    # Stream Handler (콘솔)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(logging.INFO)
    stream_formatter = logging.Formatter('%(message)s')
    stream_handler.setFormatter(stream_formatter)
    logger.addHandler(stream_handler)
    
    # File Handler (파일)
    file_handler = logging.FileHandler(log_filename, encoding='utf-8')
    file_handler.setLevel(logging.INFO)
    file_formatter = logging.Formatter('%(message)s')
    file_handler.setFormatter(file_formatter)
    logger.addHandler(file_handler)

# ======================================
# 안전 클릭 함수
# ======================================
def safe_click(driver, element):
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
    time.sleep(0.2)
    driver.execute_script("arguments[0].click();", element)

# ======================================
# 팝업 자동 닫기
# ======================================
def close_popup_if_exists(driver):
    try:
        backdrop = driver.find_element(By.CSS_SELECTOR, 'Dialog_b_c9kn_3pnjmu3')
        safe_click(driver, backdrop)
        time.sleep(100)
        logging.info("팝업 닫기 성공")
    except NoSuchElementException:
        logging.info("팝업 없음")
    
def wait_and_click(driver, by, value, timeout=10):
    """
    element click intercepted 문제 해결용
    """
    try:
        # element가 클릭 가능할 때까지 기다림
        element = WebDriverWait(driver, timeout).until(
            EC.element_to_be_clickable((by, value))
        )
        # 혹시 backdrop이 덮여 있으면 사라질 때까지 대기
        WebDriverWait(driver, timeout).until_not(
            EC.presence_of_element_located((By.CSS_SELECTOR, "div[data-testid='backdrop']"))
        )
        element.click()
        return True
    except Exception as e:
        logging.warning(f"[wait_and_click] 일반 클릭 실패, 자바스크립트 클릭 시도: {e}")
        try:
            element = driver.find_element(by, value)
            driver.execute_script("arguments[0].click();", element)
            return True
        except Exception as e2:
            logging.error(f"[wait_and_click] 자바스크립트 클릭도 실패: {e2}")
            return False




###############################################################################
# 환경 변수 & 설정값 불러오기
###############################################################################
def get_environment_variables():
    """
    필수 환경 변수:
        - CHENGLA_BAEMIN_ID (배민 아이디)
        - CHENGLA_BAEMIN_PW (배민 비밀번호)
        - SERVICE_ACCOUNT_JSON_BASE64 (Base64 인코딩된 Google Service Account JSON)
    """
    baemin_id = os.getenv("CHENGLA_BAEMIN_ID")
    baemin_pw = os.getenv("CHENGLA_BAEMIN_PW")
    service_account_json_b64 = os.getenv("SERVICE_ACCOUNT_JSON_BASE64")

    if not baemin_id or not baemin_pw:
        raise ValueError("CHENGLA_BAEMIN_ID 혹은 CHENGLA_BAEMIN_PW 환경변수가 설정되지 않았습니다.")
    if not service_account_json_b64:
        raise ValueError("SERVICE_ACCOUNT_JSON_BASE64 환경변수가 설정되지 않았습니다.")

    return baemin_id, baemin_pw, service_account_json_b64


###############################################################################
# Selenium WebDriver 관리 클래스
###############################################################################
class SeleniumDriverManager:
    def __init__(self, headless=True, user_agent=None):
        self.headless = headless
        self.user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
            " AppleWebKit/537.36 (KHTML, like Gecko)"
            " Chrome/132.0.6834.110 Safari/537.36"
        )
        self.driver = None
    
    def __enter__(self):
        options = webdriver.ChromeOptions()
        
        # 헤드리스 모드
        if self.headless:
            options.add_argument("--headless=new")
        
        # 안정성 옵션
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument("--window-size=1180,980")
        options.add_argument(f"user-agent={self.user_agent}")
        options.add_argument("--disable-extensions")
        options.add_argument("--disable-infobars")
        
        # 예시: user-data-dir (원한다면 사용)
        # unique_dir = f"/tmp/chrome-user-data-{uuid.uuid4()}"
        # options.add_argument(f"--user-data-dir={unique_dir}")

        try:
            self.driver = webdriver.Chrome(
                service=Service(ChromeDriverManager().install()),
                options=options
            )
            logging.info("WebDriver 초기화 성공")
        except WebDriverException as e:
            logging.error("WebDriver 초기화 실패")
            raise e
        
        return self.driver
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.driver:
            self.driver.quit()
            logging.info("WebDriver 종료")


###############################################################################
# Google Sheets 관리 클래스
###############################################################################
class GoogleSheetsManager:
    def __init__(self, service_account_json_b64):
        """
        :param service_account_json_b64: Base64로 인코딩된 Google Service Account JSON
        """
        self.service_account_json_b64 = service_account_json_b64
        self.client = None
        self.spreadsheet = None
    
    def authenticate(self):
        scopes = [
            "https://spreadsheets.google.com/feeds",
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
        try:
            # base64 디코딩
            raw_json = base64.b64decode(self.service_account_json_b64).decode('utf-8')
            creds_dict = json.loads(raw_json)

            creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scopes)
            self.client = gspread.authorize(creds)
            logging.info("Google Sheets API 인증 성공")
        except Exception as e:
            logging.error("Google Sheets API 인증 실패")
            raise e
    
    def open_spreadsheet(self, spreadsheet_name):
        if not self.client:
            raise RuntimeError("Google API 인증이 선행되어야 합니다.")
        try:
            self.spreadsheet = self.client.open(spreadsheet_name)
            logging.info(f"스프레드시트 '{spreadsheet_name}' 열기 성공")
        except Exception as e:
            logging.error(f"스프레드시트 '{spreadsheet_name}' 열기 실패")
            raise e
    
    def get_worksheet(self, sheet_name):
        if not self.spreadsheet:
            raise RuntimeError("스프레드시트를 먼저 열어야 합니다.")
        return self.spreadsheet.worksheet(sheet_name)
    
    def update_cell_value(self, worksheet, cell, value):
        try:
            worksheet.update(cell, [[value]])
            logging.info(f"{cell} 셀에 값 '{value}' 업데이트 완료")
        except Exception as e:
            logging.error(f"{cell} 셀 업데이트 실패: {e}")
            raise e
    
    def batch_clear(self, worksheet, ranges):
        try:
            worksheet.batch_clear(ranges)
            logging.info(f"다음 범위를 Clear 완료: {ranges}")
        except Exception as e:
            logging.error(f"범위 Clear 실패: {e}")
            raise e
    
    def batch_update(self, worksheet, data_list):
        try:
            worksheet.batch_update(data_list)
            logging.info("배치 업데이트 완료")
        except Exception as e:
            logging.error(f"배치 업데이트 실패: {e}")
            raise e
    
    def format_cells_number(self, worksheet, cell_range):
        try:
            fmt = CellFormat(
                numberFormat=NumberFormat(type='NUMBER', pattern='#,##0')
            )
            format_cell_range(worksheet, cell_range, fmt)
            logging.info(f"{cell_range} 범위에 숫자 형식 적용")
        except Exception as e:
            logging.error(f"셀 형식 지정 실패: {e}")
            raise e


###############################################################################
# 기능별 함수 (배민 사이트 크롤링)
###############################################################################
def login_and_close_popup(driver, wait, username, password):
    """
    배민 로그인 안정화 버전.

    핵심:
    1. 로그인 입력창은 고정된 전체 XPath/CSS 대신 비교적 안정적인 속성을 우선 사용.
    2. reCAPTCHA는 항상 존재한다고 가정하지 않음.
    3. reCAPTCHA가 iframe 안에 있거나 동적으로 생성되는 경우를 고려.
    4. 자동으로 CAPTCHA를 우회하지 않고, 표시되면 사용자가 직접 확인할 시간을 제공.
    5. 로그인 버튼은 존재/클릭 가능 상태를 기다린 후 클릭.
    6. 로그인 성공 여부를 URL 또는 로그인 화면 소멸로 확인.
    """

    driver.get("https://self.baemin.com/")
    logging.info("배민 페이지 접속 시도")

    # ------------------------------------------------------------------
    # 1. 로그인 화면 대기
    # ------------------------------------------------------------------
    login_page_selector = "div.style__LoginWrap-sc-145yrm0-0.hKiYRl"

    try:
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, login_page_selector))
        )
    except TimeoutException:
        logging.warning("기존 로그인 컨테이너를 찾지 못했습니다. 입력창을 직접 탐색합니다.")

    # ------------------------------------------------------------------
    # 2. 아이디 입력창 탐색
    # ------------------------------------------------------------------
    username_selectors = [
        "input[type='text']",
        "input[name='id']",
        "input[name='username']",
        "input[autocomplete='username']",
    ]

    username_element = None

    for selector in username_selectors:
        try:
            elements = WebDriverWait(driver, 5).until(
                EC.presence_of_all_elements_located((By.CSS_SELECTOR, selector))
            )

            for element in elements:
                if element.is_displayed() and element.is_enabled():
                    username_element = element
                    break

            if username_element:
                break

        except TimeoutException:
            continue

    if username_element is None:
        raise RuntimeError("배민 로그인 아이디 입력창을 찾지 못했습니다.")

    username_element.clear()
    username_element.send_keys(username)
    logging.info("아이디 입력 완료")

    # ------------------------------------------------------------------
    # 3. 비밀번호 입력창 탐색
    # ------------------------------------------------------------------
    password_selectors = [
        "input[type='password']",
        "input[name='password']",
        "input[autocomplete='current-password']",
    ]

    password_element = None

    for selector in password_selectors:
        try:
            elements = WebDriverWait(driver, 5).until(
                EC.presence_of_all_elements_located((By.CSS_SELECTOR, selector))
            )

            for element in elements:
                if element.is_displayed() and element.is_enabled():
                    password_element = element
                    break

            if password_element:
                break

        except TimeoutException:
            continue

    if password_element is None:
        raise RuntimeError("배민 로그인 비밀번호 입력창을 찾지 못했습니다.")

    password_element.clear()
    password_element.send_keys(password)
    logging.info("비밀번호 입력 완료")

    time.sleep(5)

    # ------------------------------------------------------------------
    # 5. 로그인 버튼 탐색
    # ------------------------------------------------------------------
    login_button_selectors = [
        "form button[type='submit']",
        "form button",
        "button[type='submit']",
    ]

    login_button = None

    for selector in login_button_selectors:
        try:
            elements = WebDriverWait(driver, 5).until(
                EC.presence_of_all_elements_located((By.CSS_SELECTOR, selector))
            )

            for element in elements:
                if element.is_displayed() and element.is_enabled():
                    login_button = element
                    break

            if login_button:
                break

        except TimeoutException:
            continue

    if login_button is None:
        raise RuntimeError("배민 로그인 버튼을 찾지 못했습니다.")

    # 일반 클릭 → 실패하면 JS 클릭
    try:
        WebDriverWait(driver, 10).until(
            lambda d: login_button.is_displayed() and login_button.is_enabled()
        )
        login_button.click()
    except Exception as e:
        logging.warning(f"로그인 버튼 일반 클릭 실패 → JS 클릭 시도: {e}")
        driver.execute_script("arguments[0].click();", login_button)

    logging.info("로그인 버튼 클릭")

    # ------------------------------------------------------------------
    # 6. 로그인 결과 대기
    # ------------------------------------------------------------------
    time.sleep(2)

    try:
        WebDriverWait(driver, 15).until(
            lambda d: (
                "self.baemin.com" in d.current_url
                and not d.find_elements(
                    By.CSS_SELECTOR,
                    "input[type='password']"
                )
            )
            or "/login" not in d.current_url.lower()
        )
        logging.info("로그인 화면 종료 확인")
    except TimeoutException:
        logging.warning(
            f"로그인 결과 확인 시간 초과. 현재 URL: {driver.current_url}"
        )

    # ------------------------------------------------------------------
    # 7. 로그인 후 팝업 닫기
    # ------------------------------------------------------------------
    popup_close_selectors = [
        (
            "div[id^=':r']:has(> div.Container_c_qx9u_1utdzds5.OverlayHeader_b_r4ax_5xyph30.c_qx9u_13c33de0) "
            "div.OverlayHeader_b_r4ax_5xyph31.c_qx9u_13c33de0.c_qx9u_13ysz3p2.c_qx9u_13ysz3p0 > div:nth-child(1) > button"
        )
    ]

    for popup_selector in popup_close_selectors:
        try:
            close_btn = WebDriverWait(driver, 5).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, popup_selector)
                )
            )
            close_btn.click()
            logging.info("팝업 닫기 성공")
        except TimeoutException:
            logging.info("팝업이 없거나 이미 닫힘")
        except Exception as e:
            logging.warning(f"팝업 닫기 실패: {e}")

def navigate_to_order_history(driver, wait):
    """
    배민 메뉴 → 주문내역 이동

    핵심:
    1. 남아 있는 backdrop 강제 제거
    2. 반드시 실제 <button aria-label="메뉴">를 찾음
    3. 동적 React ID(#:r3c:) 사용하지 않음
    """

    # =========================================================
    # 1. 남아 있는 backdrop 처리
    # =========================================================
    logging.info("배민 화면의 팝업 backdrop 확인 중...")

    try:
        backdrops = driver.find_elements(
            By.CSS_SELECTOR,
            "div[data-testid='backdrop']"
        )

        if backdrops:
            logging.info(f"backdrop {len(backdrops)}개 발견 → 강제 제거 시도")

            driver.execute_script("""
                document.querySelectorAll(
                    "div[data-testid='backdrop']"
                ).forEach(function(el) {
                    el.remove();
                });
            """)

            time.sleep(0.5)

            logging.info("backdrop 강제 제거 완료")
        else:
            logging.info("backdrop 없음")

    except Exception as e:
        logging.info(f"backdrop 처리 중 예외: {e}")

    # =========================================================
    # 2. 메뉴 버튼 찾기
    # =========================================================
    logging.info("메뉴 버튼 찾는 중...")

    menu_button = None

    try:
        # 반드시 BUTTON 태그를 찾는다.
        menu_button = WebDriverWait(driver, 15).until(
            EC.presence_of_element_located(
                (
                    By.CSS_SELECTOR,
                    "button[aria-label='메뉴']"
                )
            )
        )

        logging.info(
            f"메뉴 버튼 발견: tag={menu_button.tag_name}"
        )

    except Exception as e:
        logging.error(f"메뉴 버튼을 찾지 못했습니다: {e}")
        raise

    # =========================================================
    # 3. 실제 <button>인지 확인
    # =========================================================
    if menu_button.tag_name.lower() != "button":
        logging.error(
            f"잘못된 요소를 찾았습니다: {menu_button.tag_name}"
        )
        raise Exception("메뉴 버튼이 아닌 요소를 찾았습니다.")

    # =========================================================
    # 4. 화면 중앙으로 이동
    # =========================================================
    driver.execute_script("""
        arguments[0].scrollIntoView({
            block: 'center',
            inline: 'center'
        });
    """, menu_button)

    time.sleep(0.5)

    # =========================================================
    # 5. backdrop이 다시 생겼는지 확인
    # =========================================================
    try:
        remaining_backdrops = driver.find_elements(
            By.CSS_SELECTOR,
            "div[data-testid='backdrop']"
        )

        if remaining_backdrops:
            logging.info("backdrop이 다시 존재함 → 한 번 더 제거")

            driver.execute_script("""
                document.querySelectorAll(
                    "div[data-testid='backdrop']"
                ).forEach(function(el) {
                    el.remove();
                });
            """)

            time.sleep(0.3)

    except Exception:
        pass

    # =========================================================
    # 6. 메뉴 버튼 클릭
    # =========================================================
    try:
        menu_button.click()
        logging.info("메뉴 버튼 클릭 성공")

    except Exception as e:
        logging.info(
            f"메뉴 버튼 일반 클릭 실패 → JavaScript 버튼 클릭 시도: {e}"
        )

        try:
            driver.execute_script("""
                arguments[0].dispatchEvent(
                    new MouseEvent('click', {
                        bubbles: true,
                        cancelable: true,
                        view: window
                    })
                );
            """, menu_button)

            logging.info("메뉴 버튼 JavaScript 클릭 성공")

        except Exception as e2:
            logging.error(
                f"메뉴 버튼 클릭 실패: {e2}"
            )
            raise

    time.sleep(1)

    # =========================================================
    # 7. 주문내역 메뉴 찾기
    # =========================================================
    logging.info("주문내역 메뉴 찾는 중...")

    order_history_selector = (
        "#root > div.Frame.medium > div.frame-container.lnb-open "
        "> div.frame-aside > div > nav "
        "> div.LNBList-module__UEvk.LNB-module__wVTl "
        "> div.Container_c_qx9u_1utdzds5 "
        "> a:nth-child(25) > button"
    )

    try:
        order_history_button = WebDriverWait(
            driver, 15
        ).until(
            EC.presence_of_element_located(
                (
                    By.CSS_SELECTOR,
                    order_history_selector
                )
            )
        )

        logging.info("주문내역 메뉴 발견")

    except Exception as e:
        logging.error(
            f"주문내역 메뉴를 찾지 못했습니다: {e}"
        )
        raise

    # =========================================================
    # 8. 주문내역 버튼으로 이동
    # =========================================================
    driver.execute_script("""
        arguments[0].scrollIntoView({
            block: 'center',
            inline: 'center'
        });
    """, order_history_button)

    time.sleep(0.3)

    try:
        order_history_button.click()
        logging.info("주문내역 메뉴 클릭 성공")

    except Exception as e:
        logging.info(
            f"주문내역 일반 클릭 실패 → JavaScript 클릭 시도: {e}"
        )

        driver.execute_script("""
            arguments[0].dispatchEvent(
                new MouseEvent('click', {
                    bubbles: true,
                    cancelable: true,
                    view: window
                })
            );
        """, order_history_button)

        logging.info("주문내역 JavaScript 클릭 성공")

    # =========================================================
    # 9. 주문내역 페이지 진입 확인
    # =========================================================
    

def set_daily_filter(driver, wait):
    logging.info("날짜 필터 설정 시작")

    try:
        # =====================================================
        # 1. 날짜 필터 버튼 클릭
        # =====================================================
        filter_button_selector = (
            "#root > div.Frame.medium > div.frame-container "
            "> div.frame-body > div "
            "> div.FilterContainer-module__LdZF "
            "> button.FilterContainer-module__ve-e."
            "FilterContainer-module__uUIp"
        )

        filter_button = wait.until(
            EC.element_to_be_clickable(
                (By.CSS_SELECTOR, filter_button_selector)
            )
        )

        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});",
            filter_button
        )

        time.sleep(0.3)
        driver.execute_script(
            "arguments[0].click();",
            filter_button
        )

        logging.info("날짜 필터 버튼 클릭 완료")

        # =====================================================
        # 2. '일・주' 라디오 버튼 찾기
        # 제공된 HTML의 name, value 속성 사용
        # 동적 ID는 사용하지 않음
        # =====================================================
        daily_filter_selector = (
            'input[type="radio"]'
            '[name="DateFilterType"]'
            '[value="dailyWeekly"]'
        )

        daily_filter = wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, daily_filter_selector)
            )
        )

        logging.info("'일・주' 라디오 버튼 발견")

        # =====================================================
        # 3. 라디오 버튼과 연결된 label 클릭
        # =====================================================
        daily_label = daily_filter.find_element(
            By.XPATH,
            "./following-sibling::label"
        )

        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});",
            daily_label
        )

        time.sleep(0.3)

        driver.execute_script(
            "arguments[0].click();",
            daily_label
        )

        time.sleep(0.5)

        # =====================================================
        # 4. 실제 선택 여부 확인
        # =====================================================
        def is_daily_selected(driver):
            try:
                radio = driver.find_element(
                    By.CSS_SELECTOR,
                    daily_filter_selector
                )

                parent = radio.find_element(
                    By.XPATH,
                    "./parent::div"
                )

                return (
                    radio.is_selected()
                    or parent.get_attribute("data-checked") == "true"
                )

            except Exception:
                return False

        WebDriverWait(driver, 5).until(is_daily_selected)

        logging.info("'일・주' 라디오 버튼 선택 확인 완료")

        # =====================================================
        # 5. 적용 버튼 클릭
        # =====================================================
        apply_button = wait.until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    '//button[normalize-space(.)="적용"]'
                )
            )
        )

        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});",
            apply_button
        )

        time.sleep(0.3)

        driver.execute_script(
            "arguments[0].click();",
            apply_button
        )

        # 필터 적용 후 화면 갱신 대기
        time.sleep(1)

        logging.info("날짜 필터 '일・주' 적용 완료")

    except Exception as e:
        logging.error(
            f"[set_daily_filter] 날짜 필터 적용 실패: "
            f"{type(e).__name__}: {e}"
        )
        raise

                
                

def extract_order_summary(driver, wait):
    """
    주문내역 상단의 총 결제금액을 추출합니다.
    부모 div 구조가 달라져도 TotalSummary 클래스 기준으로 탐색합니다.
    """

    selectors = [
        "span.TotalSummary-module__VGm6 > b",
        "[class*='TotalSummary-module'] span[class*='VGm6'] > b",
        "[class*='TotalSummary-module'] b"
    ]

    last_err = None

    for css in selectors:
        try:
            elements = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, css)
                )
            )

            for element in elements:
                if not element.is_displayed():
                    continue

                text = element.text.strip()

                if text and any(char.isdigit() for char in text):
                    logging.info(
                        f"주문 요약 데이터 추출 성공: {text}"
                    )
                    return text

        except Exception as e:
            last_err = e
            continue

    raise RuntimeError(
        f"주문 요약 영역 탐색 실패. 마지막 오류: {last_err}"
    )

# ==============================
# 주문 상세 메뉴/수량 추출
# ==============================
def extract_sales_details(driver, wait):
    import re
    import time
    import logging
    from selenium.webdriver.common.by import By
    from selenium.common.exceptions import (
        NoSuchElementException,
        StaleElementReferenceException,
        TimeoutException
    )

    sales_data = {}

    # ============================================================
    # 기존 메뉴명에서 "(1,000원)" 같은 가격 부분 제거
    # ============================================================
    price_tail_re = re.compile(r"\s*\([^)]*원\)\s*")

    def normalize_text(text):
        return re.sub(r"\s+", " ", text).strip()

    # ============================================================
    # 기존 메뉴 수량 추출
    # ============================================================
    def extract_qty(text):
        if not text:
            return 0

        text = normalize_text(text)

        match = re.search(r"\d+", text)

        if match:
            try:
                return int(match.group())
            except Exception:
                return 0

        return 0

    # ============================================================
    # 음료로 인정할 메뉴
    # ============================================================
    drink_names = {
        "스프라이트",
        "코카콜라",
        "제로콜라",
    }

    # ============================================================
    # 페이지/주문 상세의 시작 tr
    # 기존 코드 유지
    # ============================================================
    detail_tr = 2

    fail_count = 0

    # ============================================================
    # 페이지 반복
    # ============================================================
    while True:

        # --------------------------------------------------------
        # 주문 10개씩 처리
        # --------------------------------------------------------
        for order_no in range(1, 11):

            # ====================================================
            # 첫 번째 주문 이후에는 다음 주문 펼치기
            # ====================================================
            if order_no > 1:

                toggle_tr = detail_tr - 1

                toggle_xpath = (
                    f'//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/'
                    f'table/tbody/tr[{toggle_tr}]/td[1]/div'
                )     

                try:
                    toggle_element = wait.until(
                        lambda d: d.find_element(
                            By.XPATH,
                            toggle_xpath
                        )
                    )

                    driver.execute_script(
                        "arguments[0].scrollIntoView({block: 'center'});",
                        toggle_element
                    )

                    time.sleep(0.2)

                    toggle_element.click()

                    time.sleep(0.5)

                    fail_count = 0

                except (
                    NoSuchElementException,
                    StaleElementReferenceException,
                    TimeoutException,
                    Exception
                ) as e:

                    fail_count += 1

                    logging.warning(
                        f"{order_no}번째 펼치기 실패 "
                        f"(연속 {fail_count})"
                    )

                    if fail_count >= 2:
                        logging.warning(
                            "연속 2회 실패 → 전체 크롤링 종료"
                        )
                        return sales_data

                    detail_tr += 2
                    continue

            # ====================================================
            # 메뉴 1개 주문의 메뉴들을 읽음
            #
            # 기존 구조:
            #
            # div[1] = 메뉴
            # div[2] = 해당 메뉴에 선택된 음료들
            #
            # 예:
            #
            # div[1]/span[1]/div/span[1]
            #     → 메뉴명
            #
            # div[1]/span[1]/div/span[2]
            #     → 메뉴 수량
            #
            # div[2]/li[1]~li[8]
            #     → 선택 음료
            # ====================================================

            for i in range(1, 26, 3):

                # =================================================
                # 메뉴명 XPath
                # =================================================
                menu_name_xpath = (
                    f'//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/'
                    f'table/tbody/tr[{detail_tr}]/td/div/div/section[1]/div[3]/'
                    f'div[{i}]/span[1]/div/span[1]'
                )
                
                # =================================================
                # 메뉴 수량 XPath
                # =================================================
                qty_xpath = (
                    f'//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/'
                    f'table/tbody/tr[{detail_tr}]/td/div/div/section[1]/div[3]/'
                    f'div[{i}]/span[1]/div/span[2]'
                )

                # =================================================
                # 메뉴명 읽기
                # =================================================
                try:
                    menu_element = driver.find_element(
                        By.XPATH,
                        menu_name_xpath
                    )

                    raw_name = menu_element.text

                except (
                    NoSuchElementException,
                    StaleElementReferenceException
                ):
                    continue

                if not raw_name:
                    continue

                # =================================================
                # 메뉴명 정리
                # =================================================
                item_name = normalize_text(
                    price_tail_re.sub("", raw_name)
                )

                # =================================================
                # 메뉴 수량 읽기
                # =================================================
                try:
                    qty_element = driver.find_element(
                        By.XPATH,
                        qty_xpath
                    )

                    raw_qty = qty_element.text

                except (
                    NoSuchElementException,
                    StaleElementReferenceException
                ):
                    raw_qty = ""

                qty = extract_qty(raw_qty)

                if qty == 0:
                    continue

                # =================================================
                # ★ 기존 메뉴 집계 로직
                #
                # 이 부분은 기존과 동일하게 유지
                # =================================================
                if item_name in ITEM_TO_CELL:

                    cell = ITEM_TO_CELL[item_name]

                    sales_data[cell] = (
                        sales_data.get(cell, 0) + qty
                    )

                    logging.info(
                        f"[집계] {item_name} → {cell} +{qty}"
                    )

                # =================================================
                # ★★★ 추가된 음료 집계 ★★★
                #
                # 메뉴의 div[2] 안에 있는
                # li[1] ~ li[8]을 하나씩 확인
                #
                # 예:
                #
                # div[2]/li[1]
                # div[2]/li[2]
                # ...
                # div[2]/li[8]
                #
                # 각각의 음료명:
                #
                # /div/span/div/span[2]/div/span[1]
                # =================================================

                for li_no in range(1, 9):

                    drink_xpath = (
                        f'//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/'
                        f'table/tbody/tr[{detail_tr}]/td/div/div/section[1]/div[3]/'
                        f'div[{i + 1}]/li[{li_no}]/div/span/div/span[2]/div/span[1]'
                    )

                    try:
                        drink_element = driver.find_element(
                            By.XPATH,
                            drink_xpath
                        )

                        raw_drink_name = drink_element.text

                    except (
                        NoSuchElementException,
                        StaleElementReferenceException
                    ):
                        # 해당 li가 없으면 다음 li 확인
                        continue

                    if not raw_drink_name:
                        continue

                    drink_name = normalize_text(
                        raw_drink_name
                    )

                    # =================================================
                    # 스프라이트 / 코카콜라 / 제로콜라만 집계
                    # =================================================
                    if drink_name not in drink_names:
                        continue

                    # =================================================
                    # 음료도 기존 ITEM_TO_CELL을 그대로 사용
                    # =================================================
                    if drink_name in ITEM_TO_CELL:

                        drink_cell = ITEM_TO_CELL[drink_name]

                        # li 하나 = 음료 1개
                        sales_data[drink_cell] = (
                            sales_data.get(drink_cell, 0) + 1
                        )

                        logging.info(
                            f"[음료 추가집계] "
                            f"{item_name} → li[{li_no}] → "
                            f"{drink_name} → "
                            f"{drink_cell} +1"
                        )

                    else:

                        logging.warning(
                            f"[음료 셀 미등록] "
                            f"{drink_name} "
                            f"(메뉴: {item_name}, li[{li_no}])"
                        )

            # ====================================================
            # 다음 주문 상세 tr
            # 기존 구조 유지

                # =================================================
                # 메뉴 수량 읽기
                # =================================================
                try:
                    qty_element = driver.find_element(
                        By.XPATH,
                        qty_xpath
                    )

                    raw_qty = qty_element.text

                except (
                    NoSuchElementException,
                    StaleElementReferenceException
                ):
                    raw_qty = ""

                qty = extract_qty(raw_qty)

                if qty == 0:
                    continue

                # =================================================
                # ★ 기존 메뉴 집계 로직
                #
                # 이 부분은 기존과 동일하게 유지
                # =================================================
                if item_name in ITEM_TO_CELL:

                    cell = ITEM_TO_CELL[item_name]

                    sales_data[cell] = (
                        sales_data.get(cell, 0) + qty
                    )

                    logging.info(
                        f"[집계] {item_name} → {cell} +{qty}"
                    )

                # =================================================
                # ★★★ 추가된 음료 집계 ★★★
                #
                # 메뉴의 div[2] 안에 있는
                # li[1] ~ li[8]을 하나씩 확인
                #
                # 예:
                #
                # div[2]/li[1]
                # div[2]/li[2]
                # ...
                # div[2]/li[8]
                #
                # 각각의 음료명:
                #
                # /div/span/div/span[2]/div/span[1]
                # =================================================

                for li_no in range(1, 9):

                    drink_xpath = (
                        f'//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/'
                        f'table/tbody/tr[{detail_tr}]/td/div/div/section[1]/div[3]/'
                        f'div[{i + 1}]/li[{li_no}]/div/span/div/span[2]/div/span[1]'
                    )

                    try:
                        drink_element = driver.find_element(
                            By.XPATH,
                            drink_xpath
                        )

                        raw_drink_name = drink_element.text

                    except (
                        NoSuchElementException,
                        StaleElementReferenceException
                    ):
                        # 해당 li가 없으면 다음 li 확인
                        continue

                    if not raw_drink_name:
                        continue

                    drink_name = normalize_text(
                        raw_drink_name
                    )

                    # =================================================
                    # 스프라이트 / 코카콜라 / 제로콜라만 집계
                    # =================================================
                    if drink_name not in drink_names:
                        continue

                    # =================================================
                    # 음료도 기존 ITEM_TO_CELL을 그대로 사용
                    # =================================================
                    if drink_name in ITEM_TO_CELL:

                        drink_cell = ITEM_TO_CELL[drink_name]

                        # li 하나 = 음료 1개
                        sales_data[drink_cell] = (
                            sales_data.get(drink_cell, 0) + 1
                        )

                        logging.info(
                            f"[음료 추가집계] "
                            f"{item_name} → li[{li_no}] → "
                            f"{drink_name} → "
                            f"{drink_cell} +1"
                        )

                    else:

                        logging.warning(
                            f"[음료 셀 미등록] "
                            f"{drink_name} "
                            f"(메뉴: {item_name}, li[{li_no}])"
                        )

            # ====================================================
            # 다음 주문 상세 tr
            # 기존 구조 유지
            # ====================================================
            detail_tr += 2

        # ========================================================
        # 다음 페이지 버튼
        # ========================================================
        next_button_selector = (
            '#root > div.Frame.medium > div.frame-container > '
            'div.frame-body > div > div.Flex_c_qx9u_bbdidai.'
            'Flex_c_qx9u_bbdidak.Contents-module__D_9P > '
            'div > div:nth-child(3) > span > button'
        )

        try:
            # 현재 페이지 첫 주문 내용 저장
            first_row = driver.find_element(
                By.XPATH,
                '//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/table/tbody/tr[2]'
            )

            old_page_text = first_row.text

            # 다음 페이지 버튼 찾기
            next_button = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, next_button_selector)
                )
            )

            # 마지막 페이지 확인
            button_class = next_button.get_attribute("class") or ""
            disabled = (
                next_button.get_attribute("disabled") is not None
                or next_button.get_attribute("aria-disabled") == "true"
                or "disabled" in button_class.lower()
            )

            if disabled:
                logging.info("마지막 페이지 도달 → 크롤링 종료")
                break

            # 클릭
            driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});",
                next_button
            )

            WebDriverWait(driver, 5).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, next_button_selector)
                )
            )

            next_button.click()

            logging.info("다음 페이지 버튼 클릭")

            # 실제 페이지 데이터 변경 대기
            WebDriverWait(driver, 10).until(
                lambda d: (
                    d.find_element(
                        By.XPATH,
                        '//*[@id="root"]/div[1]/div[3]/div[2]/div/div[4]/div/div/table/tbody/tr[2]'
                    ).text != old_page_text
                )
            )

            # ★ 다음 페이지에서는 주문 행 번호 초기화
            detail_tr = 2

            # 펼치기 실패 횟수 초기화
            fail_count = 0

            logging.info("다음 페이지 로딩 완료 → 주문 추출 재시작")

            time.sleep(0.5)

        except TimeoutException:
            logging.warning(
                "다음 페이지 데이터 변경 없음 → 크롤링 종료"
            )
            break

        except Exception as e:
            logging.error(
                f"페이지 이동 중 오류: {type(e).__name__}: {e}"
            )
            break
    # ============================================================
    # 최종 결과 반환
    # ============================================================
    return sales_data
###############################################################################
# 메인 함수
###############################################################################
def main():
    setup_logging()
    logging.info("=== 스크립트 시작 ===")
    
    # 1) 환경 변수
    baemin_id, baemin_pw, service_account_json_b64 = get_environment_variables()
    
    # 2) Selenium
    with SeleniumDriverManager(headless=True) as driver:
        wait = WebDriverWait(driver, 30)
        try:
            # 로그인 & 팝업
            login_and_close_popup(driver, wait, baemin_id, baemin_pw)
            
            # 주문내역 & 날짜 필터
            navigate_to_order_history(driver, wait)
            set_daily_filter(driver, wait)
            
            # 요약 & 판매량
            order_summary = extract_order_summary(driver, wait)
            sales_details = extract_sales_details(driver, wait)
        except Exception as e:
            logging.error(f"에러 발생: {e}")
            traceback.print_exc()
            return
    
    # 3) Google Sheets 인증 & 열기
    sheets_manager = GoogleSheetsManager(service_account_json_b64)
    sheets_manager.authenticate()
    
    SPREADSHEET_NAME = "청라 일일/월말 정산서"
    MU_GUNG_SHEET_NAME = "청라"
    INVENTORY_SHEET_NAME = "재고"
    
    sheets_manager.open_spreadsheet(SPREADSHEET_NAME)
    mu_gung_sheet = sheets_manager.get_worksheet(MU_GUNG_SHEET_NAME)
    inventory_sheet = sheets_manager.get_worksheet(INVENTORY_SHEET_NAME)
    
    try:
        # 날짜 행에 요약 데이터 기록
        today = datetime.datetime.now()
        day = str(today.day)
        
        date_cells = mu_gung_sheet.range('U3:U33')
        day_values = [cell.value for cell in date_cells]
        
        if day in day_values:
            row_index = day_values.index(day) + 3
            target_cell = f"V{row_index}"
            
            # 빈 문자열 방지
            digits_only = re.sub(r'[^\d]', '', order_summary)
            if not digits_only:
                digits_only = "0"
            
            extracted_num = int(digits_only)
            sheets_manager.update_cell_value(mu_gung_sheet, target_cell, extracted_num)
            sheets_manager.format_cells_number(mu_gung_sheet, 'V3:V33')
        else:
            logging.warning(f"시트에 오늘({day}) 날짜를 찾을 수 없음 (U3:U33 범위)")
        
        # 재고 시트 특정 범위 삭제
        ranges_to_clear = ['E38:E45', 'P38:P45', 'AD38:AD45', 'AP38:AP45', 'BA38:BA45']
        sheets_manager.batch_clear(inventory_sheet, ranges_to_clear)
        
        # 판매 디테일 기록
        if sales_details:
            batch_data = []
            for cell_addr, qty in sales_details.items():
                batch_data.append({'range': cell_addr, 'values': [[qty]]})
            sheets_manager.batch_update(inventory_sheet, batch_data)
        else:
            logging.info("판매 수량 데이터가 없습니다.")
    
    except Exception as e:
        logging.error(f"구글 시트 처리 중 에러: {e}")
        traceback.print_exc()
    
    logging.info("=== 스크립트 종료 ===")


if __name__ == "__main__":
    main()
