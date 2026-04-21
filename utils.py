import os
import json
import uuid
import chardet
import re
from datetime import datetime
from collections import Counter
import jieba

STANDARD_TYPES = [
    "诗歌",
    "古诗",
    "散文",
    "短文",
    "短篇",
    "长篇",
    "杂文",
    "评论",
    "其他",
]

from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.units import mm, cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import HexColor
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak,
    Frame,
    PageTemplate,
    BaseDocTemplate,
    NextPageTemplate,
    Table,
    TableStyle,
    KeepTogether,
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_JUSTIFY, TA_RIGHT
from reportlab.platypus.flowables import HRFlowable

# Config
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
EXPORT_FOLDER = os.path.join(os.path.dirname(__file__), "exports")
DATA_FILE = os.path.join(os.path.dirname(__file__), "data", "works.json")
ALLOWED_EXTENSIONS = {"txt", "docx", "md"}

# Ensure directories exist
for folder in [UPLOAD_FOLDER, EXPORT_FOLDER, os.path.dirname(DATA_FILE)]:
    os.makedirs(folder, exist_ok=True)

# ─── Data Management ───────────────────────────────────────


def load_works():
    default = {
        "works": [],
        "collections": [],
        "settings": {
            "author_name": "佚名",
            "collection_title": "文集",
            "subtitle": "",
            "page_size": "A4",
            "font_size": 12,
            "include_toc": True,
            "include_page_numbers": True,
            "header_style": "traditional",
        },
        "ai_settings": {
            "active_provider": "kimi",
            "kimi_key": "",
            "openrouter_key": "",
            "groq_key": "",
            "model": "moonshot-v1-8k",
        },
    }

    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except Exception:
                return default

        # Normalize older/simple formats where the JSON is a list of works
        if isinstance(data, list):
            default["works"] = data
            return default

        # If it's a dict, ensure required keys exist
        if isinstance(data, dict):
            if "works" not in data:
                data["works"] = []

            # Migration: categories (list) -> type (str) + categories (tags list)
            for w in data["works"]:
                # Ensure categories is a list
                if "categories" not in w:
                    old_cat = w.get("category", "未分类")
                    w["categories"] = [old_cat] if old_cat else ["未分类"]

                # Extract 'type' if missing
                if "type" not in w or not w["type"] or w["type"] == "未分类":
                    found_type = "其他"
                    remaining_cats = []
                    for cat in w.get("categories", []):
                        if cat in STANDARD_TYPES and found_type == "其他":
                            found_type = cat
                        else:
                            remaining_cats.append(cat)
                    w["type"] = found_type
                    w["categories"] = remaining_cats

                # backward compatibility for old code
                if "category" not in w:
                    w["category"] = w["type"]

            if "collections" not in data:
                data["collections"] = []
            if "custom_categories" not in data:
                data["custom_categories"] = []
            if "settings" not in data:
                data["settings"] = default["settings"]
            return data

    return default


def save_works(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

EMBEDDINGS_FILE = os.path.join(os.path.dirname(__file__), "data", "work_embeddings.json")


def save_embeddings_index(index):
    with open(EMBEDDINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)


def load_embeddings_index():
    if not os.path.exists(EMBEDDINGS_FILE):
        return []
    try:
        with open(EMBEDDINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def cosine_similarity(vector_a, vector_b):
    if not vector_a or not vector_b or len(vector_a) != len(vector_b):
        return 0.0

    dot = sum(a * b for a, b in zip(vector_a, vector_b))
    norm_a = sum(a * a for a in vector_a) ** 0.5
    norm_b = sum(b * b for b in vector_b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve_top_k_works_by_embedding(query_vector, index, top_k=5):
    if not query_vector or not index:
        return []

    scored = []
    for item in index:
        vector = item.get("vector")
        if not vector:
            continue
        score = cosine_similarity(query_vector, vector)
        scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for score, item in scored[:top_k]]


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def read_file_content(filepath, filename):
    ext = filename.rsplit(".", 1)[1].lower()

    if ext == "txt" or ext == "md":
        with open(filepath, "rb") as f:
            raw = f.read()
        detected = chardet.detect(raw)
        encoding = detected.get("encoding", "utf-8") or "utf-8"
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            return raw.decode("utf-8", errors="replace")

    elif ext == "docx":
        try:
            from docx import Document

            doc = Document(filepath)
            paragraphs = [p.text for p in doc.paragraphs]
            return "\n".join(paragraphs)
        except Exception as e:
            return f"[无法读取文件: {str(e)}]"

    return ""


def detect_work_type(content):
    """Heuristically detect the type and categories of literary work."""
    lines = content.strip().split("\n")
    non_empty_lines = [l for l in lines if l.strip()]

    if not non_empty_lines:
        return "其他", []

    avg_line_length = sum(len(l.strip()) for l in non_empty_lines) / len(
        non_empty_lines
    )

    total_chars = len(content.replace("\n", "").replace(" ", ""))

    work_type = "其他"
    # Poetry detection: requires multiple lines AND short avg line length
    # Also require at least 20 chars total to avoid misclassifying short sentences
    if (
        len(non_empty_lines) >= 2
        and avg_line_length < 30
        and len(non_empty_lines) < 50
        and total_chars >= 20
    ):
        work_type = "诗歌"
    elif total_chars < 500:
        work_type = "短文"
    elif total_chars < 3000:
        work_type = "散文"
    elif total_chars < 10000:
        work_type = "短篇"
    else:
        work_type = "长篇"

    return work_type, []


def count_chinese_chars(text):
    if not text:
        return 0
    return len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))


def extract_excerpt(content, length=100):
    if not content:
        return ""
    clean = content.replace("\n", " ").strip()
    if len(clean) > length:
        return clean[:length] + "……"
    return clean


def tokenize_text(text):
    if not text:
        return []
    cleaned = re.sub(r"\s+", " ", text)
    tokens = [t.strip() for t in jieba.lcut(cleaned) if t.strip() and len(t.strip()) > 1]
    return tokens


def score_text_similarity(query, content):
    if not query or not content:
        return 0
    query_tokens = Counter(tokenize_text(query))
    content_tokens = Counter(tokenize_text(content))
    return sum(query_tokens[token] * content_tokens.get(token, 0) for token in query_tokens)


def retrieve_relevant_works(query, works, top_k=5):
    if not query or not works:
        return works[:top_k]

    scored = []
    for w in works:
        text = w.get("excerpt") or w.get("content", "")[:800]
        if not text:
            continue
        score = score_text_similarity(query, text)
        scored.append((score, w))

    scored.sort(key=lambda item: item[0], reverse=True)
    relevant = [w for score, w in scored if score > 0][:top_k]
    if len(relevant) < top_k:
        remaining = [w for _, w in scored if w not in relevant]
        relevant.extend(remaining[: top_k - len(relevant)])
    return relevant[:top_k]


# ─── PDF Generation ────────────────────────────────────────


def register_fonts():
    """Register various Chinese fonts with explicit error handling and mapping."""
    base_dir = os.path.dirname(__file__)

    # 1. Register fonts explicitly
    def _reg(name, paths):
        for fp in paths:
            if os.path.exists(fp):
                try:
                    pdfmetrics.registerFont(TTFont(name, fp))
                    # Register family so bold/italic styles don't crash ReportLab
                    pdfmetrics.registerFontFamily(
                        name, normal=name, bold=name, italic=name, boldItalic=name
                    )
                    return True
                except Exception as e:
                    print(f"Failed to register {fp} as {name}: {e}")
                    continue
        return False

    # Standard set
    font_map = {
        "serif_font": [
            "C:/Windows/Fonts/simsun.ttc",
            "/System/Library/Fonts/STSong.ttf",
            "simsun.ttc",
        ],
        "sans_font": [
            "C:/Windows/Fonts/msyh.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "msyh.ttc",
        ],
        "kai_font": [
            "C:/Windows/Fonts/simkai.ttf",
            "/System/Library/Fonts/Kai.ttf",
            "simkai.ttf",
        ],
        "li_font": [
            "C:/Windows/Fonts/simli.ttf",
            "/System/Library/Fonts/LiSu.ttf",
            "simli.ttf",
        ],
        "xing_font": [
            os.path.join(base_dir, "static/fonts/xing.ttf"),
            "C:/Windows/Fonts/STXingkai.ttf",
        ],
        "cao_font": [os.path.join(base_dir, "static/fonts/HengShanMaoBiCaoShu-2.ttf")],
        "zuan_font": [
            os.path.join(base_dir, "static/fonts/BeiShiDaShuoWenXiaoZhuan-1.ttf")
        ],
    }

    success = {}
    for name, paths in font_map.items():
        if _reg(name, paths):
            success[name] = True

    # Fallback mappings for missing fonts
    fallback = (
        "serif_font"
        if "serif_font" in success
        else (list(success.keys())[0] if success else None)
    )
    if fallback:
        for name in font_map:
            if name not in success:
                pdfmetrics.registerFontFamily(
                    name,
                    normal=fallback,
                    bold=fallback,
                    italic=fallback,
                    boldItalic=fallback,
                )


from reportlab.platypus.flowables import Flowable


class VerticalParagraph(Flowable):
    """Vertical Text Flowable with R2L Column Wrapping and Width-based Splitting."""

    def __init__(self, text, style):
        Flowable.__init__(self)
        self.text = text
        self.style = style
        self.fontName = style.fontName
        self.fontSize = style.fontSize
        self.leading = style.leading
        self.chars = list(text)
        self.columns = []

        # Punctuation that needs rotation for vertical display
        self.rotate_map = {
            "（": -90,
            "）": -90,
            "(": -90,
            ")": -90,
            "—": -90,
            "－": -90,
            "…": -90,
            "[": -90,
            "]": -90,
            "［": -90,
            "］": -90,
            "{": -90,
            "}": -90,
            "｛": -90,
            "｝": -90,
            "«": -90,
            "»": -90,
            "〈": -90,
            "〉": -90,
            "《": -90,
            "》": -90,
            "『": -90,
            "』": -90,
            "「": -90,
            "」": -90,
        }
        self.hAlign = "RIGHT"

    def wrap(self, availWidth, availHeight):
        # Use a safe maximum if availHeight is reported as huge
        use_h = min(availHeight, 750)
        chars_per_col = max(1, int(use_h // self.leading))

        # Emergency: If height is critically low, force split to next page
        if availHeight < 50 and len(self.chars) > 0:
            self.width = availWidth
            self.height = availHeight + 10
            return self.width, self.height

        # Split into columns, respecting hard newlines and tracking indices
        self.columns = []
        self._char_indices_per_col = []

        current_col = []
        curr_indices = []

        for idx, char in enumerate(self.chars):
            if char == "\n":
                self.columns.append(current_col)
                curr_indices.append(idx)
                self._char_indices_per_col.append(curr_indices)
                current_col = []
                curr_indices = []
                continue

            current_col.append(char)
            curr_indices.append(idx)
            if len(current_col) >= chars_per_col:
                self.columns.append(current_col)
                self._char_indices_per_col.append(curr_indices)
                current_col = []
                curr_indices = []
        if current_col:
            self.columns.append(current_col)
            self._char_indices_per_col.append(curr_indices)

        col_width = self.fontSize * 1.5
        self.width = len(self.columns) * col_width

        if len(self.columns) > 1:
            self.height = chars_per_col * self.leading
        else:
            self.height = len(current_col) * self.leading if current_col else 0

        # FORCE SPLIT if width is too large for frame
        if self.width > availWidth + 2 and len(self.columns) > 1:
            self._force_horizontal_split = True
            # We must report height > availHeight so split() is called
            if self.height <= availHeight:
                self.height = availHeight + 0.5
            return availWidth, self.height

        self._force_horizontal_split = False
        return self.width, self.height

    def split(self, availWidth, availHeight):
        """Split horizontally (columns R2L) using original text segments."""
        if availHeight < 50:
            return []

        self.wrap(availWidth, availHeight)

        # PERSISTENT LAYOUT ERROR FIX:
        # If we still don't fit in height even at 1 column, move to next page
        if self.height > availHeight + 0.1 and len(self.columns) <= 1:
            return []

        if not self._force_horizontal_split and self.width <= availWidth:
            return [self]

        col_width = self.fontSize * 1.5
        cols_that_fit = max(1, int(availWidth // col_width))

        if cols_that_fit >= len(self.columns):
            # If we were forced here because width > availWidth but our calculation
            # says cols_that_fit matches or exceeds current columns, something is tight.
            # Return [] to move the whole block to the next page.
            return []

        # Use tracked indices to find exact split point in original text
        last_col_idx = cols_that_fit - 1
        split_point = self._char_indices_per_col[last_col_idx][-1] + 1

        text1 = self.text[:split_point]
        text2 = self.text[split_point:]

        return [
            VerticalParagraph(text1, self.style),
            VerticalParagraph(text2, self.style),
        ]

    def draw(self):
        canv = self.canv
        canv.saveState()
        canv.setFont(self.fontName, self.fontSize)
        canv.setFillColor(self.style.textColor)

        col_width = self.fontSize * 1.5
        # Start from the rightmost column for vertical-rl
        x = self.width - (col_width / 2)

        for col in self.columns:
            # Shift y down slightly to center characters in the leading space
            y_base = self.height - self.fontSize
            for char in col:
                angle = self.rotate_map.get(char)
                if angle:
                    canv.saveState()
                    # Center of character cell
                    # We use drawCentredString at x, y_base
                    canv.translate(x, y_base + self.fontSize * 0.2)
                    canv.rotate(angle)
                    canv.drawCentredString(0, -self.fontSize * 0.2, char)
                    canv.restoreState()
                else:
                    canv.drawCentredString(x, y_base, char)
                y_base -= self.leading
            x -= col_width

        canv.restoreState()


def get_theme_colors(theme):
    """Return color palette for the given theme."""
    themes = {
        "old_paper": {
            "bg": "#f5edd6",
            "text": "#3b3020",
            "subtext": "#6b5d4d",
            "accent": "#8b5a2b",
        },
        "midnight": {
            "bg": "#16181e",
            "text": "#c8c0b4",
            "subtext": "#7d7568",
            "accent": "#c9a96e",
        },
        "xuan_paper": {
            "bg": "#f8f4ee",
            "text": "#2c2c2c",
            "subtext": "#666666",
            "accent": "#8b0000",
        },
        "bronze": {
            "bg": "#2a2318",
            "text": "#d4c4a0",
            "subtext": "#8a7a60",
            "accent": "#c9a96e",
        },
        "ink_wash": {
            "bg": "#e8e4de",
            "text": "#1a1a1a",
            "subtext": "#555555",
            "accent": "#333333",
        },
        "starry": {
            "bg": "#0c0e18",
            "text": "#a0a8c0",
            "subtext": "#606880",
            "accent": "#ffd700",
        },
        # Legacy aliases
        "ink": {
            "bg": "#ffffff",
            "text": "#000000",
            "subtext": "#444444",
            "accent": "#8b0000",
        },
        "celadon": {
            "bg": "#f0f7f4",
            "text": "#2c3e50",
            "subtext": "#546e7a",
            "accent": "#5d7a68",
        },
        "cinnabar": {
            "bg": "#fffafa",
            "text": "#2c2c2c",
            "subtext": "#555555",
            "accent": "#c0392b",
        },
        "bamboo": {
            "bg": "#f0f4ef",
            "text": "#1a2a1b",
            "subtext": "#3d5a42",
            "accent": "#2d6a4f",
        },
        "sakura": {
            "bg": "#fff0f5",
            "text": "#4a2c3a",
            "subtext": "#6d4c5c",
            "accent": "#b56576",
        },
    }
    return themes.get(theme, themes["old_paper"])


def get_styles(style_name, font_choice="serif", base_font_size=12, theme_colors=None):
    """Factory function to get styles based on theme."""
    font_choices = {
        "serif": "serif_font",
        "sans": "sans_font",
        "kai": "kai_font",
        "li": "li_font",
        "xing": "xing_font",
        "cao": "cao_font",
        "zuan": "zuan_font",
    }
    font_name = font_choices.get(font_choice, "serif_font")
    stylesheet = getSampleStyleSheet()

    # ... (rest of function unchanged, uses font_name)

    # Default to ink if no theme provided
    if theme_colors is None:
        theme_colors = {k: HexColor(v) for k, v in get_theme_colors("ink").items()}

    # Common base styles
    styles = {
        "Normal": ParagraphStyle(
            "Normal",
            fontName=font_name,
            fontSize=base_font_size,
            leading=base_font_size * 1.5,
            textColor=theme_colors["subtext"],
            alignment=TA_JUSTIFY,
        )
    }

    if style_name == "modern":
        # Modern: Clean, minimal, left-aligned, big whitespace
        styles.update(
            {
                "Title": ParagraphStyle(
                    "Title",
                    fontName=font_name,
                    fontSize=40,
                    leading=48,
                    alignment=TA_LEFT,
                    spaceAfter=50,
                    textColor=theme_colors["text"],
                ),
                "Subtitle": ParagraphStyle(
                    "Subtitle",
                    fontName=font_name,
                    fontSize=16,
                    leading=24,
                    alignment=TA_LEFT,
                    spaceAfter=15,
                    textColor=theme_colors["subtext"],
                ),
                "Author": ParagraphStyle(
                    "Author",
                    fontName=font_name,
                    fontSize=14,
                    leading=20,
                    alignment=TA_CENTER,
                    spaceBefore=20,
                    textColor=theme_colors["text"],
                ),
                "Heading1": ParagraphStyle(
                    "Heading1",
                    fontName=font_name,
                    fontSize=28,
                    leading=36,
                    alignment=TA_LEFT,
                    spaceBefore=60,
                    spaceAfter=25,
                    textColor=theme_colors["text"],
                    border=False,
                ),
                "Body": ParagraphStyle(
                    "Body",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 1.7,
                    alignment=TA_LEFT,
                    firstLineIndent=0,
                    spaceBefore=8,
                    spaceAfter=8,
                    textColor=theme_colors["text"],
                ),
                "Poetry": ParagraphStyle(
                    "Poetry",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 1.9,
                    alignment=TA_LEFT,
                    leftIndent=20,
                    spaceBefore=6,
                    spaceAfter=6,
                    textColor=theme_colors["subtext"],
                ),
                "Date": ParagraphStyle(
                    "Date",
                    fontName=font_name,
                    fontSize=9,
                    alignment=TA_LEFT,
                    textColor=theme_colors["subtext"],
                ),
                "TOCCh": ParagraphStyle(
                    "TOCCh",
                    fontName=font_name,
                    fontSize=12,
                    leading=18,
                    alignment=TA_LEFT,
                    spaceAfter=6,
                    textColor=theme_colors["text"],
                ),
                "TOCCat": ParagraphStyle(
                    "TOCCat",
                    fontName=font_name,
                    fontSize=15,
                    leading=22,
                    alignment=TA_LEFT,
                    spaceBefore=20,
                    spaceAfter=10,
                    textColor=theme_colors["text"],
                ),
                "SeparatorColor": theme_colors["text"],
            }
        )

    elif style_name == "literary":
        # Literary: Elegant, centered, magazine-like, ornamental, generous spacing
        styles.update(
            {
                "Title": ParagraphStyle(
                    "Title",
                    fontName=font_name,
                    fontSize=36,
                    leading=44,
                    alignment=TA_CENTER,
                    spaceAfter=60,
                    textColor=theme_colors["text"],
                ),
                "Subtitle": ParagraphStyle(
                    "Subtitle",
                    fontName=font_name,
                    fontSize=14,
                    leading=22,
                    alignment=TA_CENTER,
                    spaceAfter=20,
                    textColor=theme_colors["subtext"],
                ),
                "Author": ParagraphStyle(
                    "Author",
                    fontName=font_name,
                    fontSize=13,
                    leading=20,
                    alignment=TA_CENTER,
                    spaceBefore=80,
                    textColor=theme_colors["text"],
                ),
                "Heading1": ParagraphStyle(
                    "Heading1",
                    fontName=font_name,
                    fontSize=22,
                    leading=30,
                    alignment=TA_CENTER,
                    spaceBefore=70,
                    spaceAfter=35,
                    textColor=theme_colors["accent"],
                ),
                "Body": ParagraphStyle(
                    "Body",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 2.1,
                    alignment=TA_JUSTIFY,
                    firstLineIndent=base_font_size * 2.5,
                    spaceBefore=2,
                    spaceAfter=2,
                    textColor=theme_colors["text"],
                ),
                "Poetry": ParagraphStyle(
                    "Poetry",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 2.3,
                    alignment=TA_CENTER,
                    spaceBefore=10,
                    spaceAfter=10,
                    textColor=theme_colors["text"],
                ),
                "Date": ParagraphStyle(
                    "Date",
                    fontName=font_name,
                    fontSize=8,
                    alignment=TA_CENTER,
                    spaceBefore=15,
                    textColor=theme_colors["subtext"],
                ),
                "TOCCh": ParagraphStyle(
                    "TOCCh",
                    fontName=font_name,
                    fontSize=11,
                    leading=20,
                    alignment=TA_CENTER,
                    spaceAfter=8,
                    textColor=theme_colors["text"],
                ),
                "TOCCat": ParagraphStyle(
                    "TOCCat",
                    fontName=font_name,
                    fontSize=13,
                    leading=22,
                    alignment=TA_CENTER,
                    spaceBefore=20,
                    spaceAfter=8,
                    textColor=theme_colors["accent"],
                ),
                "SeparatorColor": theme_colors["accent"],
            }
        )

    else:
        # Traditional (Default): Classic centered layout
        styles.update(
            {
                "Title": ParagraphStyle(
                    "Title",
                    fontName=font_name,
                    fontSize=32,
                    leading=40,
                    alignment=TA_CENTER,
                    spaceAfter=30,
                    textColor=theme_colors["text"],
                ),
                "Subtitle": ParagraphStyle(
                    "Subtitle",
                    fontName=font_name,
                    fontSize=14,
                    leading=20,
                    alignment=TA_CENTER,
                    spaceAfter=10,
                    textColor=theme_colors["subtext"],
                ),
                "Author": ParagraphStyle(
                    "Author",
                    fontName=font_name,
                    fontSize=16,
                    leading=22,
                    alignment=TA_CENTER,
                    spaceBefore=30,
                    textColor=theme_colors["subtext"],
                ),
                "Heading1": ParagraphStyle(
                    "Heading1",
                    fontName=font_name,
                    fontSize=24,
                    leading=32,
                    alignment=TA_CENTER,
                    spaceBefore=60,
                    spaceAfter=25,
                    textColor=theme_colors["text"],
                ),
                "Body": ParagraphStyle(
                    "Body",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 1.8,
                    alignment=TA_JUSTIFY,
                    firstLineIndent=base_font_size * 2,
                    spaceBefore=4,
                    spaceAfter=4,
                    textColor=theme_colors["text"],
                ),
                "Poetry": ParagraphStyle(
                    "Poetry",
                    fontName=font_name,
                    fontSize=base_font_size,
                    leading=base_font_size * 2,
                    alignment=TA_CENTER,
                    spaceBefore=6,
                    spaceAfter=6,
                    textColor=theme_colors["text"],
                ),
                "Date": ParagraphStyle(
                    "Date",
                    fontName=font_name,
                    fontSize=10,
                    leading=16,
                    alignment=TA_RIGHT,
                    spaceBefore=20,
                    textColor=theme_colors["subtext"],
                ),
                "TOCCh": ParagraphStyle(
                    "TOCCh",
                    fontName=font_name,
                    fontSize=11,
                    leading=22,
                    alignment=TA_LEFT,
                    leftIndent=20,
                    textColor=theme_colors["text"],
                ),
                "TOCCat": ParagraphStyle(
                    "TOCCat",
                    fontName=font_name,
                    fontSize=13,
                    leading=24,
                    alignment=TA_LEFT,
                    spaceBefore=16,
                    spaceAfter=4,
                    textColor=theme_colors["accent"],
                ),
                "SeparatorColor": theme_colors["accent"],
            }
        )

    return styles


def generate_pdf(
    works,
    settings,
    output_path,
    style="traditional",
    group_by_category=False,
    theme="ink",
):
    register_fonts()
    font_choice = settings.get("font_choice", "serif")
    font_choices = {
        "serif": "serif_font",
        "sans": "sans_font",
        "kai": "kai_font",
        "li": "li_font",
        "xing": "xing_font",
        "cao": "cao_font",
        "zuan": "zuan_font",
    }
    font_name = font_choices.get(font_choice, "serif_font")

    # Page Settings
    page_size = A5 if settings.get("page_size") == "A5" else A4
    # support landscape orientation
    if settings.get("orientation") == "landscape":
        from reportlab.lib.pagesizes import landscape

        page_size = landscape(page_size)
    base_font_size = int(settings.get("font_size", 12))

    margins = {
        "traditional": (2 * cm, 2 * cm, 2.8 * cm, 2 * cm),
        "modern": (2.5 * cm, 2.5 * cm, 2.5 * cm, 2.5 * cm),
        "literary": (3 * cm, 3 * cm, 3 * cm, 3 * cm),
    }

    # Margin overrides
    margin_style = settings.get("margin_style", "normal")
    if margin_style == "wide":
        margins = {
            k: (v[0] * 1.5, v[1] * 1.5, v[2] * 1.2, v[3] * 1.2)
            for k, v in margins.items()
        }
    elif margin_style == "narrow":
        margins = {
            k: (v[0] * 0.6, v[1] * 0.6, v[2] * 0.8, v[3] * 0.8)
            for k, v in margins.items()
        }

    left, right, top, bottom = margins.get(style, margins["traditional"])

    doc = BaseDocTemplate(
        output_path,
        pagesize=page_size,
        leftMargin=left,
        rightMargin=right,
        topMargin=top,
        bottomMargin=bottom,
    )

    page_width = page_size[0] - left - right
    page_height = page_size[1] - top - bottom

    # Get Theme Styles
    theme_colors = get_theme_colors(theme)
    # Map hex strings to HexColor objects
    tc_obj = {k: HexColor(v) for k, v in theme_colors.items()}
    styles = get_styles(style, font_name, base_font_size, tc_obj)

    # --- Texture drawing functions ---
    import random as _rng

    _rng.seed(42)  # Deterministic textures

    def _draw_old_paper(c, w, h):
        """Aged paper with subtle spots and edge darkening."""
        # Edge vignette
        for i in range(8):
            alpha = 0.015 + i * 0.008
            c.setStrokeColor(HexColor("#8b7355"))
            c.setFillColor(HexColor(f"#8b7355"))
            c.setFillAlpha(alpha)
            c.setLineWidth(0.5)
            inset = i * 12
            c.rect(inset, inset, w - 2 * inset, h - 2 * inset, fill=0, stroke=1)
        # Random age spots
        c.setFillAlpha(0.03)
        c.setFillColor(HexColor("#8b7355"))
        for _ in range(15):
            x = _rng.uniform(40, w - 40)
            y = _rng.uniform(40, h - 40)
            r = _rng.uniform(3, 12)
            c.circle(x, y, r, fill=1, stroke=0)

    def _draw_midnight(c, w, h):
        """Deep night with subtle gradient and faint stars."""
        # Gradient bands from top to bottom
        for i in range(20):
            frac = i / 20.0
            y = h - (h * frac)
            band_h = h / 20.0
            r = int(18 + frac * 6)
            g = int(20 + frac * 8)
            b = int(28 + frac * 10)
            c.setFillColor(HexColor(f"#{r:02x}{g:02x}{b:02x}"))
            c.rect(0, y - band_h, w, band_h + 1, fill=1, stroke=0)
        # Faint stars
        c.setFillColor(HexColor("#ffffff"))
        for _ in range(30):
            x = _rng.uniform(20, w - 20)
            y = _rng.uniform(20, h - 20)
            size = _rng.uniform(0.3, 1.2)
            c.setFillAlpha(_rng.uniform(0.1, 0.4))
            c.circle(x, y, size, fill=1, stroke=0)

    def _draw_xuan_paper(c, w, h):
        """Rice paper with fiber-like texture lines."""
        c.setStrokeColor(HexColor("#c0b8a8"))
        c.setLineWidth(0.2)
        # Horizontal fibers
        for _ in range(40):
            x1 = _rng.uniform(0, w * 0.3)
            x2 = _rng.uniform(w * 0.7, w)
            y = _rng.uniform(0, h)
            c.setStrokeAlpha(_rng.uniform(0.05, 0.15))
            c.line(x1, y, x2, y + _rng.uniform(-2, 2))
        # Vertical fibers
        for _ in range(20):
            y1 = _rng.uniform(0, h * 0.3)
            y2 = _rng.uniform(h * 0.7, h)
            x = _rng.uniform(0, w)
            c.setStrokeAlpha(_rng.uniform(0.03, 0.1))
            c.line(x, y1, x + _rng.uniform(-1, 1), y2)

    def _draw_bronze(c, w, h):
        """Ancient bronze with patina spots and edge wear."""
        # Patina spots (green-blue oxidation)
        c.setFillColor(HexColor("#4a6741"))
        for _ in range(12):
            x = _rng.uniform(30, w - 30)
            y = _rng.uniform(30, h - 30)
            rx = _rng.uniform(8, 25)
            ry = _rng.uniform(5, 15)
            c.setFillAlpha(_rng.uniform(0.03, 0.08))
            c.ellipse(x - rx, y - ry, x + rx, y + ry, fill=1, stroke=0)
        # Subtle border pattern
        c.setStrokeColor(HexColor("#8a7a60"))
        c.setLineWidth(0.8)
        c.setStrokeAlpha(0.2)
        margin = 25
        c.rect(margin, margin, w - 2 * margin, h - 2 * margin, fill=0, stroke=1)
        c.setStrokeAlpha(0.1)
        c.rect(
            margin + 4,
            margin + 4,
            w - 2 * margin - 8,
            h - 2 * margin - 8,
            fill=0,
            stroke=1,
        )

    def _draw_ink_wash(c, w, h):
        """Ink wash gradient with blob-like ink marks."""
        # Gradient wash from edges
        for i in range(15):
            alpha = 0.02 + i * 0.01
            c.setFillColor(HexColor("#333333"))
            c.setFillAlpha(alpha)
            # Top-left wash
            c.ellipse(
                -50 + i * 8,
                h - 100 - i * 10,
                200 + i * 15,
                h + 50 - i * 5,
                fill=1,
                stroke=0,
            )
            # Bottom-right wash
            c.ellipse(
                w - 250 + i * 10,
                -50 + i * 5,
                w + 30 - i * 8,
                150 + i * 10,
                fill=1,
                stroke=0,
            )
        # Ink blobs
        c.setFillColor(HexColor("#1a1a1a"))
        for _ in range(6):
            x = _rng.uniform(50, w - 50)
            y = _rng.uniform(50, h - 50)
            rx = _rng.uniform(2, 8)
            ry = _rng.uniform(1, 5)
            c.setFillAlpha(_rng.uniform(0.02, 0.06))
            c.ellipse(x - rx, y - ry, x + rx, y + ry, fill=1, stroke=0)

    def _draw_starry(c, w, h):
        """Deep space with gradient and scattered stars of varying brightness."""
        # Space gradient
        for i in range(25):
            frac = i / 25.0
            y = h - (h * frac)
            band_h = h / 25.0
            r = int(8 + frac * 6)
            g = int(10 + frac * 8)
            b = int(18 + frac * 16)
            c.setFillColor(HexColor(f"#{r:02x}{g:02x}{b:02x}"))
            c.rect(0, y - band_h, w, band_h + 1, fill=1, stroke=0)
        # Stars with glow
        for _ in range(50):
            x = _rng.uniform(15, w - 15)
            y = _rng.uniform(15, h - 15)
            brightness = _rng.uniform(0.15, 0.7)
            size = _rng.uniform(0.3, 1.5)
            # Glow
            c.setFillColor(HexColor("#ffd700"))
            c.setFillAlpha(brightness * 0.15)
            c.circle(x, y, size * 3, fill=1, stroke=0)
            # Core
            c.setFillColor(HexColor("#ffffff"))
            c.setFillAlpha(brightness)
            c.circle(x, y, size, fill=1, stroke=0)

    _texture_map = {
        "old_paper": _draw_old_paper,
        "midnight": _draw_midnight,
        "xuan_paper": _draw_xuan_paper,
        "bronze": _draw_bronze,
        "ink_wash": _draw_ink_wash,
        "starry": _draw_starry,
    }

    # Page templates
    def draw_background(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(tc_obj["bg"])
        canvas.rect(0, 0, page_size[0], page_size[1], fill=1, stroke=0)
        # Draw texture overlay
        texture_fn = _texture_map.get(theme)
        if texture_fn:
            canvas.saveState()
            texture_fn(canvas, page_size[0], page_size[1])
            canvas.restoreState()
        canvas.restoreState()

    def add_page_number(canvas, doc):
        draw_background(canvas, doc)

        # Watermark
        watermark = settings.get("watermark_text")
        if watermark:
            canvas.saveState()
            canvas.setFont(font_name, 50)
            canvas.setStrokeColor(tc_obj["subtext"])
            canvas.setLineWidth(1)
            canvas.setFillGray(0.5, 0.1)  # Semi-transparent
            canvas.translate(page_size[0] / 2, page_size[1] / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, watermark)
            canvas.restoreState()

        if settings.get("include_page_numbers", True):
            canvas.saveState()
            canvas.setFont(font_name, 9)
            canvas.setFillColor(tc_obj["subtext"])
            page_num = canvas.getPageNumber()

            # Different page number positions
            if style == "modern":
                canvas.drawRightString(page_size[0] - 2 * cm, 1.5 * cm, f"{page_num}")
            elif style == "literary":
                canvas.drawCentredString(page_size[0] / 2, 1.5 * cm, f"- {page_num} -")
            else:  # Traditional
                canvas.drawCentredString(page_size[0] / 2, 1.5 * cm, f"— {page_num} —")

            canvas.restoreState()

    def title_page_template(canvas, doc):
        draw_background(canvas, doc)
        canvas.saveState()
        # Decorative Frames
        if style == "traditional":
            canvas.setStrokeColor(tc_obj["accent"])
            canvas.setLineWidth(0.5)
            # Simple border line
            canvas.line(
                page_size[0] * 0.2,
                page_size[1] * 0.85,
                page_size[0] * 0.8,
                page_size[1] * 0.85,
            )
            canvas.line(
                page_size[0] * 0.2,
                page_size[1] * 0.15,
                page_size[0] * 0.8,
                page_size[1] * 0.15,
            )

        elif style == "modern":
            # Minimalist geometric: bold accent bar on left
            canvas.setFillColor(tc_obj["accent"])
            canvas.rect(
                0,
                page_size[1] * 0.45,
                page_size[0] * 0.08,
                page_size[1] * 0.1,
                fill=1,
                stroke=0,
            )

        elif style == "literary":
            # Elegant ornamental corner marks
            canvas.setStrokeColor(tc_obj["accent"])
            canvas.setLineWidth(1.5)
            corner_size = 1.5 * cm
            margin_x, margin_y = 1 * cm, 1 * cm
            # Top-left corner
            canvas.line(
                margin_x,
                page_size[1] - margin_y,
                margin_x + corner_size,
                page_size[1] - margin_y,
            )
            canvas.line(
                margin_x,
                page_size[1] - margin_y,
                margin_x,
                page_size[1] - margin_y - corner_size,
            )
            # Top-right corner
            canvas.line(
                page_size[0] - margin_x,
                page_size[1] - margin_y,
                page_size[0] - margin_x - corner_size,
                page_size[1] - margin_y,
            )
            canvas.line(
                page_size[0] - margin_x,
                page_size[1] - margin_y,
                page_size[0] - margin_x,
                page_size[1] - margin_y - corner_size,
            )
            # Bottom-left corner
            canvas.line(margin_x, margin_y, margin_x + corner_size, margin_y)
            canvas.line(margin_x, margin_y, margin_x, margin_y + corner_size)
            # Bottom-right corner
            canvas.line(
                page_size[0] - margin_x,
                margin_y,
                page_size[0] - margin_x - corner_size,
                margin_y,
            )
            canvas.line(
                page_size[0] - margin_x,
                margin_y,
                page_size[0] - margin_x,
                margin_y + corner_size,
            )

        canvas.restoreState()

    frame = Frame(
        doc.leftMargin, doc.bottomMargin, page_width, page_height, id="normal"
    )

    doc.addPageTemplates(
        [
            PageTemplate(id="title_page", frames=frame, onPage=title_page_template),
            PageTemplate(id="content", frames=frame, onPage=add_page_number),
        ]
    )

    # Build story
    story = []

    # ── Title Page ──
    story.append(NextPageTemplate("title_page"))
    story.append(Spacer(1, page_height * 0.20))
    story.append(Paragraph(settings.get("collection_title", "文集"), styles["Title"]))

    if settings.get("subtitle"):
        story.append(Paragraph(settings["subtitle"], styles["Subtitle"]))

    story.append(Spacer(1, 15))

    # Separator with style variation
    if style == "traditional":
        story.append(
            HRFlowable(
                width="30%",
                thickness=1,
                color=styles["SeparatorColor"],
                spaceBefore=10,
                spaceAfter=15,
                hAlign="CENTER",
            )
        )
    elif style == "literary":
        story.append(
            HRFlowable(
                width="50%",
                thickness=0.3,
                color=styles["SeparatorColor"],
                spaceBefore=15,
                spaceAfter=15,
                hAlign="CENTER",
            )
        )
    else:  # modern: no separator
        story.append(Spacer(1, 10))

    story.append(Paragraph(settings.get("author_name", "佚名"), styles["Author"]))
    story.append(Spacer(1, 40))
    story.append(
        Paragraph(
            datetime.now().strftime("%Y年%m月"),
            ParagraphStyle(
                "Date",
                fontName=font_name,
                fontSize=10,
                alignment=TA_CENTER,
                textColor=HexColor("#999999"),
            ),
        )
    )

    story.append(NextPageTemplate("content"))
    story.append(PageBreak())

    # ── Dedication & Preface ──
    if settings.get("dedication"):
        story.append(Spacer(1, page_height * 0.35))
        dedication_style = ParagraphStyle(
            "Dedication",
            fontSize=12,
            leading=20,
            alignment=TA_CENTER,
            textColor=HexColor("#888888"),
            fontName="Italic"
            if "Italic" in font_name
            else font_name,  # Pseudo-italic check
        )
        story.append(Paragraph(settings["dedication"], dedication_style))
        story.append(PageBreak())

    if settings.get("preface"):
        story.append(Paragraph("序", styles["Heading1"]))
        # Line for traditional only
        if style == "traditional":
            story.append(
                HRFlowable(
                    width="15%",
                    thickness=0.3,
                    color=HexColor("#cccccc"),
                    spaceBefore=5,
                    spaceAfter=20,
                    hAlign="CENTER",
                )
            )

        for para in settings["preface"].split("\n"):
            if para.strip():
                safe = (
                    para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                )
                story.append(Paragraph(safe, styles["Body"]))
            else:
                story.append(Spacer(1, 8))
        story.append(PageBreak())

    # ── Table of Contents ──
    if settings.get("include_toc", True):
        story.append(Spacer(1, 30))

        # TOC title varies by style
        if style == "modern":
            toc_title = "CONTENTS"
        elif style == "literary":
            toc_title = "◈ 目  录 ◈"
        else:
            toc_title = "目  录"

        story.append(Paragraph(toc_title, styles["Heading1"]))

        if style == "traditional":
            story.append(
                HRFlowable(
                    width="30%",
                    thickness=0.3,
                    color=HexColor("#cccccc"),
                    spaceBefore=5,
                    spaceAfter=20,
                    hAlign="CENTER",
                )
            )
        elif style == "modern":
            story.append(Spacer(1, 15))
        else:  # literary
            story.append(
                HRFlowable(
                    width="50%",
                    thickness=0.2,
                    color=HexColor("#aaa"),
                    spaceBefore=10,
                    spaceAfter=25,
                    hAlign="CENTER",
                )
            )

        if group_by_category:
            categories_map = {}
            for w in works:
                # Use type and categories for grouping
                work_cats = w.get("categories", [])
                if not work_cats:
                    work_cats = [w.get("type", "未分类")]
                for cat in work_cats:
                    if cat not in categories_map:
                        categories_map[cat] = []
                    categories_map[cat].append(w)

            for cat, cat_works in categories_map.items():
                # Category header styling varies
                if style == "modern":
                    story.append(Paragraph(f"{cat.upper()}", styles["TOCCat"]))
                elif style == "literary":
                    story.append(Paragraph(f"◉ {cat}", styles["TOCCat"]))
                else:
                    story.append(Paragraph(f"▎{cat}", styles["TOCCat"]))

                for w in cat_works:
                    story.append(Paragraph(w["title"], styles["TOCCh"]))
        else:
            for w in works:
                label = w.get("category", "")
                date_label = w.get("writing_date", "")
                entry = f"{w['title']}"
                meta_parts = []
                if label:
                    meta_parts.append(label)
                if date_label:
                    meta_parts.append(date_label)

                # Different meta display for TOC
                if meta_parts:
                    entry += f" <font size='8' color='#999999'>({' / '.join(meta_parts)})</font>"
                story.append(Paragraph(entry, styles["TOCCh"]))

        story.append(PageBreak())

    # ── Works ──
    if group_by_category:
        categories_map = {}
        for w in works:
            work_cats = w.get("categories", [])
            if not work_cats:
                work_cats = [w.get("type", "未分类")]
            for cat in work_cats:
                if cat not in categories_map:
                    categories_map[cat] = []
                categories_map[cat].append(w)

        for cat, cat_works in categories_map.items():
            # Category divider
            story.append(Spacer(1, page_height * 0.3))

            if style == "modern":
                story.append(Paragraph(cat.upper(), styles["Heading1"]))
            else:
                story.append(Paragraph(cat, styles["Heading1"]))
                story.append(
                    HRFlowable(
                        width="20%",
                        thickness=0.5,
                        color=styles["SeparatorColor"],
                        spaceBefore=10,
                        spaceAfter=10,
                        hAlign="CENTER",
                    )
                )

            story.append(PageBreak())

            for w in cat_works:
                _add_work_to_story(story, w, styles, style, page_width, settings)
    else:
        for w in works:
            _add_work_to_story(story, w, styles, style, page_width, settings)

    # ── Afterword ──
    if settings.get("afterword"):
        story.append(PageBreak())
        story.append(Paragraph("后记", styles["Heading1"]))

        if style == "traditional":
            story.append(
                HRFlowable(
                    width="15%",
                    thickness=0.3,
                    color=HexColor("#cccccc"),
                    spaceBefore=5,
                    spaceAfter=20,
                    hAlign="CENTER",
                )
            )

        for para in settings["afterword"].split("\n"):
            if para.strip():
                safe = (
                    para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                )
                story.append(Paragraph(safe, styles["Body"]))
            else:
                story.append(Spacer(1, 8))

    doc.build(story)


def _add_work_to_story(story, work, styles, style_mode, avail_width, settings=None):
    """Add a single work to the PDF story."""
    if settings is None:
        settings = {}
    is_vertical = settings.get("vertical_layout", False)
    include_notes = settings.get("include_notes", False)

    # Title
    story.append(Spacer(1, 30))
    title_text = work.get("title", "")
    if is_vertical:
        # Title in vertical mode: large VerticalParagraph
        current_style = styles.get("Heading1")
        title_v_style = ParagraphStyle(
            "TitleV",
            parent=current_style,
            fontSize=current_style.fontSize + 4,
            leading=current_style.leading + 4,
        )
        title_vp = VerticalParagraph(title_text, title_v_style)
        story.append(title_vp)
        story.append(Spacer(1, 20))
        story.append(
            HRFlowable(
                width="60%",
                thickness=0.5,
                color=styles["SeparatorColor"],
                spaceBefore=10,
                spaceAfter=20,
            )
        )
    else:
        # Title styling varies by type
        if style_mode == "modern":
            # Modern: No decoration, clean left-aligned with section number
            story.append(Paragraph(title_text, styles["Heading1"]))
            story.append(Spacer(1, 15))
        elif style_mode == "literary":
            # Literary: Ornamental markers and centered
            marker = "✦ " if "✦" in str(styles["SeparatorColor"]) else "◉ "
            story.append(Paragraph(f"{marker}{title_text}{marker}", styles["Heading1"]))
            story.append(
                HRFlowable(
                    width="40%",
                    thickness=0.2,
                    color=styles["SeparatorColor"],
                    spaceBefore=15,
                    spaceAfter=20,
                    hAlign="CENTER",
                )
            )
        else:
            # Traditional: Standard with decorative separator
            story.append(Paragraph(title_text, styles["Heading1"]))
            story.append(
                HRFlowable(
                    width="20%",
                    thickness=0.5,
                    color=styles["SeparatorColor"],
                    spaceBefore=10,
                    spaceAfter=20,
                    hAlign="CENTER",
                )
            )

    if work.get("writing_date"):
        date_str = work["writing_date"]
        if style_mode == "modern":
            # Modern puts date right under title, small and clean, left-aligned
            story.append(
                Paragraph(
                    date_str,
                    ParagraphStyle(
                        "DateMod",
                        fontName=styles["Date"].fontName,
                        fontSize=9,
                        alignment=TA_LEFT,
                        textColor=styles["Date"].textColor,
                    ),
                )
            )
            story.append(Spacer(1, 15))
        elif style_mode == "literary":
            # Literary puts it ornamental centered
            story.append(Paragraph(f"~ {date_str} ~", styles["Subtitle"]))
            story.append(Spacer(1, 20))
        else:
            # Traditional just below title
            story.append(Spacer(1, 10))

    # Decorative element - varies by style
    if style_mode == "traditional":
        story.append(
            HRFlowable(
                width="15%",
                thickness=0.3,
                color=HexColor("#cccccc"),
                spaceBefore=5,
                spaceAfter=20,
                hAlign="CENTER",
            )
        )
    elif style_mode == "modern":
        story.append(Spacer(1, 8))
    else:  # literary
        pass  # Already has decorations above

    # Content
    content = work.get("content", "")
    is_poetry = work.get("category") == "诗歌"
    paragraphs = content.split("\n")

    if is_vertical:
        # Use a single VerticalParagraph for the entire content.
        # Add traditional Chinese indentation (2 full-width spaces) to each paragraph.
        indented_paras = []
        for p in paragraphs:
            p = p.strip()
            if not p:
                indented_paras.append("")  # Empty line = empty column
            else:
                # Add 2 full-width spaces for traditional indentation
                indented_paras.append("\u3000\u3000" + p)

        full_content = "\n".join(indented_paras)
        if full_content.strip("\n"):
            content_vp = VerticalParagraph(full_content, styles["Body"])
            story.append(content_vp)
            story.append(Spacer(1, 20))
            # In vertical mode, story items flow horizontally.
            # We don't add PageBreaks between works here because
            # vertical items are already quite tall and we want them to
            # pack better or split naturally.
            pass
    else:
        for para in paragraphs:
            para = para.strip()
            if not para:
                story.append(Spacer(1, 8))
                continue

            para = para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

            if is_poetry:
                story.append(Paragraph(para, styles["Poetry"]))
            else:
                story.append(Paragraph(para, styles["Body"]))

    # Notes
    if include_notes and work.get("notes"):
        story.append(Spacer(1, 20))
        story.append(Paragraph("【备忘】", styles["Subtitle"]))
        story.append(Paragraph(work["notes"], styles["Body"]))

    # Footer Date (Traditional only)
    if style_mode == "traditional" and work.get("writing_date"):
        story.append(Spacer(1, 16))
        story.append(
            HRFlowable(
                width="25%",
                thickness=0.2,
                color=HexColor("#dddddd"),
                spaceBefore=8,
                spaceAfter=8,
                hAlign="RIGHT",
            )
        )
        story.append(Paragraph(f"—— {work['writing_date']}", styles["Date"]))
    if not is_vertical:
        story.append(PageBreak())


def analyze_search_insights(results, query):
    """Return lightweight statistics on a set of search results.

    Produces the following keys:
    - type_counts: counter of standard types/categories
    - length_breakdown: number of works in short/medium/long buckets
    - keywords: top co‑occurring words (word cloud)
    - avg_chars, min_chars, max_chars
    """
    if not results:
        return None

    # type distribution
    type_counts = Counter()
    char_lengths = []
    all_text = ""

    for r in results:
        # support both raw work dicts and search result wrappers
        work = r.get("work") if isinstance(r, dict) and "work" in r else r
        t = work.get("type") or "其他"
        type_counts[t] += 1
        c = work.get("char_count", 0)
        char_lengths.append(c)
        # collect for keyword extraction: prefer context if available
        text_piece = ""
        if isinstance(r, dict) and r.get("context"):
            text_piece = r.get("context")
        else:
            text_piece = work.get("content", "")
        all_text += (text_piece or "") + " "

    if not all_text.strip():
        return None

    # length buckets
    length_breakdown = {"short": 0, "medium": 0, "long": 0}
    for l in char_lengths:
        if l < 500:
            length_breakdown["short"] += 1
        elif l < 2000:
            length_breakdown["medium"] += 1
        else:
            length_breakdown["long"] += 1

    avg_chars = int(sum(char_lengths) / len(char_lengths)) if char_lengths else 0
    min_chars = min(char_lengths) if char_lengths else 0
    max_chars = max(char_lengths) if char_lengths else 0

    # keyword cloud
    import jieba

    words = jieba.lcut(all_text)
    stop_words = set(
        [
            "的",
            "了",
            "和",
            "是",
            "就",
            "都",
            "而",
            "及",
            "与",
            "着",
            "之",
            "在",
            "这",
            "那",
            "有",
            "我",
            "他",
            "她",
            "你",
            "我们",
            "他们",
            "它们",
            "...",
        ]
    )
    filtered = [w for w in words if len(w) > 1 and w not in stop_words and w != query]
    kw_counts = Counter(filtered).most_common(10)
    keywords = [{"text": w, "count": c} for w, c in kw_counts]

    # also prepare a simple list of matching works for direct reference
    matches = []
    for r in results:
        w = r.get("work") if isinstance(r, dict) and r.get("work") else r
        title = w.get("title", "未命名")
        matches.append(
            {"title": title, "id": w.get("id"), "context": r.get("context", "")}
        )

    return {
        "type_counts": dict(type_counts),
        "length_breakdown": length_breakdown,
        "avg_chars": avg_chars,
        "min_chars": min_chars,
        "max_chars": max_chars,
        "keywords": keywords,
        "matches": matches,
    }


def generate_literary_galaxy_data(works):
    """
    Generates nodes and links for the 'Literary Galaxy' visualization.
    Nodes: Works (Star size = char_count).
    Links: Intertextuality strength (shared significant keywords).
    """
    if not works:
        return {"nodes": [], "links": []}

    nodes = []
    links = []

    # 1. Prepare Nodes
    # Use jieba.analyse.extract_tags to get top 20 keywords for each work
    import jieba.analyse

    work_keywords = {}

    for i, w in enumerate(works):
        # Node
        nodes.append(
            {
                "id": w["id"],
                "name": w["title"],
                "value": w.get("char_count", 0),  # Size
                "category": w.get("category", "未分类"),
                "date": w.get("writing_date") or w.get("added_date", ""),
                "symbolSize": min(
                    max(w.get("char_count", 0) / 100, 5), 50
                ),  # Clamp size
            }
        )

        # Extract Keywords
        content = w.get("content", "")
        # Only analyze if content is sufficient
        if len(content) > 50:
            keywords = set(jieba.analyse.extract_tags(content, topK=20))
            work_keywords[w["id"]] = keywords

    # 2. Generate Links (Intertextuality)
    # Compare every pair
    # Optimization: Only top interactions? No, let's do all-to-all but threshold high

    w_ids = list(work_keywords.keys())
    for i in range(len(w_ids)):
        for j in range(i + 1, len(w_ids)):
            id_a = w_ids[i]
            id_b = w_ids[j]

            set_a = work_keywords[id_a]
            set_b = work_keywords[id_b]

            # Intersection
            intersection = set_a.intersection(set_b)

            # Jaccard Sim = intersection / union
            # But simple count is maybe better for "number of shared specific terms"
            shared_count = len(intersection)

            # Threshold: share at least 2 significant keywords to form a weak link
            # Share 5+ for strong link
            if shared_count >= 2:
                links.append(
                    {
                        "source": id_a,
                        "target": id_b,
                        "value": shared_count,
                        "lineStyle": {
                            "width": min(shared_count / 2, 5),
                            "opacity": 0.6 if shared_count > 3 else 0.2,
                        },
                    }
                )

    return {
        "nodes": nodes,
        "links": links,
        "categories": [{"name": c} for c in set(n["category"] for n in nodes)],
    }


def format_date_cn(date_str):
    if not date_str:
        return "未知日期"
    try:
        from datetime import datetime

        if "T" in date_str:
            dt = datetime.fromisoformat(date_str)
        elif len(date_str) >= 10 and date_str[4] == "-" and date_str[7] == "-":
            dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        else:
            return date_str
        return f"{dt.year}年 {dt.month}月 {dt.day}日"
    except Exception:
        return date_str
