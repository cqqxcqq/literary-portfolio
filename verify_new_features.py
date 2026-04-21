import os
import sys
import unittest
import json
from io import BytesIO

# Add app path
sys.path.append(r'c:\Users\nonos\OneDrive\Desktop\essay\vcpj\literary\literary-portfolio')
from app import app, load_works, save_works, DATA_FILE, generate_pdf, analyze_search_insights

class TestNewFeatures(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.app = app.test_client()
        
        # Backup data file
        if os.path.exists(DATA_FILE):
            import shutil
            shutil.copy(DATA_FILE, DATA_FILE + '.bak')
            
    def tearDown(self):
        # Restore data file
        if os.path.exists(DATA_FILE + '.bak'):
            import shutil
            shutil.move(DATA_FILE + '.bak', DATA_FILE)

    def test_zen_route(self):
        """Test Zen Mode route exists"""
        response = self.app.get('/zen')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Zen Writer', response.data)

    def test_favorites(self):
        """Test toggling stars and filtering"""
        data = load_works()
        if not data['works']:
            print("No works to test favorites.")
            return
            
        work_id = data['works'][0]['id']
        
        # Toggle On
        res = self.app.post(f'/work/{work_id}/toggle_star')
        self.assertEqual(res.status_code, 200)
        json_data = json.loads(res.data)
        self.assertTrue(json_data['is_favorite'])
        
        # Check Filter
        res = self.app.get('/library?filter=favorites')
        self.assertEqual(res.status_code, 200)
        # Should contain the work title
        work_title = data['works'][0]['title']
        self.assertIn(work_title.encode('utf-8'), res.data)

    def test_stats_api(self):
        """Test advanced stats"""
        res = self.app.get('/api/stats')
        self.assertEqual(res.status_code, 200)
        data = json.loads(res.data)
        self.assertIn('word_freq', data)
        self.assertIn('sentence_stats', data)
        print("Stats API verified:", data['sentence_stats'])

    def test_pdf_features(self):
        """Test PDF generation with new options"""
        data = load_works()
        works = data['works'][:2] # Test with first 2 works
        settings = data.get('settings', {}).copy()
        
        # 1. Custom Cover
        settings['cover_style'] = 'framed'
        out_path = 'test_cover.pdf'
        try:
            generate_pdf(works, settings, out_path, style='traditional')
            self.assertTrue(os.path.exists(out_path))
            print("PDF with Cover generated.")
        finally:
            if os.path.exists(out_path): os.remove(out_path)
            
        # 2. Vertical Layout
        settings['vertical_layout'] = True
        out_path = 'test_vertical.pdf'
        try:
            generate_pdf(works, settings, out_path, style='literary')
            self.assertTrue(os.path.exists(out_path))
            print("PDF Vertical Layout generated (no crash).")
        finally:
             if os.path.exists(out_path): os.remove(out_path)

    def test_search_insights(self):
        """Ensure analyze_search_insights returns expected keys and route renders"""
        data = load_works()
        # need at least two works to test distributions
        if len(data.get('works', [])) < 2:
            print("Not enough works to test search insights.")
            return
        # build fake results list
        results = []
        for w in data['works'][:2]:
            results.append({
                'type': w.get('type', '其他'),
                'char_count': w.get('char_count', 0),
                'context': w.get('content', '')
            })
        insights = analyze_search_insights(results, '测试')
        self.assertIsNotNone(insights)
        self.assertIn('type_counts', insights)
        self.assertIn('keywords', insights)
        self.assertIn('matches', insights)
        # ensure matches list corresponds to results
        self.assertEqual(len(insights['matches']), len(results))

        # hit search route using a real title so we get results and insights
        first_title = data['works'][0].get('title', '')
        res = self.app.get('/search?q=' + first_title)
        self.assertEqual(res.status_code, 200)
        # check Chinese for "作品类型分布" appears when insights exist
        self.assertIn('作品类型分布'.encode('utf-8'), res.data)
        print("Search insights route rendered successfully.")

    def test_preview_route(self):
        """Test preview PDF route"""
        # Mock form data
        res = self.app.post('/export/preview/pdf', data={
            'export_style': 'modern',
            'cover_style': 'simple'
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, 'application/pdf')
        print("Preview PDF route verified.")

if __name__ == '__main__':
    unittest.main()
