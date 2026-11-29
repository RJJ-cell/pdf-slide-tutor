"""Regression checks for page-scoped crops, first questions, math and translation."""
from pathlib import Path
import sys
import threading
from playwright.sync_api import expect, sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import make_server
from test_pdf import sample
from tutor import render_page


def run():
    pdf = sample()
    art = render_page(pdf, 1, cleaned=True)
    with make_server(0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 850})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.add_init_script(r'''const nativeFetch = window.fetch.bind(window);
                    window.calls = [];
                    window.fetch = async (url, options) => {
                      if (!String(url).startsWith('/api/lecture')) return nativeFetch(url, options);
                      window.calls.push(JSON.parse(options.body));
                      const text = '行内 $x^2$ 和 \\(y_1\\)，块级 $$z=2$$。';
                      return new Response(JSON.stringify({delta:text})+'\n'+JSON.stringify({done:true})+'\n',
                        {headers:{'Content-Type':'application/x-ndjson'}});
                    };''')
                page.route('**/api/translate?*', lambda route: route.fulfill(json={
                    'image': art['clean'], 'regions': [dict(r, translated='译文') for r in art['regions']]}))
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('#file').set_input_files({'name':'sample.pdf', 'mimeType':'application/pdf', 'buffer':pdf})
                expect(page.locator('#source img')).to_be_visible()
                page.locator('#crop-toggle').click()
                box = page.locator('#source .slide').bounding_box()
                page.mouse.move(box['x'] + 40, box['y'] + 40)
                page.mouse.down()
                page.mouse.move(box['x'] + 150, box['y'] + 100, steps=5)
                page.mouse.up()
                expect(page.locator('#crop-preview')).to_be_visible()
                expect(page.locator('#followup-send')).to_be_enabled()
                page.locator('#next').click()
                expect(page.locator('#source img')).to_have_attribute('alt', '第 2 页原文')
                expect(page.locator('#crop-preview')).to_be_hidden()
                page.locator('#explain').click()
                page.wait_for_function('window.calls.length === 1')
                assert page.evaluate('window.calls[0].page === 2 && window.calls[0].crop === null')
                expect(page.locator('#notes .katex')).to_have_count(3)
                assert page.locator('#notes .math-inline .katex').count() == 2
                page.locator('#prev').click()
                expect(page.locator('#crop-preview')).to_be_visible()
                page.locator('#question').fill('这是什么？')
                page.locator('#followup-send').click()
                page.wait_for_function('window.calls.length === 2')
                request = page.evaluate('window.calls[1]')
                assert request['page'] == 1 and request['crop'].startswith('data:image/jpeg;base64,')
                assert request['history'] == [{'role':'user', 'content':'这是什么？'}]
                expect(page.locator('#notes')).to_contain_text('这是什么？')
                expect(page.locator('#followup-send')).to_be_enabled()
                page.locator('#question').fill('再讲讲')
                page.locator('#followup-send').click()
                page.wait_for_function('window.calls.length === 3')
                assert [x['role'] for x in page.evaluate('window.calls[2].history')] == ['user','assistant','user']
                page.locator('#mode-focus').click()
                expect(page.locator('#translation')).to_be_hidden()
                page.locator('#translate').click()
                expect(page.locator('#translation')).to_be_visible()
                expect(page.locator('#mode-compare')).to_have_attribute('aria-pressed','true')
                expect(page.locator('#translated .overlay')).to_contain_text('译文')
                assert not errors, errors
                browser.close()
                print('Page crops, first question, inline math, and focus-mode translation passed.')
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
