"""송도 OKPOS. 기본은 샘플. collect로 조회하고 --write로 반영. review는 로컬 AI 요약."""
import argparse
import base64
import json
import os
import re
import time
from collections import Counter
from pathlib import Path

LOGIN = 'https://okasp.okpos.co.kr/login/login_form.jsp'
TABLE = '//*[@id="mySheet1-table"]/tbody/tr[3]/td/div/div[1]/table/tbody'
DAILY = TABLE.replace('/td/div/', '/td[2]/div/')
MENU = '#divTopFrameHead > div:nth-child(2) > div:nth-child(2)'
POPUP = 'body > div:nth-child(3) > div:nth-child(2) > button:nth-child(1)'

def number(value):
    value = value.strip().replace(',', '')
    if not re.fullmatch(r'-?\d+', value):
        raise ValueError('숫자 셀을 읽지 못해 저장 중단')
    return int(value)

def inventory(rows):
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
    totals = Counter()
    for i, row in enumerate(rows[1:], 2):
        col = 5 if i == 2 else 4
        if not any(x.strip() for x in row):
            continue
        code = ''.join(row[col].split()) if len(row) > col else ''
        if code not in code_to_cell:
            if any(''.join(x.split()) in code_to_cell for x in row):
                raise ValueError(f'{i}행 상품 코드 열 위치 확인 필요')
            if re.fullmatch(r'\d{6}', code):
                print('[WARN] 미등록 코드', code)
            continue
        if code in special_prices:
            qty = number(row[col+3]) // special_prices[code]
        else:
            qty = number(row[col+2])
        totals[code_to_cell[code]] += qty
    if not totals:
        raise ValueError('매핑된 상품이 없어 저장 중단')
    return {cell: n for cell, n in totals.items() if n}

def summary(row):
    total, tables, cash, receipt = [number(row[i-1]) for i in (4, 9, 21, 22)]
    card = total - cash - receipt
    if card < 0:
        raise ValueError('카드 매출 계산값이 음수여서 저장 중단')
    return dict(E3=card, E5=cash, E6=receipt, D33=tables, E33=total)

def login(page):
    page.goto(LOGIN, wait_until='domcontentloaded', timeout=120000)
    page.locator('#user_id').fill(os.environ['SONGDO_OK_POS_ID'])
    page.locator('#user_pwd').fill(os.environ['SONGDO_OK_POS_PW'])
    page.locator('#loginForm > div:nth-child(4) > div:nth-child(5) > img').click()
    limit = time.monotonic() + 30
    while time.monotonic() < limit:
        if page.locator(MENU).count():
            print('[INFO] 로그인 후 상단 메뉴 확인')
            return
        for frame in page.frames:
            if frame == page.main_frame or frame.name == 'LoginActionFrame':
                if 'Cloudflare' in frame.title() or frame.get_by_text('Sorry, you have been blocked').count():
                    raise RuntimeError('Cloudflare 응답 확인. 재시도 없이 종료')
        page.wait_for_timeout(350)
    raise RuntimeError('로그인 후 메뉴 확인 실패. 로그인 화면 및 추가 인증 여부 확인 필요')

def report(page, tab, path):
    main = page.frame_locator('#MainFrm, iframe[name="MainFrm"]')
    main.locator(f'#myTab1_tabTitle_{tab}').click()
    inner = main.frame_locator("iframe[id^='myTab1PageFrm']:visible")
    body = inner.locator('body')
    body.wait_for()
    body.evaluate("""async el => {
        const w = el.ownerDocument.defaultView;
        for(let i=0; i<100; i++) {
            if(typeof w.fnSearch === 'function') return;
            await new Promise(r => setTimeout(r,150));
        }
        throw Error('조회 함수 로딩 실패');
    }""")
    body.evaluate('(el) => { window.fnSearch(); }' if tab == 0 else
                  '(el) => { window.fnSearch(1); }')
    rows = inner.locator('xpath=' + path + '/tr')
    # 원본의 조회 대기 후 연속으로 같은 표가 읽힐 때까지 확인
    page.wait_for_timeout(2000)
    previous = None
    for _ in range(40):
        data = rows.evaluate_all('rs => rs.map(r => Array.from(r.cells, c => c.textContent.trim()))')
        if len(data) >= 2 and data == previous and any(any(row) for row in data[1:]):
            return data
        previous = data
        page.wait_for_timeout(500)
    raise RuntimeError(f'탭 {tab} 조회 결과 미확인')

def collect(page):
    page.set_default_timeout(20000)
    login(page)
    for _ in range(3):
        button = page.locator(POPUP)
        if not button.is_visible():
            break
        button.click()
        page.wait_for_timeout(350)
    page.locator(MENU).click()
    page.frame_locator('#MyMenuFrm, iframe[name="MyMenuFrm"]').locator('#sd3').click()
    sales = summary(report(page, 0, DAILY)[1])
    print('[INFO] 송도', sales)
    items = inventory(report(page, 5, TABLE))
    print('[INFO] 재고', items)
    return sales, items

def save(sales, items):
    import gspread
    key = json.loads(base64.b64decode(os.environ['SERVICE_ACCOUNT_JSON_BASE64']))
    book = gspread.service_account_from_dict(key).open('송도 일일/월말 정산서')
    data = [{'range': f"'{sheet}'!{cell}", 'values': [[value]]}
            for sheet, values in [('송도', sales), ('재고', items)]
            for cell, value in values.items()]
    book.values_batch_update({'valueInputOption': 'RAW', 'data': data})
    print('[INFO] 송도 및 재고 시트 반영 완료')


def preview(sales, items):
    labels = {'E33':'Total KRW', 'E3':'Card KRW', 'E5':'Cash KRW',
              'E6':'Cash receipt KRW', 'D33':'Tables'}
    rows = [(label, sales[key]) for key, label in labels.items()]
    rows += [('Nonzero inventory cells', len(items))]
    rows += sorted(items.items(), key=lambda pair: -pair[1])
    if any(type(n) is not int for _, n in rows):
        raise ValueError('정수 데이터만 허용')
    if any(not re.fullmatch('[A-Z]{1,2}[0-9]{2}', cell) for cell in items):
        raise ValueError('재고 셀 형식 오류')
    return ('<!doctype html><meta charset=utf-8><title>Songdo</title>'
            '<h1>Songdo OKPOS</h1><table>' +
            ''.join(f'<tr><th>{label}</th><td>{n}</td></tr>' for label,n in rows)
            + '</table>').encode()

def review(sales, items):
    import secrets
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.request import urlopen
    for key in ('SONGDO_OK_POS_ID','SONGDO_OK_POS_PW','SERVICE_ACCOUNT_JSON_BASE64',
                'BROWSER_USE_API_KEY','OPENAI_API_KEY'):
        os.environ.pop(key, None)
    os.environ.update(ANONYMIZED_TELEMETRY='false', BROWSER_USE_AUTO_LOGIN='false')
    from browser_use import Agent, Browser, ChatOpenAI
    base = 'http://127.0.0.1:11434'
    model = 'qwen2.5:1.5b'
    try:
        with urlopen(base + '/api/tags', timeout=5) as response:
            models = json.load(response)['models']
    except OSError as e:
        raise RuntimeError('Runner PC에서 Ollama 실행 여부를 확인하세요.') from e
    if not any(m['name'] == model for m in models):
        raise RuntimeError('Runner PC에서 ollama pull qwen2.5:1.5b 실행 필요')
        html = preview(sales, items)
    path = '/' + secrets.token_hex(16)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if self.path != path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(html)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(html)
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f'http://127.0.0.1:{server.server_port}{path}'
            agent = Agent(
                f'Open {url} only. Read the table. In Korean report total sales in KRW, '
                'table count, and up to three inventory cell IDs with the largest quantities. '
                'Quote the exact numbers. Do not change anything or open other URLs.',
                llm=ChatOpenAI(model, base_url=base+'/v1', api_key='ollama'),
                browser=Browser('chromium', headless=True),
                use_vision=False, judge=False, web_search=False,
            )
            result = agent.run_sync().final_result()
            if not result:
                raise RuntimeError('AI 요약 결과 없음')
            print('[참고용 로컬 AI 요약]', str(result).replace(chr(10),' ').replace(chr(13),' '))
        finally:
            server.shutdown()

def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['demo','collect','review'], nargs='?', default='demo')
    p.add_argument('--write', action='store_true')
    p.add_argument('--headless', action='store_true')
    args = p.parse_args()
    if args.write and args.mode != 'collect':
        p.error('--write는 collect 전용')
    if args.mode == 'demo':
        print('[샘플] OKPOS 및 Google Sheets 접속 없음')
        review(dict(E33=291000,E3=251000,E5=30000,E6=10000,D33=14),
               dict(C38=12,N38=5,AB40=3))
        return
    file = Path(os.environ['REPORT_PATH'])
    if args.mode == 'review':
        sales, items = json.loads(file.read_text(encoding='utf-8'))
        file.unlink()
        review(sales, items)
        return
    from playwright.sync_api import sync_playwright
    file.unlink(missing_ok=True)
    keys = ['SONGDO_OK_POS_ID', 'SONGDO_OK_POS_PW']
    if args.write:
        keys.append('SERVICE_ACCOUNT_JSON_BASE64')
    for name in keys:
        if not os.getenv(name):
            raise RuntimeError(f'환경변수 누락: {name}')
    with sync_playwright() as p:
        browser = p.firefox.launch(headless=args.headless)
        try:
            print('[INFO] Firefox', browser.version)
            sales, items = collect(browser.new_page())
        finally:
            browser.close()
    preview(sales, items)
    if args.write:
        save(sales, items)
    else:
        print('[INFO] 조회 완료. 시트 변경 없음')
    file.write_text(json.dumps([sales, items]), encoding='utf-8')

if __name__ == '__main__':
    main()

