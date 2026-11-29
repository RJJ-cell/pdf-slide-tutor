"""Browser streaming UI regression with a controlled transport."""
from pathlib import Path
import sys
import threading
from playwright.sync_api import expect, sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import make_server
from test_pdf import sample


def run():
    with make_server(0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width':1440, 'height':850})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.add_init_script('''
                  const nativeFetch = window.fetch.bind(window);
                  window.calls = [];
                  window.fetch = async (url, options) => {
                    if (!String(url).startsWith('/api/lecture')) return nativeFetch(url, options);
                    window.calls.push(JSON.parse(options.body));
                    return new Response(new ReadableStream({start(c) {
                      window.emit = (data) => c.enqueue(new TextEncoder().encode(JSON.stringify(data)+'\\n'));
                      window.end = () => c.close();
                    }}), {headers:{'Content-Type':'application/x-ndjson'}});
                  };
                ''')
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.locator('#file').set_input_files({'name':'sample.pdf','mimeType':'application/pdf','buffer':sample()})
                expect(page.locator('#source img')).to_be_visible()
                page.locator('#explain').click()
                page.wait_for_function('() => window.calls.length === 1')
                page.evaluate('window.emit({delta:"## 本页主旨\\n第一段"})')
                expect(page.locator('#notes')).to_contain_text('第一段')
                expect(page.locator('#followup-send')).to_be_disabled()
                page.evaluate('window.emit({delta:"，后续内容。"}); window.emit({done:true}); window.end()')
                expect(page.locator('#followup-send')).to_be_enabled()
                page.locator('#question').fill('请举个例子')
                page.locator('#followup-send').click()
                page.wait_for_function('() => window.calls.length === 2')
                history = page.evaluate('window.calls[1].history')
                assert history == [{'role':'assistant','content':'## 本页主旨\n第一段，后续内容。'}, {'role':'user','content':'请举个例子'}], history
                page.evaluate('window.emit({delta:"这是例子"})')
                expect(page.locator('#notes')).to_contain_text('这是例子')
                page.locator('#next').click()
                expect(page.locator('#notes')).not_to_contain_text('这是例子')
                page.evaluate('window.emit({delta:"的结尾"}); window.emit({done:true}); window.end()')
                page.locator('#prev').click()
                expect(page.locator('#notes')).to_contain_text('这是例子的结尾')
                expect(page.locator('#notes')).to_contain_text('请举个例子')
                page.locator('#question').fill('再解释一下')
                page.locator('#followup-send').click()
                page.wait_for_function('() => window.calls.length === 3')
                page.evaluate('window.emit({delta:"半截回答"}); window.end()')
                expect(page.locator('#error')).to_be_visible()
                expect(page.locator('#notes')).to_contain_text('半截回答')
                expect(page.locator('#question')).to_have_value('再解释一下')
                expect(page.locator('#followup-send')).to_be_enabled()
                page.locator('#error').click()
                page.locator('#followup-send').click()
                page.wait_for_function('() => window.calls.length === 4')
                history = page.evaluate('window.calls[3].history')
                assert len(history) == 4 and history[-1]['content'] == '再解释一下', history
                page.evaluate('window.emit({delta:"完整回答"});window.emit({done:true});window.end()')
                expect(page.locator('#notes')).to_contain_text('完整回答')
                page.set_viewport_size({'width':390,'height':844})
                expect(page.locator('#question')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not errors, errors
                browser.close()
                print('Edge streaming UI passed: incremental text, follow-up context, page isolation, interrupted-stream retry, mobile, zero JS errors.')
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
