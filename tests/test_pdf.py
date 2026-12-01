import unittest
import pymupdf as fitz


def sample():
    with fitz.open() as doc:
        for text in ('Learning from data', 'Test the prediction'):
            page = doc.new_page(width=640, height=360)
            page.draw_rect(fitz.Rect(20, 20, 620, 340), color=(0, .5, .3))
            page.insert_text((42, 62), text, fontsize=24)
        return doc.tobytes()


class DocumentTests(unittest.TestCase):
    def test_pdf_metadata_thumbnails_search(self):
        from tutor import inspect_pdf, render_thumbnails, search_pdf
        data = sample()
        meta = inspect_pdf(data)
        self.assertEqual(meta['total'], 2)
        self.assertEqual(meta['toc'], [])
        thumbs = render_thumbnails(data, 1, 2)
        self.assertEqual([item['page'] for item in thumbs['items']], [1, 2])
        self.assertTrue(all(item['image'].startswith('data:image/jpeg;base64,') for item in thumbs['items']))
        result = search_pdf(data, 'prediction')
        self.assertEqual(result['matches'][0]['page'], 2)
        self.assertEqual(result['matches'][0]['count'], 1)
    def test_read_and_prepare_translation_of_second_page(self):
        from tutor import render_page, describe_pdf
        data = sample()
        self.assertEqual(describe_pdf(data), 2)
        page = render_page(data, 2, cleaned=True)
        self.assertEqual([a['text'] for a in page['regions']], ['Test the prediction'])
        region = page['regions'][0]
        self.assertAlmostEqual(region['x'], 42/640)
        self.assertGreater(region['w'], .2)
        self.assertNotEqual(page['image'], page['clean'])
        self.assertTrue(page['image'].startswith('data:image/jpeg;base64,'))

    def test_invalid_pdf(self):
        from tutor import describe_pdf, AppError
        with self.assertRaises(AppError):
            describe_pdf(b'not a PDF')

    def test_embedded_image_crops_and_masking(self):
        import base64
        from tutor import mask_image_regions, render_page

        with fitz.open() as img_doc:
            img_page = img_doc.new_page(width=240, height=120)
            img_page.draw_rect(img_page.rect, color=(0.88, 0.94, 0.99), fill=(0.88, 0.94, 0.99))
            img_page.insert_text((30, 70), 'Cell Diagram', fontsize=24, color=(0.05, 0.05, 0.05))
            raster = img_page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)

        with fitz.open() as doc:
            page = doc.new_page(width=640, height=360)
            page.insert_text((42, 48), 'Slide Title', fontsize=20)
            page.insert_image(fitz.Rect(100, 90, 460, 270), pixmap=raster)
            pdf_bytes = doc.tobytes()

        preview = render_page(pdf_bytes, 1, cleaned=False)
        self.assertEqual(preview['images'], 1)
        self.assertEqual([r['text'] for r in preview['regions']], ['Slide Title'])

        cleaned = render_page(pdf_bytes, 1, cleaned=True)
        self.assertEqual(cleaned['images'], 1)
        self.assertEqual(len(cleaned['image_crops']), 1)
        crop = cleaned['image_crops'][0]
        self.assertTrue(crop['image'].startswith('data:image/png;base64,'))
        self.assertGreater(crop['w'], 0.5)
        self.assertGreater(crop['h'], 0.45)

        ocr_box = {'x': 140 / 640, 'y': 140 / 360, 'w': 180 / 640, 'h': 50 / 360}
        masked_uri = mask_image_regions(cleaned['clean'], [ocr_box])
        self.assertTrue(masked_uri.startswith('data:image/jpeg;base64,'))
        raw = base64.b64decode(masked_uri.split(',', 1)[1])
        pix = fitz.Pixmap(raw)
        center = pix.pixel(int((ocr_box['x'] + ocr_box['w'] / 2) * pix.width), int((ocr_box['y'] + ocr_box['h'] / 2) * pix.height))
        # Filled with light-blue diagram background rather than dark text pixels.
        self.assertGreater(center[0], 190)
        self.assertGreater(center[1], 210)
        self.assertGreater(center[2], 225)

    def test_scanned_page_without_text_layer_produces_full_crop(self):
        from tutor import render_page

        with fitz.open() as doc:
            page = doc.new_page(width=640, height=360)
            page.draw_rect(fitz.Rect(40, 40, 600, 320), color=(0.1, 0.1, 0.1), fill=(0.98, 0.98, 0.98))
            page.draw_line((80, 120), (300, 120), color=(0, 0, 0), width=4)
            pdf_bytes = doc.tobytes()

        cleaned = render_page(pdf_bytes, 1, cleaned=True)
        self.assertEqual(cleaned['regions'], [])
        self.assertIn('clean', cleaned)
        self.assertEqual(len(cleaned['image_crops']), 1)
        self.assertAlmostEqual(cleaned['image_crops'][0]['w'], 1.0, places=2)
        self.assertAlmostEqual(cleaned['image_crops'][0]['h'], 1.0, places=2)
