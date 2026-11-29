import base64
import threading

import pymupdf as fitz


class AppError(Exception):
    pass


PDF_LOCK = threading.RLock()  # MuPDF does not support concurrent access from Python threads.


def open_pdf(data):
    try:
        doc = fitz.open(stream=data, filetype='pdf')
    except (RuntimeError, ValueError):
        raise AppError('无法打开文件：请确认它是未损坏的 PDF。') from None
    if not doc.is_pdf or doc.needs_pass or not len(doc):
        doc.close()
        raise AppError('此文件不是可读取的 PDF，或需要先解除密码保护。')
    return doc


def describe_pdf(data):
    with PDF_LOCK, open_pdf(data) as doc:
        return len(doc)


def inspect_pdf(data):
    with PDF_LOCK, open_pdf(data) as doc:
        total = len(doc)
        toc = []
        for item in doc.get_toc(simple=True):
            if len(item) < 3:
                continue
            level, title, page_num = item[0], str(item[1] or '').strip(), item[2]
            if not title or not isinstance(page_num, int) or not 1 <= page_num <= total:
                continue
            toc.append({'level': max(1, min(6, int(level))), 'title': title, 'page': page_num})
            if len(toc) >= 500:
                break
        meta = doc.metadata or {}
        title = str(meta.get('title') or '').strip()
        return {'total': total, 'title': title, 'toc': toc}


def render_thumbnails(data, start=1, count=24):
    with PDF_LOCK, open_pdf(data) as doc:
        total = len(doc)
        if start < 1 or start > total:
            raise AppError('页码超出范围。')
        end = min(total, start + max(1, min(40, count)) - 1)
        items = []
        for number in range(start, end + 1):
            page = doc[number - 1]
            scale = min(0.6, 220 / max(1, page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = 'data:image/jpeg;base64,' + base64.b64encode(pix.tobytes('jpeg', jpg_quality=72)).decode('ascii')
            items.append({'page': number, 'image': image})
        return {'total': total, 'items': items}


def search_pdf(data, query, limit=60):
    needle = (query or '').strip()
    if not needle:
        return {'matches': [], 'total': 0}
    needle_low = needle.casefold()
    with PDF_LOCK, open_pdf(data) as doc:
        matches = []
        for index in range(len(doc)):
            text = doc[index].get_text('text') or ''
            normalized = ' '.join(text.split())
            if not normalized:
                continue
            low = normalized.casefold()
            pos = low.find(needle_low)
            if pos < 0:
                continue
            count = 0
            cursor = 0
            while True:
                found = low.find(needle_low, cursor)
                if found < 0:
                    break
                count += 1
                cursor = found + max(1, len(needle_low))
            left = max(0, pos - 28)
            right = min(len(normalized), pos + len(needle) + 52)
            snippet = ('…' if left > 0 else '') + normalized[left:right] + ('…' if right < len(normalized) else '')
            matches.append({'page': index + 1, 'count': count, 'snippet': snippet})
            if len(matches) >= limit:
                break
        return {'matches': matches, 'total': len(doc)}


def jpeg(page):
    scale = min(2.5, 1600 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    return 'data:image/jpeg;base64,' + base64.b64encode(pix.tobytes('jpeg', jpg_quality=87)).decode('ascii')


def render_page(data, number, cleaned=False):
    with PDF_LOCK, open_pdf(data) as doc:
        if not 1 <= number <= len(doc):
            raise AppError('页码超出范围。')
        page = doc[number - 1]
        bounds = page.rect
        regions, erase = [], []
        for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES, sort=True)['blocks']:
            for line in block.get('lines', []):
                spans = line['spans']
                text = ''.join(span['text'] for span in spans).strip()
                if not text:
                    continue
                box = (fitz.Rect(line['bbox']) * page.rotation_matrix) & bounds
                if box.is_empty or box.is_infinite:
                    continue
                span = max(spans, key=lambda item: len(item['text']))
                direction = fitz.Point(*line['dir']) * page.rotation_matrix - fitz.Point(0, 0) * page.rotation_matrix
                from math import atan2, degrees
                angle = round(degrees(atan2(direction.y, direction.x)), 2)
                regions.append(dict(id=len(regions), text=text, x=box.x0/bounds.width, y=box.y0/bounds.height,
                                    w=box.width/bounds.width, h=box.height/bounds.height,
                                    angle=angle, size=span['size']/bounds.width, color=f'#{span["color"] & 0xffffff:06x}',
                                    bold=bool(span['flags'] & 16)))
                # A thin slice through the baseline area removes text without grabbing adjacent lines.
                for item in spans:
                    rect = fitz.Rect(item['bbox'])
                    if abs(line['dir'][0]) > .99:
                        center = rect.y0 + rect.height * .59
                        rect.y0, rect.y1 = center - .2, center + .2
                    elif abs(line['dir'][1]) > .99:
                        center = rect.x0 + rect.width * .5
                        rect.x0, rect.x1 = center - .2, center + .2
                    erase.append(rect)
        result = dict(image=jpeg(page), width=bounds.width, height=bounds.height, regions=regions)
        if cleaned and regions:
            for rect in erase:
                page.add_redact_annot(rect, fill=False, cross_out=False)
            page.apply_redactions(images=0, graphics=0, text=0)
            result['clean'] = jpeg(page)
        return result
