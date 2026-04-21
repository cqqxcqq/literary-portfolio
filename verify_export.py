import os
import sys
from datetime import datetime

# Add the directory containing app.py to the python path
sys.path.append(r'c:\Users\nonos\OneDrive\Desktop\essay\vcpj\literary\literary-portfolio')

from app import generate_pdf

# Mock data
works = [
    {
        'title': 'Test Work 1',
        'content': 'This is a test paragraph for the first work.\nHe stood on the edge of the cliff, looking out over the vast ocean. The wind whipped through his hair, carrying the scent of salt and freedom.\n\n"What are you doing here?" she asked, her voice barely audible over the roaring waves.',
        'category': 'Short Story',
        'writing_date': '2023-10-01',
        'char_count': 200
    },
    {
        'title': 'Ancient Poem',
        'content': 'The moon rises above the sea,\nShared by all who gaze upon it.\nLovers complain of distant nights,\nBut we are together in spirit.',
        'category': '诗歌',
        'writing_date': '2023-11-15',
        'char_count': 50
    }
]

settings = {
    'collection_title': 'My Anthology',
    'subtitle': 'A Collection of Thoughts',
    'author_name': 'Test Author',
    'font_size': 12,
    'page_size': 'A4',
    'include_toc': True,
    'include_page_numbers': True,
    'preface': 'This is a preface.\nIt explains why this book exists.',
    'afterword': 'Thank you for reading.'
}

output_dir = r'c:\Users\nonos\OneDrive\Desktop\essay\vcpj\literary\literary-portfolio\exports'
os.makedirs(output_dir, exist_ok=True)

# Test Traditional
print("Testing Traditional Style...")
try:
    generate_pdf(works, settings, os.path.join(output_dir, 'test_traditional.pdf'), style='traditional', group_by_category=False)
    print("Traditional: Success")
except Exception as e:
    print(f"Traditional: Failed - {e}")

# Test Modern
print("Testing Modern Style...")
try:
    generate_pdf(works, settings, os.path.join(output_dir, 'test_modern.pdf'), style='modern', group_by_category=True)
    print("Modern: Success")
except Exception as e:
    print(f"Modern: Failed - {e}")

# Test Literary
print("Testing Literary Style...")
try:
    generate_pdf(works, settings, os.path.join(output_dir, 'test_literary.pdf'), style='literary', group_by_category=False)
    print("Literary: Success")
except Exception as e:
    print(f"Literary: Failed - {e}")
