import json
import os
import unittest
from unittest.mock import patch


class AITests(unittest.TestCase):
    def test_translation_requires_every_region(self):
        from ai import translation_result
        from tutor import AppError
        with self.assertRaises(AppError):
            translation_result('{"translations":[{"id":0,"text":"是"}]}', {0, 1})
        self.assertEqual(translation_result('```json\n{"translations":[{"id":1,"text":"不是"},{"id":0,"text":"是"}]}\n```', {0, 1}), {0:'是', 1:'不是'})

    def test_parse_vision_ocr_response_and_word_splitting(self):
        import ai
        crop = {'x': 0.2, 'y': 0.1, 'w': 0.6, 'h': 0.5, 'image': 'data:image/png;base64,AA=='}
        payload = json.dumps({
            'regions': [
                {'text': '核', 'translated': '细胞核', 'x1': 100, 'y1': 200, 'x2': 150, 'y2': 260, 'lines': 1, 'color': '#223344', 'bold': True},
                {'text': 'DNA\n二重らせん', 'translated': 'DNA\n双螺旋结构', 'x1': 0.5, 'y1': 0.6, 'x2': 0.9, 'y2': 0.85, 'lines': 2},
                {'text': '600 nm', 'translated': '600 nm', 'x1': 10, 'y1': 10, 'x2': 80, 'y2': 40, 'lines': 1},
            ]
        })
        parsed = ai._parse_vision_ocr_response(f'```json\n{payload}\n```', crop, 1000.0, 500.0)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]['translated'], '细胞核')
        self.assertAlmostEqual(parsed[0]['x'], 0.2 + 0.1 * 0.6)
        self.assertAlmostEqual(parsed[0]['y'], 0.1 + 0.2 * 0.5)
        self.assertFalse(parsed[0]['multiline'])
        self.assertTrue(parsed[0]['bold'])
        self.assertEqual(parsed[0]['color'], '#223344')
        self.assertTrue(parsed[1]['multiline'])
        self.assertAlmostEqual(parsed[1]['x'], 0.2 + 0.5 * 0.6)

        words = [
            {'text': 'ク', 'x': 0.10, 'y': 0.1, 'w': 0.02, 'h': 0.02},
            {'text': 'ロ', 'x': 0.125, 'y': 0.1, 'w': 0.02, 'h': 0.02},
            {'text': 'マ', 'x': 0.15, 'y': 0.1, 'w': 0.02, 'h': 0.02},
            {'text': '核', 'x': 0.40, 'y': 0.1, 'w': 0.02, 'h': 0.02},
        ]
        segs = ai._split_ocr_line_words(words)
        self.assertEqual([s['text'] for s in segs], ['クロマ', '核'])

    def test_translate_regions_combines_native_and_vision_ocr(self):
        import ai

        page = {
            'width': 1000.0,
            'height': 500.0,
            'regions': [
                {'id': 0, 'text': 'Slide Title', 'x': 0.05, 'y': 0.05, 'w': 0.3, 'h': 0.08, 'angle': 0, 'size': 0.03, 'color': '#000000', 'bold': True},
            ],
            'image_crops': [
                {'x': 0.2, 'y': 0.2, 'w': 0.6, 'h': 0.6, 'image': 'data:image/png;base64,AA=='},
            ],
        }

        def fake_ask(system, content):
            if isinstance(content, list):
                return json.dumps({
                    'regions': [
                        {'text': '細胞', 'translated': '细胞', 'x1': 100, 'y1': 100, 'x2': 180, 'y2': 160, 'lines': 1},
                        {'text': '動原体', 'translated': '着丝粒', 'x1': 500, 'y1': 300, 'x2': 620, 'y2': 360, 'lines': 1},
                    ]
                })
            return json.dumps({'translations': [{'id': 0, 'text': '幻灯片标题'}]})

        with patch.object(ai, '_has_configured_key', return_value=True), patch.object(ai, 'ask', side_effect=fake_ask):
            trans, engine = ai.translate_regions(page, '简体中文', 'auto')

        self.assertEqual(engine, 'ai')
        self.assertEqual(len(page['regions']), 3)
        self.assertEqual(trans[0], '幻灯片标题')
        self.assertEqual(trans[1], '细胞')
        self.assertEqual(trans[2], '着丝粒')
        self.assertTrue(page['regions'][1]['ocr'])
        self.assertTrue(page['regions'][2]['ocr'])

    def test_translate_scanned_page_and_free_ocr_fallback(self):
        import ai
        from tutor import AppError

        scanned_page = {
            'width': 1000.0,
            'height': 500.0,
            'regions': [],
            'image_crops': [{'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0, 'image': 'data:image/png;base64,AA=='}],
        }

        def vision_400(system, content):
            if isinstance(content, list):
                raise AppError('AI 接口请求失败（HTTP 400）：模型未接受本次输入。')
            return json.dumps({'translations': [{'id': 0, 'text': '细胞核'}]})

        local_mock = [{'text': '核', 'x': 0.1, 'y': 0.1, 'w': 0.05, 'h': 0.05, 'angle': 0, 'size': 0.02, 'color': '#111111', 'bold': False, 'multiline': False, 'ocr': True}]
        with patch.object(ai, '_ocr_crops_local', return_value=local_mock), patch.object(ai, 'ask', side_effect=vision_400):
            trans, engine = ai.translate_regions(scanned_page, '简体中文', 'ai')
        self.assertEqual(engine, 'ai')
        self.assertEqual(trans, {0: '细胞核'})
        self.assertEqual(len(scanned_page['regions']), 1)

        free_page = {
            'width': 1000.0,
            'height': 500.0,
            'regions': [],
            'image_crops': [{'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0, 'image': 'data:image/png;base64,AA=='}],
        }
        with patch.object(ai, '_ocr_crops_local', return_value=list(local_mock)), patch.object(ai, '_google_translate_text', return_value='细胞核'):
            trans, engine = ai.translate_regions(free_page, '简体中文', 'google')
        self.assertEqual(engine, 'google')
        self.assertEqual(trans, {0: '细胞核'})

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
