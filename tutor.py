import base64
import binascii
from math import atan2, degrees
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


MAX_IMAGE_CROPS = 6


def jpeg(page):
    scale = min(2.5, 1600 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    return 'data:image/jpeg;base64,' + base64.b64encode(pix.tobytes('jpeg', jpg_quality=87)).decode('ascii')


def _merge_boxes(boxes, pad_x, pad_y):
    merged = sorted(boxes, key=lambda r: r.get_area(), reverse=True)
    changed = True
    while changed and len(merged) > 1:
        changed = False
        next_merged = []
        while merged:
            cur = merged.pop(0)
            expanded = fitz.Rect(cur.x0 - pad_x, cur.y0 - pad_y, cur.x1 + pad_x, cur.y1 + pad_y)
            rest = []
            for other in merged:
                if expanded.intersects(other):
                    cur = cur | other
                    expanded = fitz.Rect(cur.x0 - pad_x, cur.y0 - pad_y, cur.x1 + pad_x, cur.y1 + pad_y)
                    changed = True
                else:
                    rest.append(other)
            next_merged.append(cur)
            merged = rest
        merged = next_merged
    merged.sort(key=lambda r: r.get_area(), reverse=True)
    return merged


def _extract_image_boxes(page, bounds):
    """Collect and merge non-trivial embedded raster image boxes in visual page coordinates."""
    page_area = max(1.0, bounds.get_area())
    fg_boxes, bg_boxes = [], []
    for info in page.get_image_info(xrefs=True):
        bbox = info.get('bbox')
        if not bbox:
            continue
        rect = (fitz.Rect(bbox) * page.rotation_matrix) & bounds
        if rect.is_empty or rect.is_infinite:
            continue
        if rect.width < max(16.0, bounds.width * 0.04) or rect.height < max(12.0, bounds.height * 0.03):
            continue
        area = rect.get_area()
        if area < page_area * 0.002:
            continue
        if area >= page_area * 0.88:
            bg_boxes.append(rect)
        else:
            fg_boxes.append(rect)
    pad_x, pad_y = bounds.width * 0.015, bounds.height * 0.015
    # Prefer foreground diagrams over a full-slide decorative background when both exist.
    candidates = _merge_boxes(fg_boxes, pad_x, pad_y) if fg_boxes else _merge_boxes(bg_boxes, pad_x, pad_y)
    return candidates[:MAX_IMAGE_CROPS]


def _has_visual_detail(pix):
    if pix.width < 8 or pix.height < 8 or pix.n < 3:
        return False
    samples = pix.samples
    stride = pix.stride
    n = pix.n
    step_x = max(1, pix.width // 48)
    step_y = max(1, pix.height // 48)
    min_luma = 255.0
    max_luma = 0.0
    for y in range(0, pix.height, step_y):
        row = y * stride
        for x in range(0, pix.width, step_x):
            off = row + x * n
            luma = 0.299 * samples[off] + 0.587 * samples[off + 1] + 0.114 * samples[off + 2]
            if luma < min_luma:
                min_luma = luma
            if luma > max_luma:
                max_luma = luma
            if max_luma - min_luma >= 18.0:
                return True
    return False


def _render_image_crops(page, bounds, crop_rects):
    crops = []
    for raw_rect in crop_rects:
        rect = fitz.Rect(raw_rect.x0 - 4.0, raw_rect.y0 - 4.0, raw_rect.x1 + 4.0, raw_rect.y1 + 4.0) & bounds
        if rect.is_empty or rect.width < 8 or rect.height < 8:
            continue
        long_side = max(rect.width, rect.height, 1.0)
        scale = max(2.5, min(6.0, 2000.0 / long_side))
        if rect.width * scale * rect.height * scale > 4_200_000:
            scale = (4_200_000 / max(1.0, rect.width * rect.height)) ** 0.5
        pix = page.get_pixmap(clip=rect, matrix=fitz.Matrix(scale, scale), alpha=False)
        if not _has_visual_detail(pix):
            continue
        png_bytes = pix.tobytes('png')
        if len(png_bytes) > 2_800_000:
            image_uri = 'data:image/jpeg;base64,' + base64.b64encode(pix.tobytes('jpeg', jpg_quality=92)).decode('ascii')
        else:
            image_uri = 'data:image/png;base64,' + base64.b64encode(png_bytes).decode('ascii')
        crops.append({
            'x': rect.x0 / bounds.width,
            'y': rect.y0 / bounds.height,
            'w': rect.width / bounds.width,
            'h': rect.height / bounds.height,
            'width': pix.width,
            'height': pix.height,
            'image': image_uri,
        })
    return crops


def _sample_border_bg(buf, width, height, stride, px0, py0, px1, py1):
    ring = []
    top_y0 = max(0, py0 - 2)
    bot_y1 = min(height, py1 + 2)
    left_x0 = max(0, px0 - 2)
    right_x1 = min(width, px1 + 2)
    step_x = max(1, (right_x1 - left_x0) // 24)
    step_y = max(1, (bot_y1 - top_y0) // 16)
    for y in range(top_y0, py0):
        row = y * stride
        for x in range(left_x0, right_x1, step_x):
            off = row + x * 3
            ring.append((buf[off], buf[off + 1], buf[off + 2]))
    for y in range(py1, bot_y1):
        row = y * stride
        for x in range(left_x0, right_x1, step_x):
            off = row + x * 3
            ring.append((buf[off], buf[off + 1], buf[off + 2]))
    for y in range(py0, py1, step_y):
        row = y * stride
        for x in range(left_x0, px0):
            off = row + x * 3
            ring.append((buf[off], buf[off + 1], buf[off + 2]))
        for x in range(px1, right_x1):
            off = row + x * 3
            ring.append((buf[off], buf[off + 1], buf[off + 2]))
    if not ring:
        for y in (py0, max(py0, py1 - 1)):
            row = y * stride
            for x in (px0, max(px0, px1 - 1)):
                off = row + x * 3
                ring.append((buf[off], buf[off + 1], buf[off + 2]))
    ring.sort(key=lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
    return ring[min(len(ring) - 1, int(len(ring) * 0.6))]


def mask_image_regions(clean_data_uri, ocr_regions):
    """Fill recognized image-text bounding boxes with their surrounding background color."""
    if not ocr_regions or not isinstance(clean_data_uri, str) or ',' not in clean_data_uri:
        return clean_data_uri
    payload = clean_data_uri.split(',', 1)[1]
    try:
        raw = base64.b64decode(payload, validate=True)
        pix = fitz.Pixmap(raw)
        if pix.n != 3 or pix.alpha:
            pix = fitz.Pixmap(fitz.csRGB, pix)
    except (ValueError, binascii.Error, RuntimeError):
        return clean_data_uri
    width, height, stride = pix.width, pix.height, pix.stride
    buf = bytearray(pix.samples)
    for r in ocr_regions:
        px0 = max(0, int(r['x'] * width) - 1)
        py0 = max(0, int(r['y'] * height) - 1)
        px1 = min(width, int((r['x'] + r['w']) * width) + 1)
        py1 = min(height, int((r['y'] + r['h']) * height) + 1)
        if px1 <= px0 or py1 <= py0:
            continue
        bg = _sample_border_bg(buf, width, height, stride, px0, py0, px1, py1)
        fill_row = bytes(bg) * (px1 - px0)
        row_bytes = (px1 - px0) * 3
        for y in range(py0, py1):
            off = y * stride + px0 * 3
            buf[off:off + row_bytes] = fill_row
    masked = fitz.Pixmap(fitz.csRGB, width, height, bytes(buf), False)
    return 'data:image/jpeg;base64,' + base64.b64encode(masked.tobytes('jpeg', jpg_quality=87)).decode('ascii')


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
        image_boxes = _extract_image_boxes(page, bounds)
        result = dict(image=jpeg(page), width=bounds.width, height=bounds.height, regions=regions, images=len(image_boxes))
        if cleaned:
            if erase:
                for rect in erase:
                    page.add_redact_annot(rect, fill=False, cross_out=False)
                page.apply_redactions(images=0, graphics=0, text=0)
                result['clean'] = jpeg(page)
            else:
                result['clean'] = result['image']
            crop_rects = image_boxes if image_boxes else ([bounds] if not regions else [])
            result['image_crops'] = _render_image_crops(page, bounds, crop_rects) if crop_rects else []
        return result
