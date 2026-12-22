"""Optional real-browser smoke against the synthetic owner/gateway only."""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
import time
from pathlib import Path


def run_browser_smoke(gateway_url, init_data, client, headers):
    from playwright.sync_api import sync_playwright

    dist = Path(__file__).resolve().parents[1] / 'miniapp' / 'dist'
    if not dist.is_dir():
        raise RuntimeError('Build the miniapp before running browser smoke')

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=str(dist)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            context.add_init_script("""window.Telegram={WebApp:{initData: %s, themeParams:{}, colorScheme:'light', ready(){}, expand(){}, onEvent(){}, offEvent(){}, BackButton:{show(){},hide(){},onClick(){},offClick(){}}}};""" % json.dumps(init_data))
            context.route('https://telegram.org/**', lambda route: route.abort())

            login_requests = 0
            histology_access_requests = 0
            handoff_until = None

            def relay(route):
                nonlocal login_requests, histology_access_requests, handoff_until
                request = route.request
                path = request.url.split('8000', 1)[1]
                cors = {'Access-Control-Allow-Origin': base, 'Access-Control-Allow-Headers': 'Authorization, Content-Type',
                        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS'}
                if request.method == 'OPTIONS':
                    return route.fulfill(status=204, headers=cors)
                if request.method == 'POST' and path == '/api/v1/auth/telegram':
                    login_requests += 1
                    if login_requests == 1:
                        return route.fulfill(status=502, headers=cors)
                if request.method == 'GET' and path == '/api/v1/access/histology':
                    histology_access_requests += 1
                    if handoff_until is None:
                        handoff_until = time.monotonic() + 15
                    if time.monotonic() < handoff_until:
                        return route.fulfill(status=502, headers=cors)
                response = client.request(request.method, gateway_url + path,
                                          headers={key: value for key, value in request.headers.items() if key.lower() not in {'host', 'origin', 'content-length'}},
                                          content=request.post_data_buffer)
                route.fulfill(status=response.status_code, body=response.content,
                              headers={**cors, 'Content-Type': response.headers.get('content-type', 'application/json')})

            context.route('http://localhost:8000/**', relay)
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base + '/#/histology/exam')
            page.get_by_role('button', name='УГАДАЙ ПРЕПАРАТ', exact=True).click()
            assert login_requests == 2 and histology_access_requests >= 3
            page.get_by_role('button', name=re.compile('Практический зачёт')).click()
            page.get_by_role('button', name='Показать ответ').click()
            before = client.get(gateway_url+'/api/v1/histology/exam/stats', headers=headers).json()['attempts']
            page.get_by_role('button', name='Узнал', exact=True).evaluate('(button) => {button.click(); button.click();}')
            page.get_by_role('button', name='Показать ответ').wait_for()
            after = client.get(gateway_url+'/api/v1/histology/exam/stats', headers=headers).json()['attempts']
            assert after == before + 1, (before, after)
            page.goto(base + '/#/histology/exam/theory/92')
            for source_page in (74, 75):
                page.get_by_role('button', name=f'Страница {source_page} конспекта').click()
                original = page.get_by_alt_text(f'Исходный конспект · вопрос №92 · страница {source_page}')
                original.wait_for()
                original.evaluate('image => image.decode()')
                assert original.evaluate('image => image.naturalWidth') > 1000
            page.get_by_role('button', name='Страница 75 конспекта').click()
            original.wait_for(state='detached')
            page.goto(base + '/#/tests/anatomy')
            page.get_by_role('button', name=re.compile(r'Решено 1 из \d+ · продолжить с вопроса 2\b')).click()
            page.get_by_role('radio').first.click()
            page.get_by_role('button', name='Следующий вопрос', exact=True).wait_for()
            page.reload()
            page.get_by_role('button', name=re.compile(r'Решено 2 из \d+ · продолжить с вопроса 3\b')).click()
            page.get_by_role('radio').first.wait_for()
            active = client.get(gateway_url+'/api/v1/anatomy/exam/runs/active', headers=headers).json()
            assert active['answered'] == 2, active
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    return {'browser_histology_duplicate_click': True, 'browser_histology_source_pages': True,
            'browser_anatomy_resume': True,
            'browser_login_recovers_after_502': True, 'browser_recovers_after_15_second_handoff': True,
            'browser_runtime_errors': []}
