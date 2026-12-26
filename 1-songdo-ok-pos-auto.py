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
    # 구글시트 업데이트
    # =================================================
    updates = []

    for cell, qty in cell_qty_map.items():

        updates.append({
            "range": cell,
            "values": [[qty]]
        })

    sheet_inventory.batch_update(updates)

    print("[INFO] 재고 시트 업데이트 완료")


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
        options = webdriver.ChromeOptions()
        # 네트워크 요청 및 응답 진단
        options.set_capability(
            "goog:loggingPrefs",
            {
                "performance": "ALL"
            }
        )
        #options.add_argument("--headless=new")
        options.add_argument("--disable-gpu")
        options.add_argument("--window-size=1720,1080")

        # 🔥 렌더링 안정화 핵심 옵션
        options.page_load_strategy = "eager"
        options.add_argument("--disable-features=VizDisplayCompositor")
        options.add_argument("--disable-software-rasterizer")
        options.add_argument("--disable-extensions")
        options.add_argument("--disable-infobars")
        options.add_argument("--blink-settings=imagesEnabled=false")

        options.binary_location = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

        driver = webdriver.Chrome(
            service=ChromeService(ChromeDriverManager().install()),
            options=options
        )

        driver.set_page_load_timeout(120)

        try:
            driver.get("https://okasp.okpos.co.kr/login/login_form.jsp")
        except Exception:
            print("[WARN] 페이지 로드 타임아웃, DOM 기준 진행")

        WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "user_id")))
        driver.find_element(By.ID, "user_id").send_keys(os.getenv("SONGDO_OK_POS_ID"))
        driver.find_element(By.ID, "user_pwd").send_keys(os.getenv("SONGDO_OK_POS_PW"))
        # ========================================================
        # 로그인 이미지 상태 진단
        # ========================================================

        def check_login_image(driver):
            images = driver.find_elements(
                By.CSS_SELECTOR, "#loginForm img"
            )

            print("[DEBUG] 로그인 폼 이미지 개수:", len(images))

            for i, img in enumerate(images):
                info = driver.execute_script("""
                    const img = arguments[0];
                    const rect = img.getBoundingClientRect();

                    return {
                        src: img.getAttribute('src'),
                        loaded: img.complete,
                        naturalWidth: img.naturalWidth,
                        width: rect.width,
                        height: rect.height,
                        display: getComputedStyle(img).display,
                        visibility: getComputedStyle(img).visibility,
                        onclick: img.getAttribute('onclick')
                    };
                """, img)

                print(f"[DEBUG] 이미지[{i}]:", info)

        print("========== 클릭 전 ==========")
        check_login_image(driver)
        # ========================================================
        # OKPOS 이미지 네트워크 진단
        # ========================================================

        import json
        from urllib.parse import urlsplit

        image_requests = {}

        def check_image_network(driver, stage):

            print("========================================")
            print(f"[DEBUG] 이미지 네트워크 진단 - {stage}")

            logs = driver.get_log("performance")

            print("[DEBUG] 전체 네트워크 로그 개수:", len(logs))

            for entry in logs:

                message = json.loads(
                    entry["message"]
                )["message"]

                method = message.get("method", "")
                params = message.get("params", {})
                request_id = params.get("requestId")

                if method == "Network.requestWillBeSent":

                    request = params.get("request", {})
                    path = urlsplit(request.get("url", "")).path

                    if path.startswith("/image/login/"):

                        image_requests[request_id] = {
                            "path": path,
                            "status": "응답 대기",
                            "mime": "",
                            "error": "",
                            "finished": False
                        }

                elif method == "Network.responseReceived":

                    response = params.get("response", {})
                    path = urlsplit(response.get("url", "")).path

                    if path.startswith("/image/login/"):

                        if request_id not in image_requests:

                            image_requests[request_id] = {
                                "path": path,
                                "status": "응답 대기",
                                "mime": "",
                                "error": "",
                                "finished": False
                            }

                        image_requests[request_id]["status"] = (
                            response.get("status")
                        )

                        image_requests[request_id]["mime"] = (
                            response.get("mimeType", "")
                        )

                elif method == "Network.loadingFinished":

                    if request_id in image_requests:
                        image_requests[request_id]["finished"] = True

                elif method == "Network.loadingFailed":

                    if request_id in image_requests:
                        image_requests[request_id]["error"] = (
                            params.get("errorText", "")
                        )

            if not image_requests:
                print("[WARN] 로그인 이미지 요청 기록 없음")

            for info in image_requests.values():

                print("----------------------------------------")
                print("[IMAGE] 경로:", info["path"])
                print("[IMAGE] HTTP 상태:", info["status"])
                print("[IMAGE] 응답 형식:", info["mime"])
                print("[IMAGE] 로딩 완료:", info["finished"])
                print("[IMAGE] 오류:", info["error"])

            print("========================================")

        # 클릭 전 네트워크 로그 확인
        check_image_network(driver, "클릭 전")
        # 기존 로그인 버튼 찾기
        login_button = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                "#loginForm > div:nth-child(4) > div:nth-child(5) > img"
            ))
        )

        # ========================================================
        # 로그인 버튼 클릭
        # ========================================================

        print("[INFO] 로그인 버튼 클릭 시작")

        login_button.click()

        print("[INFO] 로그인 버튼 클릭 완료")

        # ========================================================
        # 클릭 직후 이미지 네트워크 확인
        # ========================================================

        check_image_network(driver, "클릭 직후")

        time.sleep(3)

        # ========================================================
        # 클릭 3초 후 이미지 상태 확인
        # ========================================================

        print("========== 클릭 3초 후 ==========")

        check_login_image(driver)
        check_image_network(driver, "클릭 3초 후")

        time.sleep(5)

        # ========================================================
        # 클릭 8초 후 이미지 상태 확인
        # ========================================================

        print("========== 클릭 8초 후 ==========")

        check_login_image(driver)
        check_image_network(driver, "클릭 8초 후")
        
        # ========================================================
        # 로그인 성공 여부 진단
        # ========================================================

        driver.switch_to.default_content()

        print("========================================")
        print("[DEBUG] 현재 URL:", driver.current_url)
        print("[DEBUG] 현재 제목:", driver.title)
        print("[DEBUG] 열린 창 개수:", len(driver.window_handles))

        print("[DEBUG] 로그인 입력창:",
              len(driver.find_elements(By.ID, "user_id")))

        print("[DEBUG] 상단 메뉴:",
              len(driver.find_elements(By.ID, "divTopFrameHead")))

        print("[DEBUG] MyMenuFrm:",
              len(driver.find_elements(By.ID, "MyMenuFrm")))

        print("[DEBUG] MainFrm:",
              len(driver.find_elements(By.ID, "MainFrm")))

        frames = driver.find_elements(By.TAG_NAME, "iframe")

        for i, frame in enumerate(frames):
            print(
                f"[DEBUG] iframe[{i}] "
                f"id={frame.get_attribute('id')}"
            )

        # 로그인 응답 확인
        login_frames = driver.find_elements(
            By.ID, "LoginActionFrame"
        )

        if login_frames:
            try:
                driver.switch_to.frame(login_frames[0])

                result_title = driver.execute_script(
                    "return document.title;"
                )

                result_html = driver.page_source

                print("[DEBUG] 로그인 응답 제목:", result_title)

                if (
                    "Sorry, you have been blocked" in result_html
                    or "Attention Required! | Cloudflare" in result_title
                ):
                    raise RuntimeError(
                        "Cloudflare 로그인 요청 차단 확인"
                    )

            finally:
                driver.switch_to.default_content()

        print("========================================")

        close_okpos_popup(driver)

        # 즐겨찾기 → 일별종합
        top_menu = WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "#divTopFrameHead > div:nth-child(2) > div:nth-child(2)")
            )
        )
        driver.execute_script("arguments[0].click();", top_menu)
        time.sleep(3)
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
        raise

    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    main()
