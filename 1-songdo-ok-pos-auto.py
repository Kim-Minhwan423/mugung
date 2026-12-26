import os
import base64
import tempfile
import time
import gspread
import traceback
from oauth2client.service_account import ServiceAccountCredentials
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
TIMEOUT = 10

# =====================================================
# 숫자 안전 추출
# =====================================================
def get_int(driver, xpath, default=0):
    try:
        txt = WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located((By.XPATH, xpath))
        ).text.replace(",", "").strip()
        return int(txt) if txt.isdigit() else default
    except:
        return default
# =====================================================
# OKPOS 공지 / 팝업 닫기
# =====================================================
# =====================================================
# OKPOS 모든 팝업 닫기 (안전 버전)
# =====================================================
# =====================================================
# OKPOS 팝업 + 배경 완전 제거
# =====================================================
def close_okpos_popup(driver):
    driver.switch_to.default_content()

    popup_buttons = [
        "body > div:nth-child(3) > div:nth-child(2) > button:nth-child(1)",
        "body > div:nth-child(3) > div:nth-child(2) > button:nth-child(1)"
    ]

    # 버튼은 있으면 무조건 누른다 (여러 번 시도)
    for _ in range(3):
        for sel in popup_buttons:
            try:
                btn = WebDriverWait(driver, TIMEOUT).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, sel))
                )
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(0.3)
                print(f"[INFO] 팝업 닫기 클릭: {sel}")
            except:
                pass

    # ✅ 배경 오버레이가 사라질 때까지 대기
    try:
        WebDriverWait(driver, TIMEOUT).until(
            EC.invisibility_of_element_located(
                (By.CSS_SELECTOR, "[id^='divPopupBackground']")
            )
        )
        print("[INFO] 팝업 배경 제거 완료")
    except:
        print("[WARN] 팝업 배경 대기 타임아웃 (진행)")
# =====================================================
# OKPOS fnSearch 안전 실행 (MainFrm 내부 iframe 대응)
# =====================================================
def okpos_fn_search(driver):
    driver.switch_to.default_content()

    # 1️⃣ MainFrm 진입
    WebDriverWait(driver, TIMEOUT).until(
        EC.frame_to_be_available_and_switch_to_it("MainFrm")
    )
    
    driver.execute_script(
        "arguments[0].click();",
        WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located((By.ID, "myTab1_tabTitle_0"))
        )
    )
    # 2️⃣ 내부 iframe 진입 (fnSearch가 정의된 곳)
    inner_iframe = WebDriverWait(driver, TIMEOUT).until(
        EC.frame_to_be_available_and_switch_to_it(
            (By.CSS_SELECTOR, "iframe[id^='myTab1PageFrm']")
        )
    )

    # 3️⃣ fnSearch 실행 (이제 정의되어 있음)
    driver.execute_script("fnSearch();")
    time.sleep(2)

    print("[INFO] fnSearch 실행 완료 (inner iframe)")

def okpos_fn_search2(driver):
    driver.switch_to.default_content()

    # 1️⃣ MainFrm 진입
    WebDriverWait(driver, TIMEOUT).until(
        EC.frame_to_be_available_and_switch_to_it("MainFrm")
    )
    
    driver.execute_script(
        "arguments[0].click();",
        WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located((By.ID, "myTab1_tabTitle_5"))
        )
    )
    # 2️⃣ 내부 iframe 진입 (fnSearch가 정의된 곳)
    inner_iframe = WebDriverWait(driver, TIMEOUT).until(
        EC.frame_to_be_available_and_switch_to_it(
            (By.CSS_SELECTOR, "iframe[id^='myTab1PageFrm']")
        )
    )

    # 3️⃣ fnSearch 실행 (이제 정의되어 있음)
    driver.execute_script("fnSearch(1);")
    time.sleep(2)

    print("[INFO] fnSearch 실행 완료 (inner iframe)")
# =====================================================
# 일별종합 데이터 추출
# =====================================================
def extract_daily_summary(driver, sheet):
    driver.switch_to.default_content()
    WebDriverWait(driver, TIMEOUT).until(
        EC.frame_to_be_available_and_switch_to_it("MainFrm")
    )
    inner_iframe = WebDriverWait(driver, TIMEOUT).until(
        EC.presence_of_element_located(
            (By.CSS_SELECTOR, "iframe[id^='myTab1PageFrm']")
        )
    )
    driver.switch_to.frame(inner_iframe)
    data_map = {
        "현금": '//*[@id="mySheet1-table"]/tbody/tr[3]/td[2]/div/div[1]/table/tbody/tr[2]/td[21]',
        "현금영수증": '//*[@id="mySheet1-table"]/tbody/tr[3]/td[2]/div/div[1]/table/tbody/tr[2]/td[22]',
        "테이블수": '//*[@id="mySheet1-table"]/tbody/tr[3]/td[2]/div/div[1]/table/tbody/tr[2]/td[9]',
        "총매출": '//*[@id="mySheet1-table"]/tbody/tr[3]/td[2]/div/div[1]/table/tbody/tr[2]/td[4]'
    }

    # 1️⃣ 값 수집
    values = {}
    for k, xp in data_map.items():
        values[k] = get_int(driver, xp)

    total = values["총매출"]
    cash = values["현금"]
    cash_receipt = values["현금영수증"]

    # 2️⃣ 카드매출 계산
    card = max(0, total - cash - cash_receipt)

    # 3️⃣ 시트 반영
    sheet.batch_update([
        {"range": "E3", "values": [[card]]},          # 카드 (계산값)
        {"range": "E5", "values": [[cash]]},          # 현금
        {"range": "E6", "values": [[cash_receipt]]},  # 현금영수증
        {"range": "D33", "values": [[values["테이블수"]]]},
        {"range": "E33", "values": [[total]]},
    ])

    print("[INFO] 일별종합 데이터 업데이트 완료")

# =====================================================
# 재고 처리
# =====================================================
def process_inventory(driver, sheet_inventory):

    code_to_cell = {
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
    special_prices = {
        "000041": 2000, "000042": 2000, "000043": 2000,
        "000044": 3000,
        "000026": 28000, "000027": 28000,
        "000028": 22000,
        "000030": 18000, "000031": 18000
    }

    base = '//*[@id="mySheet1-table"]/tbody/tr[3]/td/div/div[1]/table/tbody'

    # 전체 행 가져오기
    rows = driver.find_elements(By.XPATH, f"{base}/tr")
    
    # =================================================
    # 21~24번째 행 실제 HTML 확인
    # =================================================
    print("========================================")
    print("[DEBUG] 행별 실제 HTML 확인")

    for i in range(19, 25):

        try:
            row_element = driver.find_element(
                By.XPATH, f"{base}/tr[{i}]"
            )

            print(f"\n========== TR[{i}] ==========")

            print(
                "[TEXT]",
                repr(row_element.text)
            )

            print(
                "[CLASS]",
                row_element.get_attribute("class")
            )

            print(
                "[OUTER HTML]",
                row_element.get_attribute("outerHTML")[:10000]
            )

        except Exception as e:
            print(f"[ERROR] TR[{i}]:", e)

    print("========================================")
    # =================================================
    # 셀 합산용
    # =================================================
    cell_qty_map = {
        cell: 0 for cell in set(code_to_cell.values())
    }

    # =================================================
    # 기존 재고 데이터 추출
    # =================================================
    for row in range(2, len(rows) + 1):

        if row == 2:
            code_col = 6
            qty_col = 8
            price_col = 9

        else:
            code_col = 5
            qty_col = 7
            price_col = 8

        try:
            # 코드 추출: .text 대신 textContent 사용
            code_element = driver.find_element(
                By.XPATH,
                f"{base}/tr[{row}]/td[{code_col}]"
            )

            code = "".join(
                code_element.get_attribute("textContent").split()
            )

            if code not in code_to_cell:
                continue

            # 수량 추출
            qty_element = driver.find_element(
                By.XPATH,
                f"{base}/tr[{row}]/td[{qty_col}]"
            )

            qty_text = (
                qty_element.get_attribute("textContent")
                .replace(",", "")
                .strip()
            )

            qty_value = int(qty_text) if qty_text.isdigit() else 0

            # 금액 추출
            price_element = driver.find_element(
                By.XPATH,
                f"{base}/tr[{row}]/td[{price_col}]"
            )

            price_text = (
                price_element.get_attribute("textContent")
                .replace(",", "")
                .strip()
            )

            price_value = int(price_text) if price_text.isdigit() else 0

            if code in special_prices:
                qty = (
                    price_value // special_prices[code]
                    if price_value else 0
                )

            else:
                qty = qty_value

            cell = code_to_cell[code]

            cell_qty_map[cell] += qty

            print(f"OKPOS → {code} → {qty} → {cell}")

        except Exception as e:
            print(f"row {row} 오류:", e)


    # =================================================
    # 구글시트 업데이트 (0인 값은 입력하지 않음)
    # =================================================
    updates = []

    for cell, qty in cell_qty_map.items():

        if qty == 0:
            continue

        updates.append({
            "range": cell,
            "values": [[qty]]
        })

    if updates:
        sheet_inventory.batch_update(updates)

    print(f"[INFO] 재고 시트 업데이트 완료 (입력 {len(updates)}개 / 0 제외)")


# =====================================================
# 메인
# =====================================================
def main():
    driver = None
    try:
        decoded = base64.b64decode(os.environ["SERVICE_ACCOUNT_JSON_BASE64"]).decode()
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            f.write(decoded)
            json_path = f.name

        creds = ServiceAccountCredentials.from_json_keyfile_name(
            json_path,
            [
                "https://spreadsheets.google.com/feeds",
                "https://www.googleapis.com/auth/spreadsheets",
                "https://www.googleapis.com/auth/drive"
            ]
        )
        client = gspread.authorize(creds)
        spreadsheet = client.open("송도 일일/월말 정산서")

        sheet_report = spreadsheet.worksheet("송도")
        sheet_inventory = spreadsheet.worksheet("재고")


        # ========================================================
        # Chrome 드라이버 초기화
        # ========================================================

        options = webdriver.ChromeOptions()

        # Chrome 실행 파일
        options.binary_location = (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        )

        # 브라우저 창 크기
        options.add_argument("--window-size=1720,1080")

        # 그래픽 관련 안정성
        options.add_argument("--disable-gpu")

        # Chrome 최초 실행 안내 비활성화
        options.add_argument("--no-first-run")
        options.add_argument("--no-default-browser-check")

        # ========================================================
        # 팝업 허용 설정
        # ========================================================

        options.add_argument("--disable-popup-blocking")

        options.add_experimental_option(
            "prefs",
            {
                "profile.default_content_setting_values.popups": 1
            }
        )

        # 페이지 로딩 전략
        options.page_load_strategy = "eager"

        # ChromeDriver 실행
        driver = webdriver.Chrome(
            service=ChromeService(
                ChromeDriverManager().install()
            ),
            options=options
        )

        driver.set_page_load_timeout(120)

        print("[SUCCESS] OKPOS 자동화 Chrome 실행 완료")

        print(
            "[DEBUG] Chrome 버전:",
            driver.capabilities.get("browserVersion")
        )

        print(
            "[DEBUG] ChromeDriver 버전:",
            driver.capabilities.get("chrome", {}).get("chromedriverVersion")
        )

        print("[DEBUG] 현재 URL:", driver.current_url)


        # ========================================================
        # OKPOS 로그인 페이지 접속
        # ========================================================

        try:
            driver.get(
                "https://okasp.okpos.co.kr/login/login_form.jsp"
            )

        except Exception:
            print("[WARN] 페이지 로드 타임아웃, DOM 기준 진행")
        # ========================================================
        # 로그인 페이지 상태 확인
        # ========================================================

        print("========================================")
        print("[DEBUG] 현재 URL:", driver.current_url)
        print("[DEBUG] 페이지 제목:", driver.title)

        print("[DEBUG] 현재 iframe 개수:",
              len(driver.find_elements(By.TAG_NAME, "iframe")))

        print("[DEBUG] user_id 존재 여부:",
              len(driver.find_elements(By.CSS_SELECTOR, "#user_id")))

        print("[DEBUG] 페이지 HTML:")
        print(driver.page_source[:15000])

        print("========================================")
        
        # ========================================================
        # OKPOS 로그인
        # ========================================================

        driver.switch_to.default_content()

        # ========================================================
        # OKPOS 페이지 접속 및 Cloudflare 차단 확인
        # ========================================================

        WebDriverWait(driver, 20).until(
            lambda d: d.execute_script(
                "return document.readyState"
            ) in ["interactive", "complete"]
        )

        page_title = driver.title
        page_source = driver.page_source

        if (
            "Attention Required" in page_title
            or "Sorry, you have been blocked" in page_source
            or "Please enable cookies" in page_source
        ):

            import re

            ray_match = re.search(
                r"Cloudflare Ray ID:\s*</span>\s*"
                r"<strong[^>]*>(.*?)</strong>",
                page_source,
                re.DOTALL
            )

            ray_id = (
                ray_match.group(1).strip()
                if ray_match
                else "확인 불가"
            )

            print("[ERROR] Cloudflare 접속 차단")
            print("[DEBUG] 페이지 제목:", page_title)
            print("[DEBUG] Ray ID:", ray_id)

            raise Exception(
                "Cloudflare가 OKPOS 접속을 차단했습니다. "
                "로그인 자동화를 진행할 수 없습니다."
            )

        # ========================================================
        # 로그인 페이지 정상 확인
        # ========================================================

        WebDriverWait(driver, 20).until(
            EC.visibility_of_element_located(
                (By.ID, "user_id")
            )
        )

        print("[SUCCESS] OKPOS 로그인 페이지 정상 접속")

        # ========================================================
        # OKPOS 자체 팝업 허용 여부 확인
        # ========================================================

        time.sleep(2)

        popup_status = driver.execute_script("""
            return {
                checkPopAccept: window.checkPopAccept,
                popupFunction: typeof window.open,
                popupBlocked: window.checkPopAccept === false
            };
        """)

        print("========================================")
        print("[DEBUG] OKPOS 팝업 허용 상태")
        print("[DEBUG] 팝업 허용 여부:", popup_status)

        if popup_status["checkPopAccept"] is False:
            raise Exception(
                "OKPOS 자체 팝업 테스트 실패. 팝업 허용 설정을 확인하세요."
            )

        print("[SUCCESS] OKPOS 팝업 허용 확인")
        print("========================================")

        # 환경변수 확인
        okpos_id = os.getenv("SONGDO_OK_POS_ID")
        okpos_pw = os.getenv("SONGDO_OK_POS_PW")

        if not okpos_id or not okpos_pw:
            raise Exception("OKPOS 아이디 또는 비밀번호 환경변수가 비어 있습니다.")

        print("[DEBUG] OKPOS 아이디 환경변수 확인 완료")
        print("[DEBUG] OKPOS 비밀번호 환경변수 확인 완료")

        # 아이디 입력
        user_id_element = driver.find_element(By.ID, "user_id")
        user_id_element.clear()
        user_id_element.send_keys(okpos_id)

        # 비밀번호 입력
        user_pw_element = driver.find_element(By.ID, "user_pwd")
        user_pw_element.clear()
        user_pw_element.send_keys(okpos_pw)

        # 입력값 길이 확인 (실제 비밀번호는 출력하지 않음)
        print("[DEBUG] 입력 아이디 길이:", len(okpos_id))
        print("[DEBUG] 입력 비밀번호 길이:", len(okpos_pw))
        
        # ========================================================
        # OKPOS 브라우저 환경 진단
        # ========================================================

        print("========================================")
        print("[DEBUG] 브라우저 환경 진단")

        browser_info = driver.execute_script("""
            return {
                userAgent: navigator.userAgent,
                webdriver: navigator.webdriver,
                platform: navigator.platform,
                language: navigator.language,
                languages: navigator.languages,
                cookieEnabled: navigator.cookieEnabled
            };
        """)

        for key, value in browser_info.items():
            print(f"[DEBUG] {key}: {value}")

        print("[DEBUG] 현재 URL:", driver.current_url)
        print("[DEBUG] 쿠키 개수:", len(driver.get_cookies()))

        print("========================================")


        # ========================================================
        # OKPOS 로그인 버튼 클릭 및 결과 확인
        # ========================================================

        driver.switch_to.default_content()

        # 1. 입력값 확인
        print("[DEBUG] 입력된 아이디:",
              user_id_element.get_attribute("value"))

        print("[DEBUG] 비밀번호 입력 여부:",
              bool(user_pw_element.get_attribute("value")))

        # 2. 로그인 함수 확인
        submit_function_exists = driver.execute_script(
            "return typeof window.doSubmit === 'function';"
        )

        print("[DEBUG] doSubmit 함수 존재 여부:",
              submit_function_exists)

        if not submit_function_exists:
            raise Exception("로그인 함수 doSubmit()을 찾을 수 없습니다.")

        # 3. 로그인 버튼 찾기
        login_button = WebDriverWait(driver, TIMEOUT).until(
            EC.element_to_be_clickable((
                By.XPATH,
                "//form[@id='loginForm']//img[contains(@onclick, 'doSubmit')]"
            ))
        )

        print("[DEBUG] 로그인 버튼 HTML:")
        print(login_button.get_attribute("outerHTML"))

        time.sleep(20)
        # ========================================================
        # 로그인 버튼 클릭
        # ========================================================

        print("[INFO] 로그인 버튼 클릭 시작")

        login_button.click()

        print("[SUCCESS] 로그인 버튼 클릭 완료")

        time.sleep(5)

        # 5. 서버 응답 대기
        time.sleep(5)

        driver.switch_to.default_content()

        print("========================================")
        print("[DEBUG] 로그인 요청 이후 상태")

        print("[DEBUG] 현재 URL:", driver.current_url)
        print("[DEBUG] 현재 제목:", driver.title)

        print("[DEBUG] 최상위 페이지 내용:")
        print(driver.find_element(
            By.TAG_NAME, "body"
        ).text[:5000])

        # 6. 로그인 결과 iframe 확인
        frames = driver.find_elements(
            By.TAG_NAME, "iframe"
        )

        print("[DEBUG] iframe 개수:", len(frames))

        for i, frame in enumerate(frames):

            print(
                f"[DEBUG] iframe[{i}] "
                f"id={frame.get_attribute('id')} "
                f"name={frame.get_attribute('name')} "
                f"src={frame.get_attribute('src')}"
            )

        print("========================================")

        # 7. Cloudflare 차단 여부 확인
        page_text = driver.page_source

        if (
            "Sorry, you have been blocked" in page_text
            or "Attention Required" in page_text
            or "Please enable cookies" in page_text
        ):
            raise Exception(
                "Cloudflare에서 OKPOS 로그인 요청을 차단했습니다."
            )

        # ========================================================
        # 로그인 응답 iframe 확인
        # ========================================================

        print("========================================")
        print("[DEBUG] LoginActionFrame 응답 확인")

        driver.switch_to.default_content()

        try:

            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located(
                    (By.ID, "LoginActionFrame")
                )
            )

            driver.switch_to.frame("LoginActionFrame")

            time.sleep(3)

            print("[DEBUG] 로그인 응답 URL:")
            print(
                driver.execute_script(
                    "return window.location.href;"
                )
            )

            print("[DEBUG] 로그인 응답 제목:")
            print(driver.title)

            print("[DEBUG] 로그인 응답 본문:")
            print(
                driver.find_element(
                    By.TAG_NAME, "body"
                ).text[:5000]
            )

            print("[DEBUG] 로그인 응답 HTML:")
            print(driver.page_source[:10000])

        except Exception as e:

            print(
                "[ERROR] 로그인 iframe 확인 실패:",
                str(e)
            )

        finally:

            driver.switch_to.default_content()

        # ========================================================
        # 최상위 화면 로그인 성공 여부 확인
        # ========================================================

        print("========================================")
        print("[DEBUG] 최상위 화면 확인")

        print("[DEBUG] 현재 URL:", driver.current_url)
        print("[DEBUG] 현재 제목:", driver.title)

        try:

            WebDriverWait(driver, 10).until(
                EC.presence_of_element_located(
                    (By.ID, "MyMenuFrm")
                )
            )

            print("[SUCCESS] OKPOS 로그인 성공")

        except Exception:

            print("[ERROR] MyMenuFrm을 찾지 못했습니다.")

            raise Exception(
                "OKPOS 로그인 응답을 확인해야 합니다. "
                "위 LoginActionFrame DEBUG 내용을 확인해 주세요."
            )

        print("========================================")
        # ========================================================
        # 로그인 이후 화면 및 프레임 확인
        # ========================================================

        close_okpos_popup(driver)

        driver.switch_to.default_content()

        print("========================================")
        print("[DEBUG] 로그인 이후 화면 구조 확인")
        print("[DEBUG] URL:", driver.current_url)
        print("[DEBUG] TITLE:", driver.title)

        print("[DEBUG] 최상위 페이지 HTML:")
        print(driver.page_source[:12000])

        frames = driver.find_elements(
            By.TAG_NAME, "iframe"
        )

        print("[DEBUG] iframe 개수:", len(frames))

        for i, frame in enumerate(frames):

            print(
                f"[DEBUG] iframe[{i}] "
                f"id={frame.get_attribute('id')} "
                f"name={frame.get_attribute('name')} "
                f"src={frame.get_attribute('src')}"
            )

        print("========================================")

        # ========================================================
        # 상단 메뉴 확인
        # ========================================================

        top_menu_selector = "#divTopFrameHead > div:nth-child(2) > div:nth-child(2)"

        top_menu_elements = driver.find_elements(
            By.CSS_SELECTOR,
            top_menu_selector
        )

        print(
            "[DEBUG] 최상위 페이지 상단 메뉴 개수:",
            len(top_menu_elements)
        )

        if top_menu_elements:
            driver.execute_script(
                "arguments[0].click();",
                top_menu_elements[0]
            )
            print("[INFO] 상단 메뉴 클릭 완료")
        else:
            print("[WARN] 최상위 페이지에서 상단 메뉴를 찾지 못했습니다.")
            
        driver.switch_to.default_content()
        WebDriverWait(driver, TIMEOUT).until(
            EC.frame_to_be_available_and_switch_to_it("MyMenuFrm")
        )
        for _ in range(3):
            try:
                menu = WebDriverWait(driver, TIMEOUT).until(
                    EC.presence_of_element_located((By.ID, "sd3"))
                )
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", menu)
                time.sleep(0.3)
                driver.execute_script("arguments[0].click();", menu)
                break
            except:
                time.sleep(3)

        okpos_fn_search(driver)
        extract_daily_summary(driver, sheet_report)
        okpos_fn_search2(driver)
        process_inventory(driver, sheet_inventory)

    except Exception:
        traceback.print_exc()

    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    main()
