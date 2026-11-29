"""Edge UI regression checks: run with Python + PyMuPDF + Playwright."""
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
    request_count = []
    with make_server(0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width':1440, 'height':850})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                pending = []
                def hold(route):
                    request_count.append(route.request.url)
                    pending.append(route)
                page.route('**/api/translate?*', hold)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('#file').set_input_files({'name':'sample.pdf', 'mimeType':'application/pdf', 'buffer':pdf})
                source, translated = page.locator('#source'), page.locator('#translated')
                toggle, pane = page.locator('#toggle-translation'), page.locator('#translation')
                expect(source.locator('img')).to_be_visible()
                page.locator('#hide-translation').click()
                expect(pane).to_be_hidden()
                expect(toggle).to_have_text('展开译文', timeout=1500)
                toggle.click()
                expect(pane).to_be_visible()
                assert not request_count
                page.locator('#translate').click()
                expect(translated).to_contain_text('正在翻译')
                page.locator('#hide-translation').click()
                toggle.click()
                expect(translated).to_contain_text('正在翻译')
                assert len(pending) == 1
                pending.pop().fulfill(json={'image':art['clean'], 'regions':[dict(r, translated='从数据中学习') for r in art['regions']]})
                expect(translated.locator('.overlay')).to_contain_text('从数据中学习')
                page.locator('#hide-translation').click()
                toggle.click()
                expect(translated.locator('.overlay')).to_contain_text('从数据中学习')
                assert len(request_count) == 1
                def wheel(view, delta):
                    box = view.bounding_box()
                    x, y = box['x'] + 180, box['y'] + 110
                    page.mouse.move(x, y)
                    page.mouse.wheel(0, delta)
                    return x, y
                expect(page.locator('#zoom-value')).to_have_text('100%')
                x, y = wheel(source, -120)
                expect(page.locator('#zoom-value')).to_have_text('125%')
                source_slide = source.locator('.slide').bounding_box()
                assert source_slide['x'] < source.bounding_box()['x'], source_slide
                wheel(translated, -120)
                expect(page.locator('#zoom-value')).to_have_text('150%')
                y = translated.bounding_box()['y'] + 110
                x = translated.bounding_box()['x'] + 180
                before = translated.evaluate('(e) => e.scrollLeft')
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x - 70, y, steps=6)
                page.mouse.up()
                page.wait_for_function('(before) => document.querySelector("#translated").scrollLeft > before + 50', arg=before)
                page.wait_for_function('Math.abs(document.querySelector("#source").scrollLeft-document.querySelector("#translated").scrollLeft) <= 1')
                wheel(source, 120)
                expect(page.locator('#zoom-value')).to_have_text('125%')
                page.locator('#zoom-value').click()
                expect(page.locator('#zoom-value')).to_have_text('100%')
                assert not errors, errors
                browser.close()
                print('Edge: reopen before, during, and after translation; no duplicate AI request; anchored wheel zoom and linked drag; no JS errors.')
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
