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


def run():
    class FakeOpener:
        def open(self, req, timeout):
            return io.BytesIO(json.dumps({
                'object': 'list',
                'data': [{'id': 'gpt-4o'}, {'id': 'claude-3-7-sonnet'}],
            }).encode())

    with TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / 'ai.json'
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()
        with patch.object(ai, 'CONFIG', cfg_path), patch.object(ai.request, 'build_opener', return_value=FakeOpener()):
            with make_server(0) as server:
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
                        assert not errors, errors
                        browser.close()
                        print('Browser AI config UI test passed.')
                finally:
                    server.shutdown()
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()


if __name__ == '__main__':
    run()
