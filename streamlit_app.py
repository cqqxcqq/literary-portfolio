import streamlit as st
import os
import uuid
from datetime import datetime
import utils

# Set page config
st.set_page_config(
    page_title="Literary Portfolio",
    page_icon="📚",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS for aesthetics
st.markdown("""
<style>
    .main {
        background-color: #fcfbf9;
        color: #2c2c2c;
    }
    .stButton>button {
        background-color: #8b0000;
        color: white;
        border-radius: 4px;
        border: none;
    }
    .stButton>button:hover {
        background-color: #a52a2a;
    }
    h1, h2, h3 {
        font-family: 'serif';
        color: #2c2c2c;
    }
    .work-card {
        padding: 20px;
        background-color: white;
        border-radius: 8px;
        box-shadow: 0 2px 5px rgba(0,0,0,0.05);
        margin-bottom: 15px;
        border-left: 4px solid #8b0000;
    }
    .metadata {
        font-size: 0.8em;
        color: #666;
    }
</style>
""", unsafe_allow_html=True)

def main():
    # Load Data
    data = utils.load_works()
    
    # Sidebar
    st.sidebar.title("📚 Literary Portfolio")
    
    menu = st.sidebar.radio(
        "Navigation",
        ["Library", "Upload", "Collections", "Stats", "Settings", "Export PDF"]
    )
    
    st.sidebar.markdown("---")
    st.sidebar.markdown(f"**Total Works:** {len(data['works'])}")
    
    if menu == "Library":
        show_library(data)
    elif menu == "Upload":
        show_upload(data)
    elif menu == "Collections":
        show_collections(data)
    elif menu == "Stats":
        show_stats(data)
    elif menu == "Settings":
        show_settings(data)
    elif menu == "Export PDF":
        show_export(data)

def show_library(data):
    st.title("Library")
    
    # Filters
    col1, col2, col3 = st.columns(3)
    
    categories = list(set([w.get('category', 'Uncategorized') for w in data['works']]))
    categories.insert(0, 'All')
    
    with col1:
        selected_category = st.selectbox("Category", categories)
        
    with col2:
        sort_by = st.selectbox("Sort By", ["Date (Newest)", "Date (Oldest)", "Title", "Length"])
        
    with col3:
        search_query = st.text_input("Search", "")

    # Filter Logic
    works = data['works']
    if selected_category != 'All':
        works = [w for w in works if w.get('category') == selected_category]
        
    if search_query:
        works = [w for w in works if search_query.lower() in w.get('title', '').lower() or search_query in w.get('content', '')]
        
    # Sort Logic
    if sort_by == "Date (Newest)":
        works.sort(key=lambda x: x.get('added_date', ''), reverse=True)
    elif sort_by == "Date (Oldest)":
        works.sort(key=lambda x: x.get('added_date', ''))
    elif sort_by == "Title":
        works.sort(key=lambda x: x.get('title', ''))
    elif sort_by == "Length":
        works.sort(key=lambda x: x.get('char_count', 0), reverse=True)

    # Display
    if not works:
        st.info("No works found.")
        return

    for work in works:
        with st.container():
            st.markdown(f"""
            <div class="work-card">
                <h3>{work.get('title')}</h3>
                <p class="metadata">{work.get('writing_date', 'Unknown Date')} | {work.get('category')} | {work.get('char_count')} chars</p>
                <p>{work.get('excerpt', '')}</p>
            </div>
            """, unsafe_allow_html=True)
            
            with st.expander("Read / Edit"):
                render_work_detail(data, work)

def render_work_detail(data, work):
    # Edit Form
    with st.form(key=f"edit_{work['id']}"):
        new_title = st.text_input("Title", work.get('title'))
        new_category = st.text_input("Category", work.get('category'))
        new_date = st.text_input("Writing Date", work.get('writing_date'))
        new_content = st.text_area("Content", work.get('content'), height=300)
        
        c1, c2 = st.columns([1, 5])
        with c1:
            save_btn = st.form_submit_button("Save Changes")
        with c2:
            delete_btn = st.form_submit_button("Delete Work", type="primary")

        if save_btn:
            # Update work
            # Find work in original list by ID to ensure persistent reference
            target = next((w for w in data['works'] if w['id'] == work['id']), None)
            if target:
                target['title'] = new_title
                target['category'] = new_category
                target['writing_date'] = new_date
                target['content'] = new_content
                target['char_count'] = utils.count_chinese_chars(new_content)
                target['excerpt'] = utils.extract_excerpt(new_content)
                target['modified_date'] = datetime.now().strftime('%Y-%m-%d %H:%M')
                utils.save_works(data)
                st.success("Saved!")
                st.rerun()
                
        if delete_btn:
            data['works'] = [w for w in data['works'] if w['id'] != work['id']]
            utils.save_works(data)
            st.warning("Deleted!")
            st.rerun()

def show_upload(data):
    st.title("Upload Works")
    
    tab1, tab2 = st.tabs(["File Upload", "Paste Text"])
    
    with tab1:
        uploaded_files = st.file_uploader("Choose files (txt, md, docx)", accept_multiple_files=True)
        if uploaded_files:
            if st.button("Process Files"):
                count = 0
                for file in uploaded_files:
                    # Save temp file
                    filename = secure_filename_wrapper(file.name)
                    unique_name = f"{uuid.uuid4().hex[:8]}_{filename}"
                    filepath = os.path.join(utils.UPLOAD_FOLDER, unique_name)
                    
                    with open(filepath, "wb") as f:
                        f.write(file.getbuffer())
                        
                    # Process
                    content = utils.read_file_content(filepath, filename)
                    if not content.strip():
                        continue
                        
                    work_type = utils.detect_work_type(content)
                    char_count = utils.count_chinese_chars(content)
                    excerpt = utils.extract_excerpt(content)
                    
                    first_line = content.strip().split('\n')[0].strip()
                    title = first_line if len(first_line) < 50 and first_line else os.path.splitext(filename)[0]
                    
                    new_work = {
                        "id": str(uuid.uuid4()),
                        "title": title,
                        "content": content,
                        "category": work_type,
                        "tags": [],
                        "excerpt": excerpt,
                        "char_count": char_count,
                        "filename": unique_name,
                        "original_filename": filename,
                        "added_date": datetime.now().strftime('%Y-%m-%d %H:%M'),
                        "modified_date": datetime.now().strftime('%Y-%m-%d %H:%M'),
                        "order": len(data['works']),
                        "notes": "",
                        "writing_date": ""
                    }
                    data['works'].append(new_work)
                    count += 1
                
                utils.save_works(data)
                st.success(f"Uploaded {count} works!")
    
    with tab2:
        with st.form("paste_form"):
            title = st.text_input("Title (Optional)")
            content = st.text_area("Content", height=300)
            category = st.text_input("Category", "散文")
            if st.form_submit_button("Add Work"):
                if not content.strip():
                    st.error("Content is required")
                else:
                    if not title:
                        first_line = content.split('\n')[0].strip()
                        title = first_line if len(first_line) < 50 else 'Untitled'
                    
                    new_work = {
                        "id": str(uuid.uuid4()),
                        "title": title,
                        "content": content,
                        "category": category,
                        "tags": [],
                        "excerpt": utils.extract_excerpt(content),
                        "char_count": utils.count_chinese_chars(content),
                        "filename": "",
                        "original_filename": "",
                        "added_date": datetime.now().strftime('%Y-%m-%d %H:%M'),
                        "modified_date": datetime.now().strftime('%Y-%m-%d %H:%M'),
                        "order": len(data['works']),
                        "notes": "",
                        "writing_date": ""
                    }
                    data['works'].append(new_work)
                    utils.save_works(data)
                    st.success(f"Added '{title}'!")

def show_collections(data):
    st.title("Collections")
    
    # Create new
    with st.expander("Create New Collection"):
        with st.form("new_coll"):
            name = st.text_input("Collection Name")
            desc = st.text_area("Description")
            if st.form_submit_button("Create"):
                new_coll = {
                    "id": str(uuid.uuid4()),
                    "name": name,
                    "description": desc,
                    "work_ids": [],
                    "created_date": datetime.now().strftime('%Y-%m-%d'),
                    "cover_style": "default"
                }
                data['collections'].append(new_coll)
                utils.save_works(data)
                st.success(f"Created collection '{name}'")
                st.rerun()
    
    # List collections
    if not data['collections']:
        st.info("No collections yet.")
    
    for coll in data['collections']:
        st.subheader(coll['name'])
        st.write(coll.get('description', ''))
        st.caption(f"{len(coll['work_ids'])} works")
        
        # Manage works in collection
        all_work_titles = {w['title']: w['id'] for w in data['works']}
        current_titles = [w['title'] for w in data['works'] if w['id'] in coll['work_ids']]
        
        selected_works = st.multiselect(
            f"Works in '{coll['name']}'",
            options=list(all_work_titles.keys()),
            default=current_titles,
            key=f"coll_sel_{coll['id']}"
        )
        
        if st.button("Update Collection", key=f"btn_{coll['id']}"):
            new_ids = [all_work_titles[t] for t in selected_works]
            coll['work_ids'] = new_ids
            utils.save_works(data)
            st.success("Updated!")

def show_stats(data):
    st.title("Statistics")
    
    works = data['works']
    if not works:
        st.warning("No works for statistics.")
        return
        
    total_chars = sum(w.get('char_count', 0) for w in works)
    longest = max(works, key=lambda x: x.get('char_count', 0))
    
    col1, col2, col3 = st.columns(3)
    col1.metric("Total Works", len(works))
    col2.metric("Total Characters", f"{total_chars:,}")
    col3.metric("Avg Length", f"{total_chars // len(works):,} chars")
    
    st.subheader("Category Distribution")
    cat_counts = {}
    for w in works:
        cat = w.get('category', 'Uncategorized')
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    st.bar_chart(cat_counts)

def show_settings(data):
    st.title("Settings")
    
    settings = data['settings']
    
    with st.form("settings_form"):
        settings['collection_title'] = st.text_input("Collection Title", settings.get('collection_title'))
        settings['author_name'] = st.text_input("Author Name", settings.get('author_name'))
        settings['subtitle'] = st.text_input("Subtitle", settings.get('subtitle'))
        
        c1, c2 = st.columns(2)
        with c1:
            settings['page_size'] = st.selectbox("Page Size", ["A4", "A5"], index=0 if settings.get('page_size')=='A4' else 1)
        with c2:
            settings['font_size'] = st.number_input("Font Size", value=int(settings.get('font_size', 12)))
            
        settings['include_toc'] = st.checkbox("Include Table of Contents", value=settings.get('include_toc', True))
        settings['include_page_numbers'] = st.checkbox("Include Page Numbers", value=settings.get('include_page_numbers', True))
        
        settings['preface'] = st.text_area("Preface", settings.get('preface', ''))
        settings['afterword'] = st.text_area("Afterword", settings.get('afterword', ''))
        
        if st.form_submit_button("Save Settings"):
            utils.save_works(data)
            st.success("Settings saved!")

def show_export(data):
    st.title("Export PDF")
    
    settings = data['settings']
    works = data['works']
    
    # Selection
    st.subheader("1. Select Works")
    filter_cat = st.selectbox("Filter by Category", ["All"] + list(set(w.get('category') for w in works)))
    
    filtered_works = works
    if filter_cat != "All":
        filtered_works = [w for w in works if w.get('category') == filter_cat]
        
    selected_titles = st.multiselect(
        "Choose works to include",
        options=[w['title'] for w in filtered_works],
        default=[w['title'] for w in filtered_works]
    )
    
    # Styling
    st.subheader("2. Styling")
    c1, c2 = st.columns(2)
    with c1:
        style = st.selectbox("Layout Style", ["traditional", "modern", "literary"])
    with c2:
        theme = st.selectbox("Color Theme", ["ink", "old_paper", "celadon", "cinnabar"])
        
    group_by_cat = st.checkbox("Group by Category in PDF")
    
    # Generate
    if st.button("Generate PDF"):
        if not selected_titles:
            st.error("Please select at least one work.")
            return
            
        selected_works = [w for w in works if w['title'] in selected_titles]
        # Sort by order or date? Let's use order for now or user selection order?
        # Flask app used 'order' field.
        selected_works.sort(key=lambda x: x.get('order', 0))
        
        # Temp file
        out_path = os.path.join(utils.EXPORT_FOLDER, f"export_{datetime.now().strftime('%M%S')}.pdf")
        
        with st.spinner("Generating PDF..."):
            try:
                utils.generate_pdf(
                    selected_works, 
                    settings, 
                    out_path, 
                    style=style, 
                    group_by_category=group_by_cat, 
                    theme=theme
                )
                
                with open(out_path, "rb") as f:
                    pdf_bytes = f.read()
                    
                st.download_button(
                    label="Download PDF",
                    data=pdf_bytes,
                    file_name=f"{settings.get('collection_title')}.pdf",
                    mime="application/pdf"
                )
                st.success("PDF Generated successfully!")
                
            except Exception as e:
                st.error(f"Error generating PDF: {e}")

# Helper to mock secure_filename since werkzeug might not be available if we were pure streamlit (but we have it installed)
def secure_filename_wrapper(filename):
    # simple fallback
    return "".join([c for c in filename if c.isalpha() or c.isdigit() or c in (' ', '.', '_')]).strip()

if __name__ == "__main__":
    main()
