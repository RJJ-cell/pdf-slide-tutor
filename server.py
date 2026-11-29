import argparse
import base64
import binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import webbrowser

import ai
from tutor import AppError, describe_pdf, inspect_pdf, render_page, render_thumbnails, search_pdf


ROOT = Path(__file__).resolve().parent
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/theme.css': ('theme.css', 'text/css; charset=utf-8'),
          '/style.css': ('style.css', 'text/css; charset=utf-8'),
          '/vendor/katex/katex.min.js': ('vendor/katex/katex.min.js', 'text/javascript; charset=utf-8'),
          '/vendor/katex/katex.min.css': ('vendor/katex/katex.min.css', 'text/css; charset=utf-8')}
_KATEX_FONTS = ROOT / 'vendor' / 'katex' / 'fonts'
if _KATEX_FONTS.is_dir():
    for _font in _KATEX_FONTS.iterdir():
        if _font.is_file() and _font.suffix == '.woff2':
            STATIC[f'/vendor/katex/fonts/{_font.name}'] = (f'vendor/katex/fonts/{_font.name}', 'font/woff2')
MAX_PDF = 60 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, content, kind):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(content)

    def json(self, status, value):
        self.send_data(status, json.dumps(value, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def valid_host(self):
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

    def read_json(self, max_bytes=65536):
        try:
            size = int(self.headers.get('Content-Length', 0))
        except ValueError:
            raise AppError('请求大小无效。') from None
        if self.headers.get_content_type() != 'application/json' or not 0 <= size <= max_bytes:
            raise AppError('请求格式或大小无效。')
        if size == 0:
            return {}
        try:
            payload = json.loads(self.rfile.read(size))
        except ValueError:
            raise AppError('JSON 请求内容无效。') from None
        if not isinstance(payload, dict):
            raise AppError('请求内容必须为 JSON 对象。')
        return payload

    def do_GET(self):
        if not self.valid_host():
            return self.json(403, {'error':'请通过本机启动地址访问。'})
        path = urlsplit(self.path).path
        if path == '/favicon.ico':
            self.send_response(204)
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.end_headers()
            return
        if path == '/api/ai/config':
            return self.json(200, ai.get_config_status())
        item = STATIC.get(path)
        if item is None:
            return self.json(404, {'error':'找不到该资源。'})
        filename, kind = item
        self.send_data(200, (ROOT / filename).read_bytes(), kind)

    def do_POST(self):
        origin = f'http://127.0.0.1:{self.server.server_port}'
        if not self.valid_host() or self.headers.get('Origin') != origin:
            return self.json(403, {'error':'请求来源不是此本机页面。'})
        path = urlsplit(self.path)
        if path.path not in ('/api/document', '/api/meta', '/api/thumbnails', '/api/search', '/api/page', '/api/explain', '/api/translate', '/api/lecture', '/api/ai/connect', '/api/ai/config', '/api/ai/clear-key'):
            return self.json(404, {'error':'找不到该接口。'})
        if path.path == '/api/lecture':
            return self.lecture()
        if path.path in ('/api/ai/connect', '/api/ai/config', '/api/ai/clear-key'):
            try:
                if path.path == '/api/ai/clear-key':
                    if self.headers.get('Content-Length'):
                        self.read_json(4096)
                    output = ai.clear_saved_key()
                else:
                    payload = self.read_json()
                    if path.path == '/api/ai/connect':
                        output = ai.list_models(payload.get('base_url', ''), payload.get('api_key', ''))
                    else:
                        output = ai.save_config(
                            payload.get('base_url', ''),
                            payload.get('api_key', ''),
                            payload.get('model', ''),
                            bool(payload.get('save_api_key', True)),
                        )
                return self.json(200, output)
            except AppError as exc:
                return self.json(400, {'error':str(exc)})
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                print(f'Internal error: {type(exc).__name__}', flush=True)
                return self.json(500, {'error':'处理 AI 配置请求时发生内部错误。'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if self.headers.get_content_type() != 'application/pdf' or not 0 < size <= MAX_PDF:
                raise AppError('请选择不超过 60 MB 的 PDF 文件。')
            data = self.rfile.read(size)
            query = parse_qs(path.query)
            if path.path == '/api/document':
                output = {'total': describe_pdf(data)}
            elif path.path == '/api/meta':
                output = inspect_pdf(data)
            elif path.path == '/api/thumbnails':
                start_arg = query.get('start', ['1'])[0]
                count_arg = query.get('count', ['24'])[0]
                if not start_arg.isdecimal() or not count_arg.isdecimal() or len(start_arg) > 8 or len(count_arg) > 4:
                    raise AppError('缩略图参数不正确。')
                output = render_thumbnails(data, int(start_arg), int(count_arg))
            elif path.path == '/api/search':
                q = query.get('q', [''])[0]
                if len(q) > 200:
                    raise AppError('搜索关键词过长。')
                output = search_pdf(data, q)
            else:
                number_arg = query.get('page', ['1'])[0]
                if not number_arg.isdecimal() or len(number_arg) > 8:
                    raise AppError('页码不正确。')
                number = int(number_arg)
                page = render_page(data, number, cleaned=path.path == '/api/translate')
                if path.path == '/api/explain':
                    output = {'notes': ai.explain(page, number, describe_pdf(data))}
                elif path.path == '/api/translate':
                    translations = ai.translate(page, query.get('lang', ['简体中文'])[0])
                    output = {'image':page['clean'], 'regions':[dict(r, translated=translations[r['id']]) for r in page['regions']]}
                else:
                    output = {'image':page['image'], 'regions':len(page['regions'])}
        except AppError as exc:
            return self.json(400, {'error':str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f'Internal error: {type(exc).__name__}', flush=True)
            return self.json(500, {'error':'处理本页时发生内部错误，请重试或换一个 PDF。'})
        try:
            self.json(200, output)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Browser discarded the request (e.g. loaded another file).

    def log_message(self, *_):
        pass

    def lecture(self):
        try:
            size = int(self.headers.get('Content-Length', 0))
            if self.headers.get_content_type() != 'application/json' or not 0 < size <= ((MAX_PDF + 2) // 3 * 4 + 8_000_000):
                raise ValueError
            payload = json.loads(self.rfile.read(size))
            encoded, number, history = payload['pdf'], payload['page'], payload['history']
            question = payload.get('question', '')
            if not isinstance(encoded, str) or len(encoded) > (MAX_PDF + 2) // 3 * 4 or type(number) is not int or number < 1 or not isinstance(question,str) or len(question)>4000:
                raise ValueError
            data = base64.b64decode(encoded, validate=True)
            if not data or len(data) > MAX_PDF:
                raise ValueError
            history = ai.validate_history(history, allow_initial_question=bool(question))
            if question and (not history or history[-1]['role'] != 'user' or history[-1]['content'] != question):
                raise ValueError
            crop = ai.validate_crop(payload.get('crop'))
            total = describe_pdf(data)
            page = render_page(data, number)
        except (ValueError, TypeError, KeyError, binascii.Error, AppError):
            return self.json(400, {'error':'请求内容、PDF、页码或对话历史无效。'})
        except Exception:
            return self.json(500, {'error':'处理本页时发生内部错误。'})
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        def emit(value):
            self.wfile.write((json.dumps(value, ensure_ascii=False) + '\n').encode('utf-8'))
            self.wfile.flush()
        try:
            stream = ai.explain_stream(page, number, total, history, crop=crop, question=question) if crop or question else ai.explain_stream(page, number, total, history)
            for delta in stream:
                emit({'delta':delta})
            emit({'done':True})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except AppError as exc:
            emit({'error':str(exc)})
        except Exception:
            emit({'error':'AI 讲解时发生内部错误，请重试。'})


def make_server(port):
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    with make_server(args.port) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f'PDF Slide Tutor: {url}\nClose this window to stop.', flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
