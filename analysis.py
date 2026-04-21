"""
Text Analysis Module - 文本分析模块
用于字频分析、标签建议等功能
"""

import re
from collections import Counter
import jieba

# 停用词集合
STOPWORDS = {
    "的",
    "一",
    "是",
    "在",
    "不",
    "了",
    "有",
    "和",
    "人",
    "这",
    "中",
    "大",
    "为",
    "上",
    "个",
    "国",
    "我",
    "以",
    "要",
    "他",
    "时",
    "来",
    "用",
    "们",
    "生",
    "到",
    "作",
    "地",
    "于",
    "出",
    "就",
    "分",
    "对",
    "成",
    "会",
    "可",
    "主",
    "发",
    "年",
    "动",
    "同",
    "工",
    "也",
    "能",
    "下",
    "过",
    "民",
    "前",
    "面",
    "说",
    "去",
    "当",
    "样",
    "与",
    "好",
    "自",
    "性",
    "表",
    "起",
    "实",
    "问",
    "把",
    "因",
    "那",
    "得",
    "变",
    "多",
    "若",
    "向",
    "似",
    "后",
    "则",
    "两",
    "还",
    "方",
    "很",
    "通",
    "并",
    "且",
    "已",
    "常",
    "每",
    "三",
    "体",
    "法",
    "十",
    "etc",
    "所",
    "而",
    "然",
    "又",
    "天",
    "着",
    "小",
    "我的",
    "是否",
    "还是",
    "这样",
    "那样",
    "什么",
    "哪些",
    "如何",
    "为什么",
    "怎样",
    "呢",
    "吗",
    "啊",
    "哦",
    "嗯",
    "咦",
    "呀",
    "哈",
    "嘿",
    "嘘",
    "啦",
    "哈哈",
    "嘻嘻",
    "哈哈哈",
}


def analyze_word_frequency(content, top_n=20):
    """
    分析单篇作品的字频和词频
    返回：{
        'characters': [{'char': '字', 'count': 数字}, ...],
        'words': [{'word': '词语', 'count': 数字}, ...],
        'total_chars': 总字数,
        'unique_chars': 不重复字数
    }
    """
    # 过滤掉非中文字符和标点
    content = re.sub(r"[^\u4e00-\u9fff]", "", content)

    if not content:
        return {"characters": [], "words": [], "total_chars": 0, "unique_chars": 0}

    # 字频分析
    char_counter = Counter(content)
    characters = [
        {"char": char, "count": count}
        for char, count in char_counter.most_common(top_n)
    ]

    # 词频分析
    words = jieba.cut(content)
    words = [w for w in words if len(w) > 1 and w not in STOPWORDS]
    word_counter = Counter(words)
    words_list = [
        {"word": word, "count": count}
        for word, count in word_counter.most_common(top_n)
    ]

    return {
        "characters": characters,
        "words": words_list,
        "total_chars": len(content),
        "unique_chars": len(char_counter),
    }


def analyze_global_word_frequency(all_works, top_n=30):
    """
    分析所有作品的总体字频和词频
    """
    all_content = "".join(work.get("content", "") for work in all_works)
    all_content = re.sub(r"[^\u4e00-\u9fff]", "", all_content)

    if not all_content:
        return {"characters": [], "words": [], "total_chars": 0, "unique_chars": 0}

    # 字频分析
    char_counter = Counter(all_content)
    characters = [
        {"char": char, "count": count}
        for char, count in char_counter.most_common(top_n)
    ]

    # 词频分析
    words = jieba.cut(all_content)
    words = [w for w in words if len(w) > 1 and w not in STOPWORDS]
    word_counter = Counter(words)
    words_list = [
        {"word": word, "count": count}
        for word, count in word_counter.most_common(top_n)
    ]

    return {
        "characters": characters,
        "words": words_list,
        "total_chars": len(all_content),
        "unique_chars": len(char_counter),
    }


def suggest_tags(content, max_tags=8):
    """
    根据内容建议标签
    通过提取高频词和关键词来生成标签建议
    """
    # 提取词语
    words = jieba.cut(content)

    # 过滤
    filtered_words = []
    for w in words:
        if len(w) >= 2 and w not in STOPWORDS:
            filtered_words.append(w)

    # 统计词频
    word_counter = Counter(filtered_words)

    # 获取高频词作为标签建议
    suggested_tags = [
        word
        for word, count in word_counter.most_common(max_tags * 2)
        if count >= 2  # 至少出现2次
    ][:max_tags]

    return suggested_tags


def extract_keywords(content, max_keywords=15):
    """
    提取关键词，用于搜索和分析
    """
    # 分词
    words = jieba.cut(content)

    # 过滤
    filtered_words = []
    for w in words:
        if len(w) >= 2 and w not in STOPWORDS:
            filtered_words.append(w)

    # 统计词频
    word_counter = Counter(filtered_words)

    # 获取关键词
    keywords = [word for word, count in word_counter.most_common(max_keywords)]

    return keywords
