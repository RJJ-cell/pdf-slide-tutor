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
