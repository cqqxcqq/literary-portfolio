import os
import io
import json
import uuid
import jieba
from collections import Counter
from datetime import datetime
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    send_file,
    jsonify,
)
from werkzeug.utils import secure_filename

import re
from utils import (
    load_works,
    save_works,
    allowed_file,
    read_file_content,
    detect_work_type,
    count_chinese_chars,
    extract_excerpt,
    generate_pdf,
    analyze_search_insights,
    generate_literary_galaxy_data,
    retrieve_relevant_works,
    save_embeddings_index,
    load_embeddings_index,
    retrieve_top_k_works_by_embedding,
    UPLOAD_FOLDER,
    EXPORT_FOLDER,
)
from ai_service import AIService
from analysis import (
    analyze_word_frequency,
    analyze_global_word_frequency,
    suggest_tags,
)

app = Flask(__name__)
app.secret_key = "literary-portfolio-secret-key-2024"


@app.context_processor
def inject_globals():
    def get_archived_count():
        data = load_works()
        return sum(1 for w in data.get("works", []) if w.get("is_archived", False))

    return {"now": datetime.now, "archived_count_nav": get_archived_count()}


# Config
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB


@app.template_filter("format_date_cn")
def _jinja2_filter_datetime(date_str):
    from utils import format_date_cn

    return format_date_cn(date_str)


@app.route("/zen")
def zen_mode():
    data = load_works()
    works = data.get("works", [])
    work_id = request.args.get("id")
    current_work = next((w for w in works if str(w.get("id")) == work_id), None)

    return render_template("zen.html", works=works, current_work=current_work)


# ─── Routes ────────────────────────────────────────────────


@app.route("/")
def index():
    data = load_works()
    works = data.get("works", [])
    settings = data.get("settings", {})

    # Stats
    total_works = len(works)
    total_chars = sum(w.get("char_count", 0) for w in works)

    # Group by standard type
    categories = {}
    for w in works:
        t = w.get("type", "其他")
        if t not in categories:
            categories[t] = []
        categories[t].append(w)

    # Recent works
    recent = sorted(works, key=lambda x: x.get("added_date", ""), reverse=True)[:5]

    # Collect custom categories (tags)
    all_tags = set()
    for w in works:
        for c in w.get("categories", []):
            all_tags.add(c)
    for c in data.get("custom_categories", []):
        all_tags.add(c)

    from utils import STANDARD_TYPES

    return render_template(
        "index.html",
        works=works,
        categories=categories,
        recent=recent,
        total_works=total_works,
        total_chars=total_chars,
        settings=settings,
        standard_types=STANDARD_TYPES,
        all_tags=sorted(list(all_tags)),
    )


@app.route("/library")
def library():
    data = load_works()
    all_works = data.get("works", [])

    archived_count = len([w for w in all_works if w.get("is_archived", False)])
    works = _active_works(all_works)

    category = request.args.get("category", "all")
    sort_by = request.args.get("sort", "date_desc")
    filter_by = request.args.get("filter", "all")

    if category != "all":
        works = [
            w
            for w in works
            if category == w.get("type") or category in w.get("categories", [])
        ]

    if filter_by == "favorites":
        works = [w for w in works if w.get("is_favorite", False)]

    if sort_by == "date_desc":
        works.sort(key=lambda x: x.get("added_date", ""), reverse=True)
    elif sort_by == "date_asc":
        works.sort(key=lambda x: x.get("added_date", ""))
    elif sort_by == "title":
        works.sort(key=lambda x: x.get("title", ""))
    elif sort_by == "chars_desc":
        works.sort(key=lambda x: x.get("char_count", 0), reverse=True)

    from utils import STANDARD_TYPES

    all_tags = set()
    for w in all_works:
        for c in w.get("categories", []):
            all_tags.add(c)
    for c in data.get("custom_categories", []):
        all_tags.add(c)

    return render_template(
        "library.html",
        works=works,
        standard_types=STANDARD_TYPES,
        all_tags=sorted(list(all_tags)),
        current_category=category,
        current_sort=sort_by,
        current_filter=filter_by,
        archived_count=archived_count,
    )


@app.route("/api/works/batch-update", methods=["POST"])
def batch_update_works():
    data = load_works()
    req_data = request.json or {}
    ids = req_data.get("ids", [])
    action = req_data.get("action", "update")
    category = req_data.get("category")

    if action == "delete":
        data["works"] = [w for w in data["works"] if w["id"] not in ids]
        # Also need to cleanup files if possible, but for simplicity we skip file deletion for batch for now
        # unless user explicitly asks.
    elif category:
        from utils import STANDARD_TYPES

        for w in data["works"]:
            if w["id"] in ids:
                if category in STANDARD_TYPES:
                    w["type"] = category
                else:
                    if "categories" not in w:
                        w["categories"] = []
                    if category not in w["categories"]:
                        w["categories"].append(category)
                # Fallback for old code
                w["category"] = w.get(
                    "type", w["categories"][0] if w["categories"] else "未分类"
                )

    save_works(data)
    return jsonify({"status": "ok"})


@app.route("/api/categories/create", methods=["POST"])
def create_category_api():
    data = load_works()
    req_data = request.json
    name = req_data.get("name")
    if not name:
        return jsonify({"status": "error", "message": "Name required"}), 400

    if "custom_categories" not in data:
        data["custom_categories"] = []

    if name not in data["custom_categories"]:
        data["custom_categories"].append(name)
        save_works(data)
        flash(f"分类「{name}」已创建", "success")
        return jsonify({"status": "ok"})
    else:
        return jsonify({"status": "error", "message": "Category already exists"}), 200


@app.route("/api/categories/delete", methods=["POST"])
def delete_category_api():
    data = load_works()
    req_data = request.json
    name = req_data.get("name")
    if not name:
        return jsonify({"status": "error", "message": "Name required"}), 400

    # Remove from custom categories
    if "custom_categories" in data and name in data["custom_categories"]:
        data["custom_categories"].remove(name)

    # Update works that use this category
    updated_count = 0
    for w in data.get("works", []):
        cats = w.get("categories", [])
        if name in cats:
            cats.remove(name)
            if not cats:
                cats.append("未分类")
            w["categories"] = cats
            w["category"] = cats[0]
            updated_count += 1

    save_works(data)
    flash(f"分类「{name}」已移除，{updated_count} 篇作品已归入「未分类」", "success")
    return jsonify({"status": "ok"})


@app.route("/api/works/save", methods=["POST"])
def save_work_api():
    data = load_works()
    req_data = request.json
    work_id = req_data.get("id")
    title = req_data.get("title", "无题")
    content = req_data.get("content", "")
    work_type = req_data.get("type", "其他")
    categories = req_data.get("categories", [])
    logic_chain_data = req_data.get("logic_chain_data", {})
    outline_data = req_data.get("outline_data")
    outline_input = req_data.get("outline_input")
    writing_date = req_data.get("writing_date", "")

    if work_id:
        work = next(
            (w for w in data["works"] if str(w.get("id")) == str(work_id)), None
        )
        if work:
            work["title"] = title
            work["content"] = content
            work["type"] = work_type
            work["categories"] = categories
            work["category"] = work_type
            work["logic_chain_data"] = logic_chain_data
            if outline_data:
                work["outline_data"] = outline_data
            if outline_input:
                work["outline_input"] = outline_input
            if writing_date:
                work["writing_date"] = writing_date

            work["char_count"] = count_chinese_chars(content)
            work["excerpt"] = content[:100].replace("\n", " ") + "..."
            work["modified_date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            save_works(data)
            return jsonify({"status": "ok", "id": work_id})

    new_id = str(uuid.uuid4())
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    new_work = {
        "id": new_id,
        "title": title,
        "content": content,
        "type": work_type,
        "categories": categories,
        "category": work_type,
        "char_count": count_chinese_chars(content),
        "excerpt": content[:100].replace("\n", " ") + "...",
        "logic_chain_data": logic_chain_data,
        "outline_data": outline_data,
        "outline_input": outline_input,
        "created_date": now,
        "modified_date": now,
        "added_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "writing_date": writing_date
        if writing_date
        else datetime.now().strftime("%Y-%m-%d"),
        "notes": "",
    }

    data["works"].append(new_work)
    save_works(data)
    return jsonify({"status": "ok", "id": new_id})


@app.route("/upload", methods=["POST"])
def upload():
    data = load_works()

    if "files" not in request.files:
        flash("没有选择文件", "error")
        return redirect(url_for("index"))

    files = request.files.getlist("files")
    uploaded_count = 0

    for file in files:
        if file and file.filename and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            # Add uuid to prevent overwrite
            unique_name = f"{uuid.uuid4().hex[:8]}_{filename}"
            filepath = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)
            file.save(filepath)

            content = read_file_content(filepath, filename)
            work_type, auto_cats = detect_work_type(content)
            char_count = count_chinese_chars(content)
            excerpt = extract_excerpt(content)

            # Try to extract title from first line
            first_line = content.strip().split("\n")[0].strip()
            title = (
                first_line
                if len(first_line) < 50 and first_line
                else os.path.splitext(filename)[0]
            )

            work = {
                "id": str(uuid.uuid4()),
                "title": title,
                "content": content,
                "type": work_type,
                "categories": auto_cats,
                "category": work_type,
                "tags": [],
                "excerpt": excerpt,
                "char_count": char_count,
                "filename": unique_name,
                "original_filename": filename,
                "added_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "modified_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "order": len(data["works"]),
                "notes": "",
                "writing_date": "",
            }

            data["works"].append(work)
            uploaded_count += 1

    save_works(data)

    if uploaded_count > 0:
        flash(f"成功上传 {uploaded_count} 篇作品", "success")
    else:
        flash("没有有效文件被上传", "error")

    return redirect(url_for("library"))


@app.route("/work/<work_id>")
def work_detail(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if not work:
        flash("作品不存在", "error")
        return redirect(url_for("library"))

    # Simple related works logic: same category, random 3

    related = [
        w
        for w in data["works"]
        if w["id"] != work_id
        and (
            w.get("type") == work.get("type")
            or any(c in w.get("categories", []) for c in work.get("categories", []))
        )
    ]

    from utils import STANDARD_TYPES

    all_tags = set()
    for w in data.get("works", []):
        for c in w.get("categories", []):
            all_tags.add(c)
    for c in data.get("custom_categories", []):
        all_tags.add(c)

    return render_template(
        "work_detail.html",
        work=work,
        related_works=related,
        standard_types=STANDARD_TYPES,
        all_tags=sorted(list(all_tags)),
    )


@app.route("/work/<work_id>/toggle_star", methods=["POST"])
def toggle_star(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if not work:
        return jsonify({"status": "error", "message": "Work not found"}), 404

    work["is_favorite"] = not work.get("is_favorite", False)
    save_works(data)

    return jsonify({"status": "ok", "is_favorite": work["is_favorite"]})


@app.route("/work/<work_id>/edit", methods=["POST"])
def edit_work(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if not work:
        flash("作品不存在", "error")
        return redirect(url_for("library"))

    work["title"] = request.form.get("title", work["title"])

    work["type"] = request.form.get("type", "其他")
    categories = request.form.getlist("categories")
    work["categories"] = categories
    work["category"] = work["type"]  # Fallback

    work["tags"] = [
        t.strip() for t in request.form.get("tags", "").split(",") if t.strip()
    ]
    work["notes"] = request.form.get("notes", "")
    work["writing_date"] = request.form.get("writing_date", "")
    work["modified_date"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    new_content = request.form.get("content", None)
    if new_content is not None:
        work["content"] = new_content
        work["char_count"] = count_chinese_chars(new_content)
        work["excerpt"] = extract_excerpt(new_content)

    save_works(data)
    flash("作品已更新", "success")
    return redirect(url_for("work_detail", work_id=work_id))


@app.route("/work/<work_id>/delete", methods=["POST"])
def delete_work(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if work:
        # Delete file
        filepath = os.path.join(app.config["UPLOAD_FOLDER"], work.get("filename", ""))
        if os.path.exists(filepath):
            os.remove(filepath)
        data["works"] = [w for w in data["works"] if w["id"] != work_id]
        save_works(data)
        flash("作品已删除", "success")
    return redirect(url_for("library"))


# ─── Archive Routes ───────────────────────────────────────────


def _active_works(works: list) -> list:
    """Filter works that are not archived."""
    return [w for w in works if not w.get("is_archived", False)]


@app.route("/work/<work_id>/archive", methods=["POST"])
def archive_work(work_id):
    """Archive a work so it's excluded from analysis."""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "作品不存在"}), 404
    work["is_archived"] = True
    save_works(data)
    return jsonify({"success": True})


@app.route("/work/<work_id>/unarchive", methods=["POST"])
def unarchive_work(work_id):
    """Restore an archived work."""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "作品不存在"}), 404
    work["is_archived"] = False
    save_works(data)
    return jsonify({"success": True})


@app.route("/api/works/batch-archive", methods=["POST"])
def batch_archive_works():
    """Batch archive multiple works."""
    data = load_works()
    ids = request.json.get("ids", []) if request.json else []
    count = 0
    for w in data["works"]:
        if str(w["id"]) in [str(i) for i in ids]:
            w["is_archived"] = True
            count += 1
    save_works(data)
    return jsonify({"success": True, "archived_count": count})


@app.route("/api/works/batch-unarchive", methods=["POST"])
def batch_unarchive_works():
    """Batch unarchive multiple works."""
    data = load_works()
    ids = request.json.get("ids", []) if request.json else []
    count = 0
    for w in data["works"]:
        if str(w["id"]) in [str(i) for i in ids]:
            w["is_archived"] = False
            count += 1
    save_works(data)
    return jsonify({"success": True, "unarchived_count": count})


@app.route("/archive")
def archive_page():
    """Show archived works."""
    data = load_works()
    archived = [w for w in data["works"] if w.get("is_archived", False)]
    archived.sort(key=lambda x: x.get("added_date", ""), reverse=True)
    return render_template("archive.html", works=archived)


# Annotation routes removed - consolidated into single set below


@app.route("/reorder", methods=["POST"])
def reorder_works():
    data = load_works()
    order = request.json.get("order", []) if request.json else []
    for idx, work_id in enumerate(order):
        work = next(
            (w for w in data["works"] if str(w.get("id")) == str(work_id)), None
        )
        if work:
            work["order"] = idx
    save_works(data)
    return jsonify({"status": "ok"})


@app.route("/settings", methods=["GET", "POST"])
def settings():
    data = load_works()
    if request.method == "POST":
        data["settings"]["author_name"] = request.form.get("author_name", "佚名")
        data["settings"]["collection_title"] = request.form.get(
            "collection_title", "文集"
        )
        data["settings"]["subtitle"] = request.form.get("subtitle", "")
        data["settings"]["page_size"] = request.form.get("page_size", "A4")
        data["settings"]["font_size"] = int(request.form.get("font_size", 12))
        data["settings"]["include_toc"] = "include_toc" in request.form
        data["settings"]["include_page_numbers"] = (
            "include_page_numbers" in request.form
        )
        data["settings"]["header_style"] = request.form.get(
            "header_style", "traditional"
        )
        # Optional book text fields
        data["settings"]["preface"] = request.form.get("preface", "")
        data["settings"]["afterword"] = request.form.get("afterword", "")
        data["settings"]["dedication"] = request.form.get("dedication", "")

        # Save AI Settings
        if "ai_settings" not in data["settings"]:
            data["settings"]["ai_settings"] = {}
        data["settings"]["ai_settings"]["active_provider"] = request.form.get(
            "ai_provider", "kimi"
        )
        data["settings"]["ai_settings"]["kimi_key"] = request.form.get("kimi_key", "")
        data["settings"]["ai_settings"]["openrouter_key"] = request.form.get(
            "openrouter_key", ""
        )
        data["settings"]["ai_settings"]["groq_key"] = request.form.get("groq_key", "")
        data["settings"]["ai_settings"]["model"] = request.form.get("ai_model", "")

        save_works(data)
        flash("设置已保存", "success")
        return redirect(url_for("settings"))

    return render_template("settings.html", settings=data.get("settings", {}))


@app.route("/export")
def export_page():
    data = load_works()
    works = sorted(data.get("works", []), key=lambda x: x.get("order", 0))

    from utils import STANDARD_TYPES

    all_tags = set()
    for w in data.get("works", []):
        for c in w.get("categories", []):
            all_tags.add(c)
    for c in data.get("custom_categories", []):
        all_tags.add(c)

    return render_template(
        "export.html",
        works=works,
        standard_types=STANDARD_TYPES,
        all_tags=sorted(list(all_tags)),
        settings=data.get("settings", {}),
    )


@app.route("/export/pdf", methods=["POST"])
def export_pdf():
    data = load_works()
    settings = data.get("settings", {})

    # Get selected work IDs
    selected_ids = request.form.getlist("selected_works")
    if not selected_ids:
        selected_ids = [w["id"] for w in data["works"]]

    works = [w for w in data["works"] if w["id"] in selected_ids]
    works.sort(key=lambda x: x.get("order", 0))

    export_style = request.form.get("export_style", "traditional")
    export_theme = request.form.get("export_theme", "ink")
    group_by_category = "group_by_category" in request.form

    # Temp settings override for this export
    # Create a shadow copy so we don't save these to DB
    export_settings = settings.copy()

    # page-size, orientation and page numbers are global options
    if request.form.get("page_size"):
        export_settings["page_size"] = request.form.get("page_size")
    if request.form.get("orientation"):
        export_settings["orientation"] = request.form.get("orientation")
    export_settings["include_page_numbers"] = "include_page_numbers" in request.form

    if "override_settings" in request.form:
        if request.form.get("custom_title"):
            export_settings["collection_title"] = request.form.get("custom_title")
        if request.form.get("custom_subtitle"):
            export_settings["subtitle"] = request.form.get("custom_subtitle")
        if request.form.get("custom_author"):
            export_settings["author_name"] = request.form.get("custom_author")
        if request.form.get("font_size"):
            try:
                export_settings["font_size"] = int(request.form.get("font_size"))
            except (ValueError, TypeError):
                pass

        # Boolean overrides
        export_settings["include_toc"] = "include_toc" in request.form
        export_settings["vertical_layout"] = "vertical_layout" in request.form
        export_settings["include_notes"] = "include_notes" in request.form
        export_settings["cover_style"] = request.form.get("cover_style", "simple")
        export_settings["font_choice"] = request.form.get("font_choice", "serif")
        export_settings["watermark_text"] = request.form.get("watermark_text", "")
        export_settings["margin_style"] = request.form.get("margin_style", "normal")

    # Default vertical layout if not override check active
    if "vertical_layout" in request.form:
        export_settings["vertical_layout"] = True

    # Filter favorites if requested

    # Filter favorites if requested
    if request.form.get("filter_favorites"):
        works = [w for w in works if w.get("is_favorite", False)]

    # Generate PDF
    output_path = os.path.join(
        EXPORT_FOLDER, f"collection_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    )
    generate_pdf(
        works,
        export_settings,
        output_path,
        export_style,
        group_by_category,
        export_theme,
    )

    download_name = request.form.get("export_filename")
    if not download_name:
        download_name = settings.get("collection_title", "文集")
    if not download_name.endswith(".pdf"):
        download_name += ".pdf"

    return send_file(output_path, as_attachment=True, download_name=download_name)


@app.route("/export/preview/pdf", methods=["POST"])
def preview_pdf():
    # Similar logic to export_pdf but returns inline PDF
    data = load_works()
    settings = data.get("settings", {})

    selected_ids = request.form.getlist("selected_works")
    if not selected_ids:
        selected_ids = [w["id"] for w in data["works"]]
    works = [w for w in data["works"] if w["id"] in selected_ids]
    works.sort(key=lambda x: x.get("order", 0))

    if request.form.get("filter_favorites"):
        works = [w for w in works if w.get("is_favorite", False)]

    # preview global options
    export_settings = settings.copy()
    if request.form.get("page_size"):
        export_settings["page_size"] = request.form.get("page_size")
    if request.form.get("orientation"):
        export_settings["orientation"] = request.form.get("orientation")
    export_settings["include_page_numbers"] = "include_page_numbers" in request.form

    if "override_settings" in request.form:
        if request.form.get("font_size"):
            try:
                export_settings["font_size"] = int(request.form.get("font_size"))
            except (ValueError, TypeError):
                pass
        if request.form.get("custom_title"):
            export_settings["collection_title"] = request.form.get("custom_title")
        if request.form.get("custom_subtitle"):
            export_settings["subtitle"] = request.form.get("custom_subtitle")
        if request.form.get("custom_author"):
            export_settings["author_name"] = request.form.get("custom_author")
        export_settings["include_toc"] = "include_toc" in request.form
        export_settings["vertical_layout"] = "vertical_layout" in request.form
        export_settings["include_notes"] = "include_notes" in request.form
        export_settings["cover_style"] = request.form.get("cover_style", "simple")
        export_settings["font_choice"] = request.form.get("font_choice", "serif")
        export_settings["watermark_text"] = request.form.get("watermark_text", "")
        export_settings["margin_style"] = request.form.get("margin_style", "normal")

    if "vertical_layout" in request.form:
        export_settings["vertical_layout"] = True

    # Limit works for preview
    works = works[:3]

    export_style = request.form.get("export_style", "traditional")
    export_theme = request.form.get("export_theme", "ink")
    group_by_category = "group_by_category" in request.form

    from io import BytesIO

    buffer = BytesIO()
    # Ensure generate_pdf accepts file-like object
    generate_pdf(
        works, export_settings, buffer, export_style, group_by_category, export_theme
    )
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=False,
        download_name="preview.pdf",
    )


@app.route("/batch-upload", methods=["POST"])
def batch_upload_text():
    """Upload by pasting text directly."""
    data = load_works()

    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()

    categories = request.form.getlist("categories")
    if not categories:
        categories = [request.form.get("category", "散文")]

    writing_date = request.form.get("writing_date", "").strip()

    if not content:
        flash("内容不能为空", "error")
        return redirect(url_for("library"))

    if not title:
        first_line = content.split("\n")[0].strip()
        title = first_line if len(first_line) < 50 else "无题"

    char_count = count_chinese_chars(content)
    excerpt = extract_excerpt(content)

    work = {
        "id": str(uuid.uuid4()),
        "title": title,
        "content": content,
        "categories": categories,
        "category": categories[0] if categories else "散文",
        "tags": [],
        "excerpt": excerpt,
        "char_count": char_count,
        "filename": "",
        "original_filename": "",
        "added_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "modified_date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "order": len(data["works"]),
        "notes": "",
        "writing_date": writing_date,
    }

    data["works"].append(work)
    save_works(data)
    flash(f"「{title}」已添加", "success")
    return redirect(url_for("library"))


@app.route("/timeline")
def timeline():
    data = load_works()
    all_works = data["works"]
    works = [w for w in _active_works(all_works) if w.get("writing_date")]
    # 按写作日期排序（字符串形式）
    works.sort(key=lambda x: x.get("writing_date", ""), reverse=True)

    years = {}
    for w in works:
        date_str = w.get("writing_date", "")
        year_match = re.search(r"(\d{4})", date_str)
        year = year_match.group(1) if year_match else "未知"
        years.setdefault(year, []).append(w)

    undated = [w for w in _active_works(all_works) if not w.get("writing_date")]

    # --- Year analysis data ---
    sorted_years = sorted((y for y in years.keys() if y != "未知"), reverse=True)

    # Build detailed year stats for current + historical
    year_stats = {}
    for year in sorted_years:
        year_works = years[year]
        year_stats[year] = {
            "count": len(year_works),
            "total_chars": sum(w.get("char_count", 0) for w in year_works),
            "genre_breakdown": {},
            "month_breakdown": {},
        }

        # Genre breakdown for this year
        for w in year_works:
            g = w.get("type") or w.get("category") or "其他"
            if g not in year_stats[year]["genre_breakdown"]:
                year_stats[year]["genre_breakdown"][g] = {"count": 0, "chars": 0}
            year_stats[year]["genre_breakdown"][g]["count"] += 1
            year_stats[year]["genre_breakdown"][g]["chars"] += w.get("char_count", 0)

        # Month breakdown for this year
        for w in year_works:
            date_str = w.get("writing_date", "")
            m = re.search(r"\d{4}[年\-/\s]+(\d{1,2})[月\-/\s]", date_str)
            if m:
                month_num = int(m.group(1))
                if month_num not in year_stats[year]["month_breakdown"]:
                    year_stats[year]["month_breakdown"][month_num] = {
                        "count": 0,
                        "chars": 0,
                    }
                year_stats[year]["month_breakdown"][month_num]["count"] += 1
                year_stats[year]["month_breakdown"][month_num]["chars"] += w.get(
                    "char_count", 0
                )

    # --- Chart data (Overview) ---
    chart_years = sorted(list(year_stats.keys()))
    chart_year_counts = [year_stats[y]["count"] for y in chart_years]

    # Global genre breakdown
    global_genres = {}
    for year in year_stats:
        for g, g_data in year_stats[year]["genre_breakdown"].items():
            global_genres[g] = global_genres.get(g, 0) + g_data["count"]
    chart_genre_labels = list(global_genres.keys())
    chart_genre_counts = [global_genres[g] for g in chart_genre_labels]

    # Global month breakdown
    global_months = {i: 0 for i in range(1, 13)}
    for year in year_stats:
        for m_num, m_data in year_stats[year]["month_breakdown"].items():
            global_months[m_num] += m_data["count"]
    chart_month_names = [f"{i}月" for i in range(1, 13)]
    chart_month_counts = [global_months[i] for i in range(1, 13)]

    # Get types for filter
    types = sorted(
        list(set(w.get("type") or w.get("category") or "其他" for w in all_works))
    )

    # Default to most recent year
    current_year = sorted_years[0] if sorted_years else None

    return render_template(
        "timeline.html",
        years=years,
        undated=undated,
        types=types,
        sorted_years=sorted_years,
        current_year=current_year,
        year_stats=year_stats,
        chart_years=chart_years,
        chart_year_counts=chart_year_counts,
        chart_genre_labels=chart_genre_labels,
        chart_genre_counts=chart_genre_counts,
        chart_month_names=chart_month_names,
        chart_month_counts=chart_month_counts,
    )


@app.route("/collections")
def collections():
    data = load_works()
    colls = data.get("collections", [])
    works = data.get("works", [])
    for c in colls:
        c["works_data"] = [w for w in works if w["id"] in c.get("work_ids", [])]
        c["total_chars"] = sum(w.get("char_count", 0) for w in c["works_data"])
    return render_template("collections.html", collections=colls)


@app.route("/collection/create", methods=["POST"])
def create_collection():
    data = load_works()
    if "collections" not in data:
        data["collections"] = []
    coll = {
        "id": str(uuid.uuid4()),
        "name": request.form.get("name", "新辑"),
        "description": request.form.get("description", ""),
        "work_ids": [],
        "created_date": datetime.now().strftime("%Y-%m-%d"),
        "cover_style": request.form.get("cover_style", "default"),
    }
    data["collections"].append(coll)
    save_works(data)
    flash(f"「{coll['name']}」已创建", "success")
    return redirect(url_for("collections"))


@app.route("/collection/<coll_id>/add", methods=["POST"])
def add_to_collection(coll_id):
    data = load_works()
    coll = next((c for c in data.get("collections", []) if c["id"] == coll_id), None)
    if not coll:
        flash("集子不存在", "error")
        return redirect(url_for("collections"))
    work_ids = request.form.getlist("work_ids")
    for wid in work_ids:
        if wid not in coll["work_ids"]:
            coll["work_ids"].append(wid)
    save_works(data)
    flash(f"已添加 {len(work_ids)} 篇到「{coll['name']}」", "success")
    return redirect(url_for("collections"))


@app.route("/collection/<coll_id>/remove/<work_id>", methods=["POST"])
def remove_from_collection(coll_id, work_id):
    data = load_works()
    coll = next((c for c in data.get("collections", []) if c["id"] == coll_id), None)
    if coll and work_id in coll.get("work_ids", []):
        coll["work_ids"].remove(work_id)
        save_works(data)
    return redirect(url_for("collections"))


@app.route("/search")
def search():
    query = request.args.get("q", "").strip()
    data = load_works()
    results = []
    if query:
        for w in data["works"]:
            score = 0
            context = ""
            if query in w.get("title", ""):
                score += 10
            content = w.get("content", "")
            if query in content:
                score += 5
                idx = content.find(query)
                start = max(0, idx - 30)
                end = min(len(content), idx + len(query) + 30)
                context = "…" + content[start:end].replace("\n", " ") + "…"
                context = context.replace(query, f"【{query}】")
            if query in " ".join(w.get("tags", [])):
                score += 3
            if score > 0:
                results.append({"work": w, "score": score, "context": context})
        results.sort(key=lambda x: x["score"], reverse=True)

    # Generate search insights
    search_insights = analyze_search_insights(results, query) if results else None

    return render_template(
        "search.html", query=query, results=results, insights=search_insights
    )


@app.route("/stats")
def stats_page():
    data = load_works()
    all_works = data.get("works", [])
    archived_count = len([w for w in all_works if w.get("is_archived", False)])
    include_archived = request.args.get("include_archived", "false").lower() == "true"
    works = _active_works(all_works) if not include_archived else all_works
    total_chars = sum(w.get("char_count", 0) for w in works)

    cat_stats = {}
    for w in works:
        work_cats = w.get("categories", ["未分类"])
        for cat in work_cats:
            if cat not in cat_stats:
                cat_stats[cat] = {"count": 0, "chars": 0}
            cat_stats[cat]["count"] += 1
            cat_stats[cat]["chars"] += w.get("char_count", 0)

    if works:
        longest = max(works, key=lambda x: x.get("char_count", 0))
        shortest = min(works, key=lambda x: x.get("char_count", 0))
        avg_chars = total_chars // len(works)
    else:
        longest = shortest = None
        avg_chars = 0

    yearly = {}
    for w in works:
        year_match = re.search(r"(\d{4})", w.get("writing_date", ""))
        year = year_match.group(1) if year_match else "未知"
        if year not in yearly:
            yearly[year] = {"count": 0, "chars": 0}
        yearly[year]["count"] += 1
        yearly[year]["chars"] += w.get("char_count", 0)
    yearly_sorted = sorted(yearly.items(), key=lambda x: x[0])

    tag_counts = {}
    for w in works:
        for tag in w.get("tags", []):
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
    top_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:15]

    # Load Literary DNA if exists
    dna_file = os.path.join(app.root_path, "data", "literary_dna.json")
    literary_dna = None
    if os.path.exists(dna_file):
        try:
            with open(dna_file, "r", encoding="utf-8") as f:
                literary_dna = json.load(f)
        except (json.JSONDecodeError, IOError):
            pass

    # Load DNA history
    history_file = os.path.join(app.root_path, "data", "dna_history.json")
    dna_history = []
    if os.path.exists(history_file):
        try:
            with open(history_file, "r", encoding="utf-8") as f:
                dna_history = json.load(f)
        except (json.JSONDecodeError, IOError):
            dna_history = []

    # Check AI configuration
    ai = AIService(data.get("settings", {}))
    ai_configured = ai.is_configured()

    return render_template(
        "stats.html",
        total_works=len(works),
        total_chars=total_chars,
        avg_chars=avg_chars,
        cat_stats=cat_stats,
        longest=longest,
        shortest=shortest,
        yearly=yearly_sorted,
        top_tags=top_tags,
        literary_dna=literary_dna,
        archived_count=archived_count,
        include_archived=include_archived,
        dna_history=dna_history,
        ai_configured=ai_configured,
    )


@app.route("/phrases")
def phrases_page():
    data = load_works()
    phrases = data.get("phrases", [])
    return render_template("phrases.html", phrases=phrases)


@app.route("/api/ai/extract_phrases_all", methods=["POST"])
def ai_extract_phrases_all():
    data = load_works()
    works = data.get("works", [])
    if not works:
        return jsonify({"success": False, "error": "没有作品可供提炼"})

    ai = AIService(data.get("settings", {}))
    all_phrases = []

    try:
        for work in works:
            # Extract phrases for this work
            phrases = ai.extract_best_phrases(work.get("content", ""))
            for p in phrases:
                all_phrases.append(
                    {
                        "text": p,
                        "work_id": work.get("id"),
                        "work_title": work.get("title"),
                    }
                )

        # Save phrases to data store
        data["phrases"] = all_phrases
        from utils import save_works

        save_works(data)

        return jsonify({"success": True, "count": len(all_phrases)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/ai/generate_dna", methods=["POST"])
def generate_dna():
    """Generates Literary DNA using AI."""
    data = load_works()
    works = _active_works(data.get("works", []))

    if not works:
        return jsonify({"success": False, "error": "没有足够的文字来分析"})

    # Gather a comprehensive sample of text
    # Strategy: Distributed sampling across the entire timeline
    sample_texts = []

    # Sort works by date (newest first)
    sorted_works = sorted(works, key=lambda x: x.get("added_date", ""), reverse=True)

    total_works_count = len(sorted_works)
    target_sample_count = 50  # Aim to sample up to 50 works

    if total_works_count <= target_sample_count:
        selected_indices = range(total_works_count)
    else:
        # Uniformly distribute indices
        step = total_works_count / target_sample_count
        selected_indices = [int(i * step) for i in range(target_sample_count)]

    total_len = 0
    MAX_TOTAL_CHARS = 25000

    for i in selected_indices:
        if i >= total_works_count:
            break
        w = sorted_works[i]

        content = w.get("content", "")
        title = w.get("title", "未命名")

        # Take a significant chunk but limit per work to allow more diversity
        if len(content) > 600:
            text_segment = content[:600] + "..."
        else:
            text_segment = content

        sample_texts.append(f"作品以包含标题《{title}》的片段开始：\n{text_segment}")

        total_len += len(text_segment)
        if total_len > MAX_TOTAL_CHARS:
            break

    full_sample = "\n\n".join(sample_texts)

    ai = AIService(data.get("settings", {}))
    if not ai.is_configured():
        return jsonify({"success": False, "error": "AI 服务未配置"})

    try:
        dna = ai.generate_literary_dna(full_sample)
        if dna:
            # Save to file
            dna_file = os.path.join(app.root_path, "data", "literary_dna.json")
            with open(dna_file, "w", encoding="utf-8") as f:
                json.dump(dna, f, ensure_ascii=False, indent=2)

            # Save history for evolution tracking
            history_file = os.path.join(app.root_path, "data", "dna_history.json")
            history = []
            if os.path.exists(history_file):
                try:
                    with open(history_file, "r", encoding="utf-8") as f:
                        history = json.load(f)
                except (json.JSONDecodeError, IOError):
                    history = []

            # Add new entry at front (keep max 5)
            history.insert(
                0,
                {
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "dna": dna,
                    "work_count": len(works),
                },
            )
            history = history[:5]

            with open(history_file, "w", encoding="utf-8") as f:
                json.dump(history, f, ensure_ascii=False, indent=2)

            return jsonify({"success": True, "dna": dna, "history": history})
        else:
            return jsonify({"success": False, "error": "AI 未返回有效数据"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/ai/generate_dna_report", methods=["POST"])
def generate_dna_report():
    """Generate an elegant literary report card based on existing DNA."""
    dna_file = os.path.join(app.root_path, "data", "literary_dna.json")
    if not os.path.exists(dna_file):
        return jsonify({"success": False, "error": "请先生成文学基因"})

    try:
        with open(dna_file, "r", encoding="utf-8") as f:
            dna = json.load(f)
    except (json.JSONDecodeError, IOError):
        return jsonify({"success": False, "error": "无法读取基因数据"})

    data = load_works()
    settings = data.get("settings", {})
    ai = AIService(settings)
    if not ai.is_configured():
        return jsonify({"success": False, "error": "AI 服务未配置"})

    try:
        report = ai.generate_dna_report(dna)
        return jsonify({"success": True, "report": report})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/ai/generate_dna_suggestions", methods=["POST"])
def generate_dna_suggestions():
    """Generate writing suggestions based on DNA."""
    dna_file = os.path.join(app.root_path, "data", "literary_dna.json")
    if not os.path.exists(dna_file):
        return jsonify({"success": False, "error": "请先生成文学基因"})

    try:
        with open(dna_file, "r", encoding="utf-8") as f:
            dna = json.load(f)
    except (json.JSONDecodeError, IOError):
        return jsonify({"success": False, "error": "无法读取基因数据"})

    data = load_works()
    settings = data.get("settings", {})
    ai = AIService(settings)
    if not ai.is_configured():
        return jsonify({"success": False, "error": "AI 服务未配置"})

    try:
        suggestions = ai.generate_dna_suggestions(dna)
        return jsonify({"success": True, "suggestions": suggestions})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/ai/autocomplete", methods=["POST"])
def ai_autocomplete():
    context = request.json.get("context", "")
    work_type = request.json.get("work_type", "prose")

    if not context:
        return jsonify({"suggestion": ""})

    # Try to load existing DNA for personalization
    dna = {}
    dna_file = os.path.join(app.root_path, "data", "literary_dna.json")
    if os.path.exists(dna_file):
        try:
            with open(dna_file, "r", encoding="utf-8") as f:
                dna = json.load(f)
        except (json.JSONDecodeError, IOError):
            pass

    data = load_works()
    works = _active_works(data.get("works", []))
    embeddings_index = load_embeddings_index()
    relevant_works = []

    ai = AIService(data.get("settings", {}))

    if embeddings_index:
        query_vector = ai.create_embedding(context, max_chars=1200)
        retrieved = retrieve_top_k_works_by_embedding(query_vector, embeddings_index, top_k=5)
        ids = {item.get("id") for item in retrieved if item.get("id") is not None}
        relevant_works = [w for w in works if w.get("id") in ids]
    else:
        relevant_works = retrieve_relevant_works(context, works, top_k=5)

    try:
        suggestion = ai.generate_continuation(context, work_type, dna, relevant_works)
        return jsonify({"suggestion": suggestion})
    except Exception as e:
        print(f"Autocomplete Error: {e}")
        return jsonify({"suggestion": ""})


@app.route("/api/ai/build_rag_index", methods=["POST"])
def build_rag_index():
    data = load_works()
    works = _active_works(data.get("works", []))
    ai = AIService(data.get("settings", {}))

    if not ai.is_configured():
        return jsonify({"success": False, "error": "AI 服务未配置，无法生成 RAG 索引"})

    embeddings = []
    for work in works:
        text = (work.get("excerpt") or work.get("content", ""))[:1200]
        if not text:
            continue

        try:
            vector = ai.create_embedding(text, max_chars=1200)
            embeddings.append(
                {
                    "id": work.get("id"),
                    "title": work.get("title", ""),
                    "vector": vector,
                    "text": text,
                }
            )
        except Exception as e:
            print(f"构建 RAG 索引时跳过作品 {work.get('id')}：{e}")

    save_embeddings_index(embeddings)
    return jsonify({"success": True, "count": len(embeddings)})


import random


@app.route("/api/random_motto", methods=["GET"])
def get_random_motto():
    data = load_works()
    works = data.get("works", [])

    if not works:
        return jsonify(
            {"motto": "笔下无字，心中有光。", "source": "系统", "title": "无题"}
        )

    # Filter works with content
    valid_works = [w for w in works if w.get("content") and len(w.get("content")) > 10]
    if not valid_works:
        return jsonify({"motto": "创作从零开始。", "source": "系统", "title": "无题"})

    # Attempt to find a good sentence
    for _ in range(5):  # Retry a few times to get a good one
        work = random.choice(valid_works)
        content = work["content"]
        # Split by common sentence terminators using regex
        sentences = re.split(r"[。！？\n]", content)
        # Filter for reasonable length (5-30 chars)
        candidates = [s.strip() for s in sentences if 5 < len(s.strip()) < 40]

        if candidates:
            motto = random.choice(candidates)
            return jsonify(
                {
                    "motto": motto,
                    "source": work.get("writing_date", "未知日期"),
                    "title": work["title"],
                }
            )

    # Fallback if retry fails
    return jsonify({"motto": "灵感在转角处等你。", "source": "系统", "title": "提示"})


# ─── Annotation Routes ─────────────────────────────────────

# ─── Annotation Routes ─────────────────────────────────────


@app.route("/ai-lab")
def ai_lab():
    return render_template("ai_analysis.html")


@app.route("/review/<work_id>")
def review_room(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if not work:
        flash("作品不存在", "error")
        return redirect(url_for("library"))
    return render_template("review.html", work=work)


@app.route("/work/<work_id>/annotate", methods=["POST"])
def add_annotation(work_id):
    """Add annotation to a work with proper error handling and validation"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    if "annotations" not in work:
        work["annotations"] = []

    try:
        start_idx = int(request.form.get("start", 0))
        end_idx = int(request.form.get("end", 0))
    except (ValueError, TypeError):
        return jsonify({"success": False, "error": "Invalid indices"}), 400

    annotation = {
        "id": str(uuid.uuid4()),
        "start": start_idx,
        "end": end_idx,
        "text": request.form.get("text", ""),
        "note": request.form.get("note", ""),
        "type": request.form.get("type", "general"),
        "tags": [],
        "priority": 0,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }

    # Parse tags if provided
    tags_str = request.form.get("tags", "")
    if tags_str:
        annotation["tags"] = [t.strip() for t in tags_str.split(",") if t.strip()]

    # Parse priority if provided
    try:
        annotation["priority"] = int(request.form.get("priority", 0))
    except (ValueError, TypeError):
        pass

    work["annotations"].append(annotation)
    work["annotations"].sort(key=lambda x: x["start"])
    save_works(data)
    return jsonify({"success": True, "annotation": annotation})


@app.route("/work/<work_id>/annotation/<annotation_id>/edit", methods=["POST"])
def edit_annotation(work_id, annotation_id):
    """Edit an existing annotation"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work or "annotations" not in work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    annotation = next(
        (a for a in work["annotations"] if str(a.get("id")) == str(annotation_id)),
        None,
    )
    if not annotation:
        return jsonify({"success": False, "error": "Annotation not found"}), 404

    # Update fields if provided
    if "note" in request.form:
        annotation["note"] = request.form["note"]
    if "type" in request.form:
        annotation["type"] = request.form["type"]
    if "tags" in request.form:
        tags_str = request.form["tags"]
        annotation["tags"] = [t.strip() for t in tags_str.split(",") if t.strip()]
    if "priority" in request.form:
        try:
            annotation["priority"] = int(request.form["priority"])
        except (ValueError, TypeError):
            pass

    annotation["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    save_works(data)
    return jsonify({"success": True, "annotation": annotation})


@app.route("/work/<work_id>/annotation/<annotation_id>/delete", methods=["POST"])
def delete_annotation(work_id, annotation_id):
    """Delete an annotation from a work"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work or "annotations" not in work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    original_count = len(work["annotations"])
    work["annotations"] = [
        a for a in work["annotations"] if str(a.get("id")) != str(annotation_id)
    ]

    if len(work["annotations"]) == original_count:
        return jsonify({"success": False, "error": "Annotation not found"}), 404

    save_works(data)
    return jsonify({"success": True})


@app.route("/work/<work_id>/annotations/delete_all", methods=["POST"])
def delete_all_annotations(work_id):
    """Delete all annotations from a work"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    count = len(work.get("annotations", []))
    work["annotations"] = []
    save_works(data)
    return jsonify({"success": True, "deleted_count": count})


@app.route("/work/<work_id>/annotations/export")
def export_annotations(work_id):
    """Export annotations as JSON or text"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    annotations = work.get("annotations", [])
    fmt = request.args.get("format", "json")

    if fmt == "text":
        lines = [f"《{work['title']}》批注导出", "=" * 40, ""]
        type_names = {
            "invalid": "无效写作",
            "resistance": "叙事阻力",
            "spark": "神来之笔",
            "mimicry": "模仿痕迹",
        }
        for ann in annotations:
            type_label = type_names.get(ann.get("type", ""), "一般批注")
            lines.append(f"[{type_label}] {ann.get('created_at', '')}")
            lines.append(f"原文：{ann.get('text', '')}")
            lines.append(f"批注：{ann.get('note', '')}")
            if ann.get("tags"):
                lines.append(f"标签：{', '.join(ann['tags'])}")
            lines.append("")
        return (
            "\n".join(lines),
            200,
            {
                "Content-Type": "text/plain; charset=utf-8",
                "Content-Disposition": f"attachment; filename={work['title']}_annotations.txt",
            },
        )
    else:
        return jsonify(
            {"success": True, "annotations": annotations, "work_title": work["title"]}
        )


@app.route("/work/<work_id>/annotations/stats")
def annotation_stats(work_id):
    """Get annotation statistics for a work"""
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "Work not found"}), 404

    annotations = work.get("annotations", [])

    # Count by type
    type_counts = {}
    for ann in annotations:
        t = ann.get("type", "general")
        type_counts[t] = type_counts.get(t, 0) + 1

    # Count by tags
    tag_counts = {}
    for ann in annotations:
        for tag in ann.get("tags", []):
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    # Recent annotations (last 7 days)
    now = datetime.now()
    recent_count = 0
    for ann in annotations:
        try:
            created = datetime.strptime(ann["created_at"], "%Y-%m-%d %H:%M")
            if (now - created).days <= 7:
                recent_count += 1
        except (ValueError, KeyError):
            pass

    return jsonify(
        {
            "success": True,
            "total": len(annotations),
            "by_type": type_counts,
            "by_tag": tag_counts,
            "recent_7_days": recent_count,
        }
    )


# ─── AI Analysis Routes ────────────────────────────────────


@app.route("/api/ai/analyze_work/<work_id>", methods=["POST"])
def ai_analyze_work(work_id):
    data = load_works()
    work = next((w for w in data["works"] if w["id"] == work_id), None)
    if not work:
        return jsonify({"error": "Work not found"}), 404

    analysis_type = request.json.get("type")
    # Optional parameters
    persona = request.json.get("persona", "general")

    ai = AIService(data["settings"])

    try:
        if analysis_type == "deep_theme":
            result = ai.analyze_deep_theme(work["content"])
        elif analysis_type == "reader_sim":
            result = ai.simulate_reader_feedback(work["content"], persona)
        elif analysis_type == "tags":
            result = ai.suggest_tags(work["content"])
        elif analysis_type == "difficulty":
            result = ai.assess_difficulty(work["content"])
        else:
            return jsonify({"error": "Unknown analysis type"}), 400

        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/analyze_global_stream", methods=["POST"])
def ai_analyze_global_stream():
    """Stream global analysis"""
    data = load_works()
    works = data.get("works", [])
    if not works:
        return jsonify({"error": "No works to analyze"}), 400

    analysis_type = request.json.get("type")
    ai = AIService(data["settings"])

    # Prepare sample text (concatenate excerpts or first N chars of each work)
    # Sort by date for evolution analysis
    works_with_date = [w for w in works if w.get("writing_date")]
    # Simple sort if possible, otherwise use original order

    # Sample text for fingerprint/coordinates
    sample_text = "\n\n".join(
        [w["content"][:2000] for w in works[:10]]
    )  # Limit to 10 works * 2000 chars to avoid context overflow

    try:
        if analysis_type == "fingerprint":
            # For streaming, we need to get a generator from the AIService
            # We'll modify the AIService methods to support streaming later
            # For now, we'll fall back to non-streaming
            result = ai.generate_style_fingerprint(sample_text)

            def generate():
                yield result

            return app.response_class(generate(), mimetype="text/plain")
        elif analysis_type == "coordinates":
            result = ai.get_literary_coordinates(sample_text)

            def generate():
                yield result

            return app.response_class(generate(), mimetype="text/plain")
        elif analysis_type == "evolution":
            # Needs chronological order
            sorted_works = sorted(
                works, key=lambda x: x.get("writing_date", "") or "", reverse=False
            )
            chron_samples = [
                {
                    "date": w.get("writing_date", "Unknown"),
                    "content_sample": w["content"][:500],
                }
                for w in sorted_works
            ]
            result = ai.analyze_evolution(chron_samples)

            def generate():
                yield result

            return app.response_class(generate(), mimetype="text/plain")
        else:
            return jsonify({"error": "Unknown analysis type"}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/ai/analyze_collection", methods=["POST"])
def ai_analyze_collection():
    data = load_works()
    analysis_type = request.json.get("type") or request.json.get("analysis_type")
    ai = AIService(data["settings"])

    works = _active_works(data.get("works", []))

    if not works:
        return jsonify({"success": False, "error": "暂无作品"}), 400

    works_meta = [
        {
            "id": w["id"],
            "title": w["title"],
            "summary_or_excerpt": w["excerpt"],
            "char_count": w.get("char_count", 0),
        }
        for w in works
    ]

    def prepare_works_for_batch():
        def summary_for_work(w):
            excerpt = w.get("excerpt")
            if excerpt and excerpt.strip():
                return excerpt.strip()
            content = w.get("content", "").strip()
            if content:
                return content[:400] + ("..." if len(content) > 400 else "")
            return ""

        result = []
        for w in works:
            summary = summary_for_work(w)
            if summary:
                result.append(f"《{w.get('title', '无题')}》\n{summary}")
        return result

    def prepare_evolution_periods():
        works_sorted = sorted(
            [w for w in works if w.get("writing_date")],
            key=lambda x: x.get("writing_date", ""),
        )
        if not works_sorted:
            return []

        def get_period(date_str):
            if not date_str:
                return "早期"

            # Clean up spaces and try to parse various date formats
            cleaned = re.sub(r"\s+", "", date_str)

            # Try ISO format: 2026-02-15
            iso_match = re.search(r"^(\d{4})-(\d{1,2})(?:-|$)", cleaned)
            if iso_match:
                year, month = iso_match.groups()
                quarter = (int(month) - 1) // 3 + 1
                return f"{year}年Q{quarter}"

            # Try Chinese format: 2026年2月2日 or 2026年2月
            cn_match = re.search(r"^(\d{4})年(\d{1,2})月", cleaned)
            if cn_match:
                year, month = cn_match.groups()
                quarter = (int(month) - 1) // 3 + 1
                return f"{year}年Q{quarter}"

            # Try year only: 2026年 or just 2026
            year_match = re.search(r"^(\d{4})年?", cleaned)
            if year_match:
                return f"{year_match.group(1)}年"

            return "早期"

        periods = {}
        for w in works_sorted:
            period = get_period(w.get("writing_date", ""))
            if period not in periods:
                periods[period] = []
            sample = w.get("excerpt", "") or w.get("content", "")[:400]
            periods[period].append(f"《{w.get('title', '无题')}》\n{sample}")

        return [{"name": k, "works": v} for k, v in periods.items()]

    try:
        if analysis_type == "sorting":
            result = ai.suggest_sorting(works_meta)
        elif analysis_type == "sections":
            result = ai.suggest_sections(works_meta)
        elif analysis_type == "gaps":
            works_list = prepare_works_for_batch()
            if len(works_list) <= 5:
                summaries = "\n".join(works_list)
                result = ai.gap_analysis(summaries)
            else:
                batch_results = ai.batch_analyze_themes(works_list, batch_size=5)
                result = ai.synthesize_gap_analysis(batch_results)
        elif analysis_type == "fingerprint":
            works_list = prepare_works_for_batch()
            if len(works_list) <= 5:
                result = ai.generate_style_fingerprint("\n\n".join(works_list))
            else:
                batch_results = ai.batch_analyze_works(works_list, batch_size=5)
                result = ai.synthesize_style_fingerprint(batch_results)
        elif analysis_type == "coordinates":
            works_list = prepare_works_for_batch()
            if len(works_list) <= 5:
                result = ai.get_literary_coordinates("\n\n".join(works_list))
            else:
                batch_results = ai.batch_analyze_works(works_list, batch_size=5)
                result = ai.synthesize_literary_coordinates(batch_results)
        elif analysis_type == "evolution":
            periods = prepare_evolution_periods()
            if len(periods) <= 2:
                chronological = [
                    {
                        "date": w.get("writing_date", ""),
                        "title": w.get("title", ""),
                        "content_sample": w.get("excerpt", "")
                        or w.get("content", "")[:400],
                    }
                    for w in sorted(
                        [w for w in works if w.get("writing_date")],
                        key=lambda x: x.get("writing_date", ""),
                    )
                ]
                result = (
                    ai.analyze_evolution(chronological)
                    if chronological
                    else "暂无作品数据"
                )
            else:
                batch_results = ai.batch_analyze_evolution(periods)
                result = ai.synthesize_evolution(batch_results)
        elif analysis_type == "full_diagnosis":
            works_list = prepare_works_for_batch()
            periods = prepare_evolution_periods()

            if len(works_list) <= 5:
                fingerprint = (
                    ai.generate_style_fingerprint("\n\n".join(works_list))
                    if works_list
                    else "暂无作品"
                )
                coordinates = (
                    ai.get_literary_coordinates("\n\n".join(works_list))
                    if works_list
                    else "暂无作品"
                )
            else:
                batch_results = ai.batch_analyze_works(works_list, batch_size=5)
                fingerprint = ai.synthesize_style_fingerprint(batch_results)
                coordinates = ai.synthesize_literary_coordinates(batch_results)

            if len(periods) <= 2 and periods:
                chronological = [
                    {
                        "date": w.get("writing_date", ""),
                        "title": w.get("title", ""),
                        "content_sample": w.get("excerpt", "")
                        or w.get("content", "")[:400],
                    }
                    for w in sorted(
                        [w for w in works if w.get("writing_date")],
                        key=lambda x: x.get("writing_date", ""),
                    )
                ]
                evolution = (
                    ai.analyze_evolution(chronological)
                    if chronological
                    else "暂无作品数据"
                )
            elif periods:
                batch_results = ai.batch_analyze_evolution(periods)
                evolution = ai.synthesize_evolution(batch_results)
            else:
                evolution = "暂无作品数据"

            return jsonify(
                {
                    "success": True,
                    "fingerprint": fingerprint,
                    "coordinates": coordinates,
                    "evolution": evolution,
                }
            )
        else:
            return jsonify({"error": "Unknown analysis type"}), 400

        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/generate_outline", methods=["POST"])
def ai_generate_outline():
    req_data = request.get_json()
    text = req_data.get("text", "").strip()
    work_id = req_data.get("work_id")

    if not text:
        return jsonify({"success": False, "error": "请提供要分析的文本"}), 400

    try:
        full_data = load_works()
        ai = AIService(full_data["settings"])
        result = ai.generate_outline(text)

        if result:
            # If work_id is provided, persist it immediately
            if work_id is not None and work_id != "":
                work = next(
                    (w for w in full_data["works"] if str(w.get("id")) == str(work_id)),
                    None,
                )
                if work:
                    work["outline_data"] = result
                    work["outline_input"] = text
                    save_works(full_data)

            return jsonify({"success": True, "outline": result})
        else:
            return jsonify({"success": False, "error": "生成大纲失败"}), 500

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/stats")
def api_stats():
    data = load_works()
    works = data.get("works", [])
    total_chars = sum(w.get("char_count", 0) for w in works)
    categories = {}
    for w in works:
        cat = w.get("category", "未分类")
        categories[cat] = categories.get(cat, 0) + 1

    return jsonify(
        {
            "total_works": len(works),
            "total_chars": total_chars,
            "categories": categories,
            "word_freq": _get_word_frequency(works),
            "sentence_stats": _get_sentence_stats(works),
        }
    )


def _get_word_frequency(works):
    all_content = "".join([w.get("content", "") for w in works])
    # Basic stop words (expand as needed)
    stop_words = {
        "的",
        "了",
        "在",
        "是",
        "我",
        "有",
        "和",
        "就",
        "不",
        "人",
        "都",
        "一",
        "一个",
        "上",
        "也",
        "很",
        "到",
        "说",
        "要",
        "去",
        "你",
        "会",
        "着",
        "没有",
        "看",
        "好",
        "自己",
        "这",
        "\n",
        " ",
        "\u3000",
        "，",
        "。",
        "？",
        "！",
        "：",
        "“",
        "”",
        "、",
    }

    words = jieba.cut(all_content)
    filtered_words = [w for w in words if w not in stop_words and len(w.strip()) > 0]
    return Counter(filtered_words).most_common(20)


def _get_sentence_stats(works):
    all_content = "".join([w.get("content", "") for w in works])
    if not all_content:
        return {"avg_len": 0, "max_len": 0}

    import re

    sentences = re.split(r"[。！？\n]", all_content)
    lengths = [len(s.strip()) for s in sentences if s.strip()]

    if not lengths:
        return {"avg_len": 0, "max_len": 0}

    return {"avg_len": round(sum(lengths) / len(lengths), 1), "max_len": max(lengths)}


# ─── 新增：智能分析API ────────────────────────────────────────


@app.route("/api/analysis/suggest-tags/<work_id>", methods=["POST"])
def api_suggest_tags(work_id):
    """为单篇作品建议标签"""
    data = load_works()
    work = next((w for w in data.get("works", []) if str(w.get("id")) == work_id), None)

    if not work:
        return jsonify({"success": False, "error": "作品不存在"}), 404

    content = work.get("content", "")
    if not content:
        return jsonify({"success": False, "error": "作品内容为空"}), 400

    try:
        suggested = suggest_tags(content, max_tags=8)
        existing = work.get("tags", [])
        # 过滤掉已有的标签
        new_tags = [t for t in suggested if t not in existing]

        return jsonify(
            {"success": True, "suggested_tags": new_tags, "existing_tags": existing}
        )
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/analysis/word-frequency/<work_id>", methods=["POST"])
def api_word_frequency(work_id):
    """分析单篇作品的字词频"""
    data = load_works()
    work = next((w for w in data.get("works", []) if str(w.get("id")) == work_id), None)

    if not work:
        return jsonify({"success": False, "error": "作品不存在"}), 404

    content = work.get("content", "")
    if not content:
        return jsonify({"success": False, "error": "作品内容为空"}), 400

    try:
        analysis = analyze_word_frequency(content, top_n=20)
        return jsonify({"success": True, "analysis": analysis})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/analysis/global-frequency", methods=["POST"])
def api_global_frequency():
    """分析全局的字词频"""
    data = load_works()
    works = _active_works(data.get("works", []))

    if not works:
        return jsonify({"success": False, "error": "没有作品"}), 400

    try:
        analysis = analyze_global_word_frequency(works, top_n=30)
        return jsonify({"success": True, "analysis": analysis})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ── Sentence Analysis ───────────────────────────────────────────
import re

SENTENCE_DELIMITERS = re.compile(
    r"[。！？；：、，「」『』【】《》……——\.\!\?\;\:,\"\'\(\)\[\]]+"
)


@app.route("/api/analysis/sentences/<work_id>", methods=["GET"])
def api_sentence_analysis(work_id):
    """分析作品的句子数据"""
    data = load_works()
    work = next((w for w in data.get("works", []) if w.get("id") == work_id), None)

    if not work:
        return jsonify({"success": False, "error": "作品不存在"}), 404

    content = work.get("content", "")
    if not content:
        return jsonify({"success": True, "sentences": [], "stats": {}})

    # Split content into sentences
    segments = SENTENCE_DELIMITERS.split(content)
    sentences = []
    for seg in segments:
        seg = seg.strip()
        if seg:
            char_count = len(seg)
            sentences.append(
                {
                    "text": seg[:25] + "..." if len(seg) > 25 else seg,
                    "chars": char_count,
                    "full": seg,
                }
            )

    if not sentences:
        return jsonify({"success": True, "sentences": [], "stats": {}})

    char_counts = [s["chars"] for s in sentences]
    total_chars = sum(char_counts)

    stats = {
        "total": len(sentences),
        "max": max(char_counts),
        "min": min(char_counts),
        "avg": round(total_chars / len(sentences), 1),
        "total_chars": total_chars,
    }

    return jsonify({"success": True, "sentences": sentences, "stats": stats})


# ── Ideas Notebook ──────────────────────────────────────────────


@app.route("/ideas")
def ideas_page():
    data = load_works()
    ideas = data.get("ideas", [])
    ideas.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return render_template("ideas.html", ideas=ideas)


@app.route("/api/ideas/add", methods=["POST"])
def api_add_idea():
    data = load_works()
    if "ideas" not in data:
        data["ideas"] = []
    req = request.json or {}
    idea = {
        "id": str(uuid.uuid4()),
        "text": req.get("text", "").strip(),
        "tag": req.get("tag", "").strip(),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "pinned": False,
    }
    if not idea["text"]:
        return jsonify({"success": False, "error": "内容不能为空"}), 400
    data["ideas"].insert(0, idea)
    save_works(data)
    return jsonify({"success": True, "idea": idea})


@app.route("/api/ideas/<idea_id>/update", methods=["POST"])
def api_update_idea(idea_id):
    data = load_works()
    ideas = data.get("ideas", [])
    idea = next((i for i in ideas if i["id"] == idea_id), None)
    if not idea:
        return jsonify({"success": False, "error": "未找到"}), 404
    req = request.json or {}
    if "text" in req:
        idea["text"] = req["text"].strip()
    if "tag" in req:
        idea["tag"] = req["tag"].strip()
    if "pinned" in req:
        idea["pinned"] = bool(req["pinned"])
    save_works(data)
    return jsonify({"success": True, "idea": idea})


@app.route("/api/ideas/<idea_id>/delete", methods=["POST"])
def api_delete_idea(idea_id):
    data = load_works()
    ideas = data.get("ideas", [])
    data["ideas"] = [i for i in ideas if i["id"] != idea_id]
    save_works(data)
    return jsonify({"success": True})


# ── Backup ──────────────────────────────────────────────────────


@app.route("/api/backup")
def api_backup():
    data = load_works()
    backup = json.dumps(data, ensure_ascii=False, indent=2)
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    buf = io.BytesIO(backup.encode("utf-8"))
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/json",
        as_attachment=True,
        download_name=f"backup_{ts}.json",
    )


# ── Reading Mode ────────────────────────────────────────────────


@app.route("/read/<work_id>")
def reading_mode(work_id):
    data = load_works()
    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        flash("作品不存在", "error")
        return redirect(url_for("library"))
    return render_template("reading.html", work=work)


# ─── Enhanced AI Lab Routes ─────────────────────────────────────


@app.route("/api/ai/compare_works", methods=["POST"])
def ai_compare_works():
    """Compare two works side by side"""
    data = load_works()
    req = request.json or {}
    work_id1 = req.get("work_id1")
    work_id2 = req.get("work_id2")

    work1 = next((w for w in data["works"] if str(w.get("id")) == str(work_id1)), None)
    work2 = next((w for w in data["works"] if str(w.get("id")) == str(work_id2)), None)

    if not work1 or not work2:
        return jsonify({"success": False, "error": "未找到作品"}), 404

    ai = AIService(data["settings"])
    try:
        result = ai.compare_two_works(
            work1["content"][:3000],
            work2["content"][:3000],
            work1.get("title", ""),
            work2.get("title", ""),
        )
        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/diagnose_block", methods=["POST"])
def ai_diagnose_block():
    """Diagnose writing blocks and issues"""
    data = load_works()
    req = request.json or {}
    work_id = req.get("work_id")

    work = next((w for w in data["works"] if str(w.get("id")) == str(work_id)), None)
    if not work:
        return jsonify({"success": False, "error": "未找到作品"}), 404

    ai = AIService(data["settings"])
    try:
        result = ai.diagnose_writing_block(work["content"][:5000])
        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/generate_inspo", methods=["POST"])
def ai_generate_inspo():
    """Generate writing inspiration based on existing works"""
    data = load_works()
    works = data.get("works", [])
    if not works:
        return jsonify({"success": False, "error": "没有作品可供分析"}), 400

    ai = AIService(data["settings"])
    try:
        sample = "\n\n".join([w["content"][:1000] for w in works[:5]])
        result = ai.generate_inspiration(sample)
        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/custom_query", methods=["POST"])
def ai_custom_query():
    """Allow custom questions about the works"""
    data = load_works()
    req = request.json or {}
    question = req.get("question", "").strip()
    work_id = req.get("work_id")

    if not question:
        return jsonify({"success": False, "error": "请输入问题"}), 400

    ai = AIService(data["settings"])
    try:
        if work_id:
            work = next(
                (w for w in data["works"] if str(w.get("id")) == str(work_id)), None
            )
            if not work:
                return jsonify({"success": False, "error": "未找到作品"}), 404
            context = work["content"][:5000]
        else:
            works = data.get("works", [])
            context = "\n\n".join(
                [
                    f"《{w.get('title', '无题')}》\n{w['content'][:800]}"
                    for w in works[:5]
                ]
            )

        result = ai.answer_custom_question(question, context)
        return jsonify({"success": True, "result": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/ai/save_analysis", methods=["POST"])
def save_analysis():
    """Save analysis result to history"""
    data = load_works()
    if "ai_history" not in data:
        data["ai_history"] = []

    req = request.json or {}
    entry = {
        "id": str(uuid.uuid4()),
        "type": req.get("type", "unknown"),
        "title": req.get("title", ""),
        "result": req.get("result", ""),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    data["ai_history"].insert(0, entry)
    # Keep only last 50 entries
    data["ai_history"] = data["ai_history"][:50]
    save_works(data)
    return jsonify({"success": True, "entry": entry})


@app.route("/api/ai/history")
def get_analysis_history():
    """Get analysis history"""
    data = load_works()
    history = data.get("ai_history", [])
    return jsonify({"success": True, "history": history})


@app.route("/api/ai/history/<entry_id>/delete", methods=["POST"])
def delete_analysis_history(entry_id):
    """Delete an analysis history entry"""
    data = load_works()
    history = data.get("ai_history", [])
    data["ai_history"] = [h for h in history if h.get("id") != entry_id]
    save_works(data)
    return jsonify({"success": True})


@app.route("/api/ai/export_report", methods=["POST"])
def export_ai_report():
    """Export analysis as text report"""
    req = request.json or {}
    title = req.get("title", "AI 分析报告")
    content = req.get("content", "")
    analysis_type = req.get("type", "")

    report = f"""{"=" * 50}
{title}
{"=" * 50}

分析类型：{analysis_type}
导出时间：{datetime.now().strftime("%Y-%m-%d %H:%M")}

{"-" * 50}

{content}

{"-" * 50}
由 Literary Portfolio AI 研习室生成
"""
    return (
        report,
        200,
        {
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Disposition": f"attachment; filename=ai_report_{datetime.now().strftime('%Y%m%d_%H%M')}.txt",
        },
    )


@app.route("/api/ai/visualization/<viz_type>")
def ai_visualization(viz_type):
    """Get data for visualizations"""
    data = load_works()
    works = _active_works(data.get("works", []))

    if viz_type == "wordcloud":
        # Word frequency for word cloud
        from analysis import analyze_global_word_frequency

        freq = analyze_global_word_frequency(works, top_n=50)
        return jsonify({"success": True, "data": freq})

    elif viz_type == "radar":
        # Style radar chart data
        ai = AIService(data["settings"])
        try:
            sample = "\n\n".join([w["content"][:1500] for w in works[:5]])
            result = ai.generate_style_radar(sample)
            return jsonify({"success": True, "data": result})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 500

    elif viz_type == "emotion":
        # Emotion curve data
        ai = AIService(data["settings"])
        try:
            sample = "\n\n".join([w["content"][:2000] for w in works[:3]])
            result = ai.analyze_emotion_curve(sample)
            return jsonify({"success": True, "data": result})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 500

    return jsonify({"success": False, "error": "未知的可视化类型"}), 400


# ── Literary Galaxy ────────────────────────────────────────────


@app.route("/galaxy")
def galaxy():
    """Literary Galaxy visualization."""
    data = load_works()
    works = _active_works(data.get("works", []))
    galaxy_data = generate_literary_galaxy_data(works)
    return render_template("galaxy.html", galaxy_data=galaxy_data)


# ─── Works Listing API ─────────────────────────────────────
@app.route("/api/works/list")
def api_works_list():
    """Return a list of active works for selectors"""
    data = load_works()
    works = _active_works(data.get("works", []))
    result = [
        {
            "id": w.get("id"),
            "title": w.get("title", "无题"),
            "char_count": w.get("char_count", 0),
            "writing_date": w.get("writing_date", ""),
            "excerpt": w.get("excerpt", ""),
        }
        for w in works
    ]
    return jsonify({"success": True, "works": result})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
