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

                import ai
                import pymupdf as fitz
                from unittest.mock import patch

                with fitz.open() as img_doc:
                    ip = img_doc.new_page(width=200, height=100)
                    ip.draw_rect(ip.rect, color=(0.95, 0.95, 0.95), fill=(0.95, 0.95, 0.95))
                    ip.insert_text((20, 60), 'Diagram', fontsize=20)
                    raster = ip.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                with fitz.open() as doc:
                    page = doc.new_page(width=640, height=360)
                    page.insert_text((42, 48), 'Heading', fontsize=20)
                    page.insert_image(fitz.Rect(100, 100, 400, 250), pixmap=raster)
                    pdf_with_img = doc.tobytes()

                def fake_ask(system, content):
                    if isinstance(content, list):
                        return json.dumps({'regions': [{'text': 'Diagram', 'translated': '图表', 'x1': 100, 'y1': 200, 'x2': 600, 'y2': 700, 'lines': 1}]})
                    return json.dumps({'translations': [{'id': 0, 'text': '标题'}]})

                with patch.object(ai, '_has_configured_key', return_value=True), patch.object(ai, 'ask', side_effect=fake_ask):
                    req = Request(origin + '/api/translate?page=1&lang=%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87&engine=auto', data=pdf_with_img, headers={'Origin': origin, 'Content-Type': 'application/pdf'})
                    with urlopen(req) as reply:
                        body = json.load(reply)
                self.assertEqual(body['engine'], 'ai')
                self.assertEqual(body['ocrCount'], 1)
                self.assertEqual([r['translated'] for r in body['regions']], ['标题', '图表'])
            finally:
                server.shutdown()
                thread.join()
