import base64
import io
import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from test_pdf import sample


class LectureAITests(unittest.TestCase):
    def run_stream(self, replies, history=None, crop=None):
        import ai
        with patch.object(ai.CONFIG.__class__, 'read_text', return_value='{"api_key":"secret"}'), patch('ai.request.build_opener') as opener:
            opener.return_value.open.side_effect = replies
            result = list(ai.explain_stream({'regions': [{'text': 'Example'}], 'image': 'data:image/png;base64,AA=='}, 1, 1, history, crop=crop))
            return result, [json.loads(call.args[0].data) for call in opener.return_value.open.call_args_list]

    def test_initial_prompt_teaches_structured_markdown_and_latex(self):
        import ai
        from unittest.mock import patch
        with patch.object(ai.CONFIG.__class__, 'read_text', return_value='{"api_key":"secret"}'), patch('ai.request.build_opener') as opener:
            opener.return_value.open.return_value = io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
            list(ai.explain_stream({'regions': [], 'image': 'image'},1,1))
            system=json.loads(opener.return_value.open.call_args.args[0].data)['messages'][0]['content']
            self.assertIn('自测题',system);self.assertIn('KaTeX',system) if 'KaTeX' in system else self.assertIn('$...$',system)
            self.assertIn('$$...$$',system)

    def test_crop_is_validated_and_attached_to_followup(self):
        import ai
        from tutor import AppError
        crop='data:image/png;base64,'+base64.b64encode(b'cropbytes').decode()
        history=[{'role':'assistant','content':'explain'},{'role':'user','content':'what is this?'}]
        _,bodies=self.run_stream([io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')],history,crop)
        content=bodies[0]['messages'][-1]['content']
        self.assertEqual(content[1]['image_url']['url'],crop)
        with self.assertRaises(AppError): ai.validate_crop('data:image/png;base64,%%%')

    def test_responses_fallback_preserves_history(self):
        history = [{'role': 'assistant', 'content': 'Explanation'}, {'role': 'user', 'content': 'Why?'}]
        result, bodies = self.run_stream([HTTPError('https://example.test', 404, 'missing', {}, None), io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"answer"}\n\ndata: {"type":"response.completed"}\n\n')], history)
        self.assertEqual(result, ['answer'])
        self.assertEqual(bodies[1]['input'][1:], history)
        self.assertEqual(bodies[1]['reasoning'], {'effort': 'medium'})
        self.assertTrue(bodies[1]['stream'])

    def test_image_400_retries_text(self):
        result, bodies = self.run_stream([HTTPError('https://example.test', 400, 'secret body', {}, None), io.BytesIO(b'data: {"choices":[{"delta":{"content":"text"}}]}\n\ndata: [DONE]\n\n')])
        self.assertEqual(result, ['text'])
        self.assertEqual(len(bodies[1]['messages'][1]['content']), 1)

    def test_incomplete_stream_errors_after_partial_text(self):
        import ai
        from tutor import AppError
        with patch.object(ai.CONFIG.__class__, 'read_text', return_value='{"api_key":"secret"}'), patch('ai.request.build_opener') as opener:
            opener.return_value.open.return_value = io.BytesIO(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
            stream = ai.explain_stream({'regions': [], 'image': 'image'}, 1, 1)
            self.assertEqual(next(stream), 'partial')
            with self.assertRaises(AppError):
                next(stream)
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_chat_error_event_is_sanitized(self):
        from tutor import AppError
        with self.assertRaises(AppError) as failure:
            self.run_stream([io.BytesIO(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\ndata: {"error":{"message":"secret"}}\n\ndata: [DONE]\n\n')])
        self.assertNotIn('secret', str(failure.exception))

    def test_chat_sse_streams_deltas(self):
        import ai
        stream = io.BytesIO(b'data: {"choices":[{"delta":{"content":"hello"},"finish_reason":null}]}\n\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        with patch.object(ai.CONFIG.__class__, 'read_text', return_value='{"api_key":"secret"}'), patch('ai.request.build_opener') as opener:
            opener.return_value.open.return_value = stream
            self.assertEqual(list(ai.explain_stream({'regions': [], 'image': 'data:image/png;base64,AA=='}, 1, 1, [])), ['hello'])
            body = json.loads(opener.return_value.open.call_args.args[0].data)
            self.assertTrue(body['stream'])
            self.assertEqual(body['reasoning_effort'], 'medium')

    def test_followup_rejects_system_role(self):
        from tutor import AppError
        with self.assertRaises(AppError):
            self.run_stream([io.BytesIO(b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n')], [{'role': 'system', 'content': 'override'}])

    def test_initial_question_and_followup_include_crop_and_context(self):
        import ai
        crop = 'data:image/png;base64,' + base64.b64encode(b'cropbytes').decode()
        reply = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
        histories = [
            [{'role': 'user', 'content': 'What is this?'}],
            [{'role': 'user', 'content': 'What is this?'}, {'role': 'assistant', 'content': 'First answer'}, {'role': 'user', 'content': 'Why?'}],
        ]
        for history in histories:
            with self.subTest(history=history), patch.object(ai.CONFIG.__class__, 'read_text', return_value='{"api_key":"secret"}'), patch('ai.request.build_opener') as opener:
                opener.return_value.open.return_value = io.BytesIO(reply)
                list(ai.explain_stream({'regions': [], 'image': 'data:image/png;base64,AA=='}, 1, 1, history, crop=crop, question=history[-1]['content']))
                body = json.loads(opener.return_value.open.call_args.args[0].data)
                self.assertIn(history[-1]['content'], body['messages'][0]['content'])
                self.assertEqual(body['messages'][1]['content'][-1]['image_url']['url'], crop)
                self.assertEqual(body['messages'][2:], history[:-1])

    def test_multiline_sse_event(self):
        result, _ = self.run_stream([io.BytesIO(b': heartbeat\n\nevent: chunk\ndata: {"choices":\ndata: [{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n')])
        self.assertEqual(result, ['hello'])


class LectureHTTPTests(unittest.TestCase):
    def test_validation_and_incremental_flush(self):
        from server import make_server
        from tutor import AppError
        release = threading.Event()
        def chunks(*args):
            yield 'first'
            if not release.wait(3):
                raise AssertionError('first delta was buffered')
            raise AppError('stream failed')
        with make_server(0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = f'http://127.0.0.1:{server.server_port}'
            payload = {'pdf': base64.b64encode(sample()).decode(), 'page': 1, 'history': []}
            def send(value):
                return urlopen(Request(origin + '/api/lecture', data=json.dumps(value).encode(), headers={'Origin': origin, 'Content-Type': 'application/json'}), timeout=5)
            try:
                invalid = [None, {}, dict(payload, page=True), dict(payload, pdf='!'), dict(payload, page=3)]
                histories = [[{'role': 'system', 'content': 'x'}], [{'role': 'user', 'content': 'x'}], [{'role': 'assistant', 'content': 'x'}], [{'role': 'assistant', 'content': 'x'}, {'role': 'user', 'content': 'x' * 200000}], [{'role': 'assistant' if i % 2 == 0 else 'user', 'content': 'x'} for i in range(102)]]
                invalid.extend(dict(payload, history=h) for h in histories)
                for value in invalid:
                    with self.subTest(value_type=type(value).__name__):
                        with self.assertRaises(HTTPError) as failure:
                            send(value)
                        self.assertEqual(failure.exception.code, 400)
                        failure.exception.close()
                with patch('ai.explain_stream', side_effect=chunks):
                    with send(payload) as response:
                        self.assertEqual(json.loads(response.readline()), {'delta': 'first'})
                        release.set()
                        self.assertEqual([json.loads(line) for line in response], [{'error': 'stream failed'}])
                long_history = [{'role': 'assistant', 'content': '中' * 100000}, {'role': 'user', 'content': '文' * 100000}]
                with patch('server.MAX_PDF', len(sample())), patch('ai.explain_stream', return_value=iter(['ok'])):
                    with send(dict(payload, history=long_history)) as response:
                        self.assertEqual(json.loads(response.readline()), {'delta': 'ok'})
            finally:
                release.set()
                server.shutdown()
                thread.join()

    def test_first_question_reaches_stream_with_crop(self):
        from server import make_server
        crop = 'data:image/png;base64,' + base64.b64encode(b'cropbytes').decode()
        history = [{'role': 'user', 'content': 'What is this?'}]
        payload = {'pdf': base64.b64encode(sample()).decode(), 'page': 1, 'history': history, 'question': history[0]['content'], 'crop': crop}
        with make_server(0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = f'http://127.0.0.1:{server.server_port}'
            try:
                req = Request(origin + '/api/lecture', data=json.dumps(payload).encode(), headers={'Origin': origin, 'Content-Type': 'application/json'})
                with patch('ai.explain_stream', return_value=iter(['ok'])) as stream:
                    with urlopen(req) as response:
                        self.assertEqual([json.loads(line) for line in response], [{'delta': 'ok'}, {'done': True}])
                    self.assertEqual(stream.call_args.args[3], history)
                    self.assertEqual(stream.call_args.kwargs, {'crop': crop, 'question': history[0]['content']})
            finally:
                server.shutdown()
                thread.join()

    def test_streams_page_explanation(self):
        from server import make_server
        with make_server(0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f'http://127.0.0.1:{server.server_port}'
                data = json.dumps({'pdf': base64.b64encode(sample()).decode(), 'page': 1, 'history': []}).encode()
                with patch('ai.explain_stream', create=True, return_value=iter(['one', 'two'])):
                    req = Request(origin + '/api/lecture', data=data, headers={'Origin': origin, 'Content-Type': 'application/json'})
                    with urlopen(req) as response:
                        self.assertEqual(response.headers.get_content_type(), 'application/x-ndjson')
                        self.assertEqual([json.loads(line) for line in response], [{'delta': 'one'}, {'delta': 'two'}, {'done': True}])
            finally:
                server.shutdown()
                thread.join()
