"""Browser UI regression checks for the top-right AI API config modal."""
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai
from server import make_server
from test_pdf import sample


def run():
    class FakeOpener:
        def open(self, req, timeout):
            return io.BytesIO(json.dumps({
                'object': 'list',
                'data': [{'id': 'gpt-4o'}, {'id': 'claude-3-7-sonnet'}],
            }).encode())

    pdf_bytes = sample()
    with TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / 'ai.json'
        progress_dir = Path(tmp) / 'progress'
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()
        with patch.object(ai, 'CONFIG', cfg_path), patch.object(ai.request, 'build_opener', return_value=FakeOpener()):
            with make_server(0, progress_dir=progress_dir) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(channel='msedge', headless=True)
                        page = browser.new_page(viewport={'width': 1280, 'height': 800})
                        errors = []
                        page.on('pageerror', lambda err: errors.append(str(err)))

                        page.goto(f'http://127.0.0.1:{server.server_port}/')
                        cfg_btn = page.locator('#ai-config-open')
                        expect(cfg_btn).to_be_visible()
                        expect(cfg_btn).to_contain_text('API 配置')

                        # Open modal from top-right button
                        cfg_btn.click()
                        expect(page.locator('#ai-config-modal')).to_be_visible()

                        # Fill Base URL and API Key, choose local persistence, connect to list models
                        page.locator('#ai-base-url').fill('https://api.example.com/v1')
                        page.locator('#ai-api-key').fill('sk-browser-test-9999')
                        page.locator('input[name="ai-key-mode"][value="local"]').check()
                        page.locator('#ai-connect').click()

                        expect(page.locator('#ai-connect-status')).to_contain_text('2 个可用模型')
                        model_select = page.locator('#ai-model')
                        expect(model_select).to_be_enabled()
                        model_select.select_option('gpt-4o')
                        page.locator('#ai-config-save').click()

                        expect(page.locator('#ai-config-modal')).to_be_hidden()
                        expect(cfg_btn).to_contain_text('API: gpt-4o')
                        assert json.loads(cfg_path.read_text(encoding='utf-8'))['api_key'] == 'sk-browser-test-9999'

                        # Reload page and verify saved config connects directly without re-entering key
                        page.reload()
                        expect(cfg_btn).to_contain_text('API: gpt-4o')
                        cfg_btn.click()
                        expect(page.locator('#ai-base-url')).to_have_value('https://api.example.com/v1')
                        expect(page.locator('#ai-api-key')).to_have_value('')
                        expect(page.locator('#ai-key-hint')).to_contain_text('已从本地读取密钥')
                        page.locator('#ai-connect').click()
                        expect(page.locator('#ai-connect-status')).to_contain_text('2 个可用模型')
                        model_select.select_option('claude-3-7-sonnet')
                        page.locator('input[name="ai-key-mode"][value="session"]').check()
                        page.locator('#ai-config-save').click()

                        expect(cfg_btn).to_contain_text('API: claude-3-7-sonnet')
                        saved_disk = json.loads(cfg_path.read_text(encoding='utf-8'))
                        assert 'api_key' not in saved_disk and saved_disk['model'] == 'claude-3-7-sonnet'

                        # Test free Google and Microsoft translation selection on page without API key
                        page.locator('#ai-config-open').click()
                        page.locator('#ai-clear-key').click()
                        page.locator('#ai-config-close').click()
                        page.locator('#file').set_input_files({'name': 'sample.pdf', 'mimeType': 'application/pdf', 'buffer': pdf_bytes})
                        expect(page.locator('#source img')).to_be_visible()

                        with patch.object(ai, '_google_translate_text', return_value='从数据中学习'), \
                             patch.object(ai, '_microsoft_translate_text', return_value='微软：从数据中学习'):
                            page.locator('#translate-engine').select_option('google')
                            page.locator('#translate').click()
                            expect(page.locator('#translation-lang')).to_contain_text('谷歌翻译')
                            expect(page.locator('#translated .overlay')).to_contain_text('从数据中学习')

                            page.locator('#translate-engine').select_option('microsoft')
                            expect(page.locator('#translate')).to_have_text('重新翻译')
                            page.locator('#translate').click()
                            expect(page.locator('#translation-lang')).to_contain_text('微软翻译')
                            expect(page.locator('#translated .overlay')).to_contain_text('微软：从数据中学习')

                        # Verify KaTeX math inside bold/italic Markdown renders instead of raw $...$
                        page.evaluate('''() => {
                            const host = document.getElementById('notes');
                            notesMarkup(host, '- **最优解** 与 **邻域 $N(x)$** 及 **乘积 $a * b$**，还有 *斜体 $y_1$*。');
                        }''')
                        assert page.locator('#notes strong .katex').count() == 2
                        assert page.locator('#notes em .katex').count() == 1
                        assert '$' not in page.locator('#notes').inner_text()

                        # Go to page 2, translate it, star it, explain it, then simulate closing server & reopening on a brand new port
                        page.locator('#next').click()
                        expect(page.locator('#source img')).to_have_attribute('alt', '第 2 页原文')
                        page.locator('#star-page').click()
                        with patch.object(ai, '_microsoft_translate_text', return_value='微软：测试预测'):
                            page.locator('#translate-engine').select_option('microsoft')
                            page.locator('#translate').click()
                            expect(page.locator('#translated .overlay')).to_contain_text('微软：测试预测')
                        page.wait_for_timeout(300)

                        assert not errors, errors
                        browser.close()
                finally:
                    server.shutdown()

            # Restart server on a NEW port (fresh browser profile = empty IndexedDB) and verify disk progress restores page 2 + translation + star!
            with make_server(0, progress_dir=progress_dir) as server2:
                threading.Thread(target=server2.serve_forever, daemon=True).start()
                try:
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch(channel='msedge', headless=True)
                        page = browser.new_page(viewport={'width': 1280, 'height': 800})
                        errors = []
                        page.on('pageerror', lambda err: errors.append(str(err)))
                        page.goto(f'http://127.0.0.1:{server2.server_port}/')
                        expect(page.locator('#recent-list')).to_contain_text('sample.pdf')
                        page.locator('#file').set_input_files({'name': 'sample.pdf', 'mimeType': 'application/pdf', 'buffer': pdf_bytes})
                        expect(page.locator('#source img')).to_have_attribute('alt', '第 2 页原文')
                        expect(page.locator('#star-page')).to_have_attribute('aria-pressed', 'true')
                        expect(page.locator('#translated .overlay')).to_contain_text('微软：测试预测')
                        expect(page.locator('#translation-lang')).to_contain_text('微软翻译')
                        assert not errors, errors
                        browser.close()
                        print('Browser AI config, free translation, inline math, and cross-restart persistence UI test passed.')
                finally:
                    server2.shutdown()
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()


if __name__ == '__main__':
    run()
