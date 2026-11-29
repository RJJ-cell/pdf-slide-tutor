import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import ai


class ModelTests(TestCase):
    def check_payload(self, fallback):
        received = []

        class Provider:
            def open(self, req, timeout):
                payload = json.loads(req.data)
                received.append(payload)
                if req.full_url.endswith('/responses'):
                    return io.BytesIO(b'{"output":[{"content":[{"type":"output_text","text":"ok"}]}]}')
                if fallback:
                    raise HTTPError(req.full_url, 404, 'Not found', {}, None)
                return io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')

        with TemporaryDirectory(dir='D:/Hermes/cache/scratch') as folder:
            config = Path(folder) / 'ai.json'
            config.write_text('{"api_key":"test-key"}', encoding='utf-8')
            with patch.object(ai, 'CONFIG', config), patch.object(ai.request, 'build_opener', return_value=Provider()):
                self.assertEqual(ai.ask('System', 'Page'), 'ok')
        self.assertEqual(received[0]['model'], 'gpt-6.1-terra')
        self.assertEqual(received[0].get('reasoning_effort'), 'medium')
        if fallback:
            self.assertEqual(received[1]['model'], 'gpt-6.1-terra')
            self.assertEqual(received[1].get('reasoning'), {'effort':'medium'})

    def test_chat_uses_terra_with_medium_effort(self):
        self.check_payload(False)

    def test_responses_fallback_preserves_terra_and_medium_effort(self):
        self.check_payload(True)
