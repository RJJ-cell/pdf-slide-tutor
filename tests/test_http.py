import json
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from test_pdf import sample


class HTTPTests(unittest.TestCase):
    def test_pdf_api_and_static_allowlist(self):
        from server import make_server
        with make_server(0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f'http://127.0.0.1:{server.server_port}'
                with urlopen(origin + '/') as reply:
                    self.assertIn(b'id="lecture"', reply.read())
                with self.assertRaises(HTTPError) as fail:
                    urlopen(origin + '/ai.py')
                self.assertEqual(fail.exception.code, 404)
                fail.exception.close()
                with urlopen(Request(origin + '/api/document', data=sample(), headers={'Origin':origin, 'Content-Type':'application/pdf'})) as reply:
                    self.assertEqual(json.load(reply), {'total':2})
                with self.assertRaises(HTTPError) as fail:
                    urlopen(Request(origin + '/api/document', data=sample(), headers={'Origin':'https://example.com', 'Content-Type':'application/pdf'}))
                self.assertEqual(fail.exception.code, 403)
                fail.exception.close()
            finally:
                server.shutdown()
                thread.join()
