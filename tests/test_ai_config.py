import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ai
from server import make_server
from tutor import AppError


class AIConfigUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / 'ai.json'
        self._patch_cfg = patch.object(ai, 'CONFIG', self.cfg_path)
        self._patch_cfg.start()
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()

    def tearDown(self):
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()
        self._patch_cfg.stop()
        self._tmp.cleanup()

    def test_normalize_base_url(self):
        self.assertEqual(ai.normalize_base_url('https://api.openai.com/v1/'), 'https://api.openai.com/v1')
        self.assertEqual(ai.normalize_base_url('http://127.0.0.1:11434/v1/'), 'http://127.0.0.1:11434/v1')
        self.assertEqual(ai.normalize_base_url('http://localhost:8000/v1'), 'http://localhost:8000/v1')
        with self.assertRaises(AppError):
            ai.normalize_base_url('http://api.openai.com/v1')
        with self.assertRaises(AppError):
            ai.normalize_base_url('')

    def test_list_models_and_key_redaction(self):
        seen_requests = []

        class Opener:
            def open(self, req, timeout):
                seen_requests.append(req)
                return io.BytesIO(json.dumps({
                    'object': 'list',
                    'data': [{'id': 'gpt-4o'}, {'id': 'claude-3-7-sonnet'}, {'id': 'gpt-4o'}],
                }).encode())

        with patch.object(ai.request, 'build_opener', return_value=Opener()):
            result = ai.list_models('https://api.example.com/v1/', 'sk-secret-value-9999')
        self.assertEqual(result['models'], ['claude-3-7-sonnet', 'gpt-4o'])
        self.assertFalse(result['used_saved_key'])
        self.assertEqual(seen_requests[0].full_url, 'https://api.example.com/v1/models')
        self.assertEqual(seen_requests[0].get_header('Authorization'), 'Bearer sk-secret-value-9999')

        class FailOpener:
            def open(self, req, timeout):
                raise HTTPError(req.full_url, 401, 'sk-secret-value-9999', {}, None)

        with patch.object(ai.request, 'build_opener', return_value=FailOpener()):
            with self.assertRaises(AppError) as ctx:
                ai.list_models('https://api.example.com/v1', 'sk-secret-value-9999')
        self.assertNotIn('sk-secret-value-9999', str(ctx.exception))

    def test_local_vs_session_persistence(self):
        status = ai.save_config('https://api.example.com/v1/', 'sk-local-12345678', 'gpt-4o', save_api_key=True)
        self.assertTrue(status['configured'])
        self.assertTrue(status['has_saved_key'])
        self.assertTrue(status['save_api_key'])
        self.assertNotIn('12345678', status['key_hint'])
        on_disk = json.loads(self.cfg_path.read_text(encoding='utf-8'))
        self.assertEqual(on_disk['api_key'], 'sk-local-12345678')
        self.assertEqual(on_disk['model'], 'gpt-4o')

        # Switch to session-only: removes api_key from disk, keeps in session memory
        status = ai.save_config('https://api.example.com/v1', 'sk-session-87654321', 'deepseek-chat', save_api_key=False)
        self.assertTrue(status['configured'])
        self.assertFalse(status['has_saved_key'])
        self.assertTrue(status['has_session_key'])
        self.assertFalse(status['save_api_key'])
        on_disk = json.loads(self.cfg_path.read_text(encoding='utf-8'))
        self.assertNotIn('api_key', on_disk)
        self.assertEqual(on_disk['model'], 'deepseek-chat')
        self.assertEqual(ai._resolve_credentials(), ('https://api.example.com/v1', 'sk-session-87654321', 'deepseek-chat'))

        # Simulate process restart: _SESSION cleared -> key is gone, base_url & model remain
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()
        status_after_restart = ai.get_config_status()
        self.assertFalse(status_after_restart['configured'])
        self.assertEqual(status_after_restart['base_url'], 'https://api.example.com/v1')
        self.assertEqual(status_after_restart['model'], 'deepseek-chat')
        with self.assertRaises(AppError):
            ai._resolve_credentials()

    def test_clear_saved_key(self):
        ai.save_config('https://api.example.com/v1', 'sk-local-12345678', 'gpt-4o', save_api_key=True)
        status = ai.clear_saved_key()
        self.assertFalse(status['configured'])
        self.assertFalse(status['has_saved_key'])
        on_disk = json.loads(self.cfg_path.read_text(encoding='utf-8'))
        self.assertNotIn('api_key', on_disk)

    def test_free_google_and_microsoft_translation_and_auto_fallback(self):
        page = {'regions': [{'id': 0, 'text': 'Learning from data'}, {'id': 1, 'text': 'Test the prediction'}]}

        with patch.object(ai, '_microsoft_translate_text', return_value='从数据中学习\n测试预测') as ms_fn, \
             patch.object(ai, '_google_translate_text', return_value='谷歌1\n谷歌2') as gg_fn:
            # No API key + auto -> tries Microsoft first
            res, used = ai.translate_regions(page, '简体中文', 'auto')
            self.assertEqual(used, 'microsoft')
            self.assertEqual(res, {0: '从数据中学习', 1: '测试预测'})
            ms_fn.assert_called_once()
            gg_fn.assert_not_called()

        # No API key + auto when Microsoft fails -> falls back to Google
        with patch.object(ai, '_microsoft_translate_text', side_effect=AppError('ms down')), \
             patch.object(ai, '_google_translate_text', return_value='从数据中学习\n测试预测'):
            res, used = ai.translate_regions(page, '简体中文', 'auto')
            self.assertEqual(used, 'google')
            self.assertEqual(res, {0: '从数据中学习', 1: '测试预测'})

        # Explicit Google when API key IS configured -> uses Google directly
        ai.save_config('https://api.example.com/v1', 'sk-local-12345678', 'gpt-4o', save_api_key=True)
        with patch.object(ai, '_google_translate_text', side_effect=lambda text, code: 'line1' if '\n' in text else f'T:{text}'):
            # Mismatched newline count triggers safe per-item fallback
            res, used = ai.translate_regions(page, '简体中文', 'google')
            self.assertEqual(used, 'google')
            self.assertEqual(res, {0: 'T:Learning from data', 1: 'T:Test the prediction'})


class AIConfigHTTPTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / 'ai.json'
        self._patch_cfg = patch.object(ai, 'CONFIG', self.cfg_path)
        self._patch_cfg.start()
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()

    def tearDown(self):
        with ai._CONFIG_LOCK:
            ai._SESSION.clear()
        self._patch_cfg.stop()
        self._tmp.cleanup()

    def test_http_endpoints_and_origin_protection(self):
        class Opener:
            def open(self, req, timeout):
                return io.BytesIO(json.dumps({'data': [{'id': 'model-b'}, {'id': 'model-a'}]}).encode())

        with make_server(0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = f'http://127.0.0.1:{server.server_port}'
            try:
                with urlopen(origin + '/api/ai/config') as resp:
                    initial = json.load(resp)
                self.assertFalse(initial['configured'])

                # Cross-origin POST rejected
                with self.assertRaises(HTTPError) as fail:
                    urlopen(Request(origin + '/api/ai/config', data=b'{}', headers={'Origin': 'https://evil.test', 'Content-Type': 'application/json'}))
                self.assertEqual(fail.exception.code, 403)
                fail.exception.close()

                with patch.object(ai.request, 'build_opener', return_value=Opener()):
                    req = Request(
                        origin + '/api/ai/connect',
                        data=json.dumps({'base_url': 'https://api.example.com/v1', 'api_key': 'sk-http-1234567890'}).encode(),
                        headers={'Origin': origin, 'Content-Type': 'application/json'},
                    )
                    with urlopen(req) as resp:
                        models_res = json.load(resp)
                    self.assertEqual(models_res['models'], ['model-a', 'model-b'])

                save_req = Request(
                    origin + '/api/ai/config',
                    data=json.dumps({
                        'base_url': 'https://api.example.com/v1',
                        'api_key': 'sk-http-1234567890',
                        'model': 'model-b',
                        'save_api_key': True,
                    }).encode(),
                    headers={'Origin': origin, 'Content-Type': 'application/json'},
                )
                with urlopen(save_req) as resp:
                    saved = json.load(resp)
                self.assertTrue(saved['configured'])
                self.assertEqual(saved['model'], 'model-b')
                self.assertNotIn('sk-http-1234567890', json.dumps(saved))

                # Connect again without sending api_key -> reuses saved key
                with patch.object(ai.request, 'build_opener', return_value=Opener()):
                    req2 = Request(
                        origin + '/api/ai/connect',
                        data=json.dumps({'base_url': 'https://api.example.com/v1', 'api_key': ''}).encode(),
                        headers={'Origin': origin, 'Content-Type': 'application/json'},
                    )
                    with urlopen(req2) as resp:
                        models_res2 = json.load(resp)
                    self.assertTrue(models_res2['used_saved_key'])

                clear_req = Request(
                    origin + '/api/ai/clear-key',
                    data=b'{}',
                    headers={'Origin': origin, 'Content-Type': 'application/json'},
                )
                with urlopen(clear_req) as resp:
                    cleared = json.load(resp)
                self.assertFalse(cleared['configured'])
            finally:
                server.shutdown()
                thread.join()

    def test_progress_disk_persistence_and_validation(self):
        doc_key = 'a' * 64
        with TemporaryDirectory() as pdir, make_server(0, progress_dir=pdir) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = f'http://127.0.0.1:{server.server_port}'
            try:
                with self.assertRaises(HTTPError) as bad_key:
                    urlopen(origin + '/api/progress?key=../etc/passwd')
                self.assertEqual(bad_key.exception.code, 400)
                bad_key.exception.close()

                payload = {
                    'key': doc_key,
                    'name': 'lecture.pdf',
                    'total': 10,
                    'page': 4,
                    'pages': [{'page': 4, 'messages': [{'role': 'assistant', 'content': '讲解'}], 'userNote': '重点', 'starred': True, 'translations': [['简体中文', {'image': 'img', 'engine': 'google', 'regions': []}]]}],
                    'toc': [],
                    'updatedAt': 123456,
                }
                req = Request(origin + '/api/progress', data=json.dumps(payload).encode(), headers={'Origin': origin, 'Content-Type': 'application/json'})
                with urlopen(req) as resp:
                    self.assertEqual(json.load(resp), {'ok': True})

                with urlopen(origin + f'/api/progress?key={doc_key}') as resp:
                    loaded = json.load(resp)['doc']
                self.assertEqual(loaded['page'], 4)
                self.assertEqual(loaded['name'], 'lecture.pdf')

                with urlopen(origin + '/api/library') as resp:
                    lib = json.load(resp)['docs']
                self.assertEqual(len(lib), 1)
                self.assertEqual(lib[0]['pagesCount'], 1)

                del_req = Request(origin + '/api/progress/delete', data=json.dumps({'key': doc_key}).encode(), headers={'Origin': origin, 'Content-Type': 'application/json'})
                with urlopen(del_req) as resp:
                    self.assertEqual(json.load(resp), {'ok': True})

                with urlopen(origin + f'/api/progress?key={doc_key}') as resp:
                    self.assertIsNone(json.load(resp)['doc'])
            finally:
                server.shutdown()
                thread.join()
