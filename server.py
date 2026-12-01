import argparse
import base64
import binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit, parse_qs
import webbrowser

import ai
from tutor import AppError, describe_pdf, inspect_pdf, mask_image_regions, render_page, render_thumbnails, search_pdf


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
DEFAULT_PORT = 28642
DEFAULT_PROGRESS_DIR = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'PDFSlideTutor' / 'progress'
_PROGRESS_LOCK = threading.Lock()
_KEY_RE = re.compile(r'^[0-9a-f]{64}$')


def _validate_doc_key(key):
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise AppError('文档标识无效。')
    return key


def _load_progress(progress_dir, key):
    if not progress_dir:
        return None
    key = _validate_doc_key(key)
    path = progress_dir / f'{key}.json'
    with _PROGRESS_LOCK:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
    return data if isinstance(data, dict) else None


def _save_progress(progress_dir, payload):
    if not progress_dir:
        return
    key = _validate_doc_key(payload.get('key'))
    page = payload.get('page', 1)
    total = payload.get('total', 0)
    name = payload.get('name', 'PDF')
    pages = payload.get('pages', [])
    toc = payload.get('toc', [])
    updated_at = payload.get('updatedAt', 0)
    if type(page) is not int or page < 1 or type(total) is not int or total < 0:
        raise AppError('学习进度页码无效。')
    if not isinstance(name, str) or not isinstance(pages, list) or not isinstance(toc, list):
        raise AppError('学习进度格式无效。')
    record = {
        'key': key,
        'name': name[:300],
        'total': total,
        'page': page,
        'pages': pages,
        'toc': toc,
        'updatedAt': updated_at if isinstance(updated_at, (int, float)) else 0,
    }
    path = progress_dir / f'{key}.json'
    with _PROGRESS_LOCK:
        progress_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)


def _delete_progress(progress_dir, key):
    if not progress_dir:
        return
    key = _validate_doc_key(key)
    path = progress_dir / f'{key}.json'
    with _PROGRESS_LOCK:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _list_library(progress_dir):
    if not progress_dir or not progress_dir.is_dir():
        return []
    docs = []
    with _PROGRESS_LOCK:
        files = list(progress_dir.glob('*.json'))
    for item in files:
        if not _KEY_RE.fullmatch(item.stem):
            continue
        try:
            data = json.loads(item.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        pages = data.get('pages') if isinstance(data.get('pages'), list) else []
        docs.append({
            'key': item.stem,
            'name': data.get('name') or 'PDF',
            'page': data.get('page') or 1,
            'total': data.get('total') or '?',
            'pagesCount': len(pages),
            'updatedAt': data.get('updatedAt') or 0,
        })
    docs.sort(key=lambda d: d['updatedAt'], reverse=True)
    return docs[:5]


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
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == '/favicon.ico':
            self.send_response(204)
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.end_headers()
            return
        if path == '/api/ai/config':
            return self.json(200, ai.get_config_status())
        if path == '/api/library':
            return self.json(200, {'docs': _list_library(getattr(self.server, 'progress_dir', None))})
        if path == '/api/progress':
            try:
                key = parse_qs(parsed.query).get('key', [''])[0]
                return self.json(200, {'doc': _load_progress(getattr(self.server, 'progress_dir', None), key)})
            except AppError as exc:
                return self.json(400, {'error': str(exc)})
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
        if path.path not in ('/api/document', '/api/meta', '/api/thumbnails', '/api/search', '/api/page', '/api/explain', '/api/translate', '/api/lecture', '/api/ai/connect', '/api/ai/config', '/api/ai/clear-key', '/api/progress', '/api/progress/delete'):
            return self.json(404, {'error':'找不到该接口。'})
        if path.path == '/api/lecture':
            return self.lecture()
        if path.path in ('/api/progress', '/api/progress/delete'):
            try:
                pdir = getattr(self.server, 'progress_dir', None)
                if path.path == '/api/progress':
                    _save_progress(pdir, self.read_json(32 * 1024 * 1024))
                else:
                    _delete_progress(pdir, self.read_json(4096).get('key', ''))
                return self.json(200, {'ok': True})
            except AppError as exc:
                return self.json(400, {'error': str(exc)})
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                print(f'Internal error: {type(exc).__name__}', flush=True)
                return self.json(500, {'error':'保存学习进度时发生内部错误。'})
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
                    translations, used_engine = ai.translate_regions(page, query.get('lang', ['简体中文'])[0], query.get('engine', ['auto'])[0])
                    ocr_regions = [r for r in page['regions'] if r.get('ocr')]
                    clean_image = mask_image_regions(page['clean'], ocr_regions) if ocr_regions else page['clean']
                    output = {
                        'image': clean_image,
                        'engine': used_engine,
                        'ocrCount': len(ocr_regions),
                        'regions': [dict(r, translated=translations[r['id']]) for r in page['regions']],
                    }
                else:
                    output = {'image':page['image'], 'regions':len(page['regions']), 'images':page.get('images', 0)}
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


class LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != 'nt'


def make_server(port, progress_dir=None):
    server = LocalHTTPServer(('127.0.0.1', port), Handler)
    server.progress_dir = Path(progress_dir) if progress_dir else None
    return server


def _open_default_server(requested_port, progress_dir):
    if requested_port is not None:
        return make_server(requested_port, progress_dir=progress_dir)
    try:
        return make_server(DEFAULT_PORT, progress_dir=progress_dir)
    except OSError:
        return make_server(0, progress_dir=progress_dir)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=None)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    with _open_default_server(args.port, DEFAULT_PROGRESS_DIR) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f'PDF Slide Tutor: {url}\nClose this window to stop.', flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
