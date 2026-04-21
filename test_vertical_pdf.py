
import os
from utils import generate_pdf

def test_vertical_rotation_flip():
    sample_works = [
        {
            'title': '《最终检查》',
            'content': '（直排符号测试）书名号应该开口向上/下。',
            'writing_date': '2026-02-16',
            'category': '测试'
        }
    ]
    
    settings = {
        'vertical_layout': True,
        'collection_title': '方向修正测试',
        'author_name': '测试员',
        'font_choice': 'serif',
        'font_size': 12,
        'margin_style': 'normal',
        'include_page_numbers': True
    }
    
    output_file = 'final_rotation_test.pdf'
    
    try:
        print("Generating PDF for final orientation check...")
        with open(output_file, 'wb') as f:
            generate_pdf(sample_works, settings, f, style='traditional', theme='ink')
        print(f"Success! PDF generated at {os.path.abspath(output_file)}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_vertical_rotation_flip()
