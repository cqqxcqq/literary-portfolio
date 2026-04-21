import os
import sys
import json
import traceback

# Add app path
sys.path.append(r'c:\Users\nonos\OneDrive\Desktop\essay\vcpj\literary\literary-portfolio')
from app import app, load_works, save_works, DATA_FILE, generate_pdf

def test_features():
    print("Starting verification...")
    app.config['TESTING'] = True
    client = app.test_client()
    
    # Backup data file
    if os.path.exists(DATA_FILE):
        import shutil
        shutil.copy(DATA_FILE, DATA_FILE + '.bak')

    print("Routes:")
    for rule in app.url_map.iter_rules():
        if 'toggle_star' in str(rule):
            print(f"FOUND ROUTE: {rule}")
            
    try:
        # 1. Zen Route
        print("\n[1] Testing Zen Route...")
        res = client.get('/zen')
        if res.status_code == 200 and b'Zen Writer' in res.data:
            print("PASS")
        else:
            print(f"FAIL: {res.status_code}")

        # 2. Favorites
        print("\n[2] Testing Favorites...")
        data = load_works()
        if data['works']:
            work_id = data['works'][0]['id']
            url = f'/work/{work_id}/toggle_star'
            print(f"Requesting: {url}")
            res = client.post(url)
            if res.status_code == 200 and json.loads(res.data)['is_favorite']:
                print("PASS: Toggle On")
            else:
                print(f"FAIL: Toggle On {res.status_code} {res.data}")
                
            res = client.get('/library?filter=favorites')
            if res.status_code == 200 and data['works'][0]['title'].encode('utf-8') in res.data:
                print("PASS: Filter")
            else:
                print(f"FAIL: Filter {res.status_code}")
        else:
            print("SKIP: No works")

        # 3. Stats
        print("\n[3] Testing Stats...")
        res = client.get('/api/stats')
        if res.status_code == 200:
            d = json.loads(res.data)
            if 'word_freq' in d and 'sentence_stats' in d:
                print("PASS")
            else:
                print(f"FAIL: Missing keys {d.keys()}")
        else:
            print(f"FAIL: {res.status_code}")

        # 4. PDF Features
        print("\n[4] Testing PDF Features...")
        data = load_works()
        works = data['works'][:2]
        settings = data.get('settings', {}).copy()
        
        # Cover
        settings['cover_style'] = 'framed'
        try:
            generate_pdf(works, settings, 'test_cover.pdf', style='traditional')
            if os.path.exists('test_cover.pdf'):
                print("PASS: Cover PDF")
                os.remove('test_cover.pdf')
            else:
                print("FAIL: Cover PDF not created")
        except Exception as e:
            print(f"FAIL: Cover PDF exception: {e}")
            traceback.print_exc()

        # Vertical
        settings['vertical_layout'] = True
        try:
            generate_pdf(works, settings, 'test_vertical.pdf', style='literary')
            if os.path.exists('test_vertical.pdf'):
                print("PASS: Vertical PDF")
                os.remove('test_vertical.pdf')
            else:
                print("FAIL: Vertical PDF not created")
        except Exception as e:
            print(f"FAIL: Vertical PDF exception: {e}")
            traceback.print_exc()

        # 5. Preview Route
        print("\n[5] Testing Preview Route...")
        try:
            res = client.post('/export/preview/pdf', data={
                'export_style': 'modern',
                'cover_style': 'simple',
                'page_size': 'A5',
                'orientation': 'landscape',
                'include_page_numbers': 'on'
            })
            if res.status_code == 200 and res.mimetype == 'application/pdf':
                print("PASS")
            else:
                print(f"FAIL: {res.status_code} {res.mimetype}")
        except Exception as e:
            print(f"FAIL: Preview Route exception: {e}")
            traceback.print_exc()

    except Exception as e:
        print(f"GLOBAL ERROR: {e}")
        traceback.print_exc()
    finally:
        # Restore data file
        if os.path.exists(DATA_FILE + '.bak'):
            import shutil
            shutil.move(DATA_FILE + '.bak', DATA_FILE)
            print("\nData restored.")

if __name__ == '__main__':
    test_features()
