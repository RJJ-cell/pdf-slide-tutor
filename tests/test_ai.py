import json
import os
import unittest


class AITests(unittest.TestCase):
    def test_translation_requires_every_region(self):
        from ai import translation_result
        from tutor import AppError
        with self.assertRaises(AppError):
            translation_result('{"translations":[{"id":0,"text":"是"}]}', {0, 1})
        self.assertEqual(translation_result('```json\n{"translations":[{"id":1,"text":"不是"},{"id":0,"text":"是"}]}\n```', {0, 1}), {0:'是', 1:'不是'})

    @unittest.skipUnless(os.getenv('LIVE_AI') == '1', 'live AI opt-in')
    def test_actual_provider_with_pdf_page(self):
        from ai import explain, translate
        from tutor import render_page
        from test_pdf import sample
        page = render_page(sample(), 2)
        notes = explain(page, 2, 2)
        self.assertRegex(notes, '[\u4e00-\u9fff]')
        result = translate(page, '简体中文')
        self.assertRegex(result[0], '[\u4e00-\u9fff]')
        print('LIVE explanation:', notes[:220], '| translation:', json.dumps(result, ensure_ascii=True))
