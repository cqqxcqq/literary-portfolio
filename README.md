# Literary Portfolio

A polished Flask-based Chinese literary portfolio application built for writers, researchers, and literary creators.

它不仅是一个作品存储库，还是一个面向中文写作与创作分析的轻量级工作台。

## 为什么这个项目很好

- 专注中文文学创作：内置中文文本统计、词频分析、标签建议，适合文学作品管理。
- AI 辅助分析：支持 AI 分析与作品对比，帮助你从写作风格、关键词、语义主题上快速发现创作特征。
- 归档机制清晰：可以封存已完成/不活跃作品，避免干扰当前写作和分析结果。
- PDF 导出功能：作品可直接导出为 PDF，方便整理、保存与分享。
- 易于扩展：基于 Flask 的简洁架构，适合后续加入更多 AI、文本搜索、写作辅助功能。

## 主要功能

- 全局作品库管理与分类展示
- 作品归档 / 解封，以及归档作品的单独查看
- AI 智能分析与作品对比功能
- 文章统计、词频分析、标签推荐
- PDF 导出与多视图展示
- 支持 `txt` / `docx` / `md` 等文件上传

## 项目优势

- 轻量但功能全面：用最少的依赖完成作品存储、分析、导出和 AI 拓展。
- 适配中文文本：通过 `jieba` 等库处理中文分词，统计结果更适合语文表达习惯。
- 可视化与交互兼顾：结合前端模板和 JS，提供快速的页面交互与 modal 弹窗体验。
- 开发友好：结构清晰，主逻辑集中在 `app.py`，分析流程和工具函数可直接阅读与扩展。

## 目录结构

- `app.py` - Flask 主应用入口和路由
- `utils.py` - 上传管理、PDF 生成、文本处理、通用工具
- `analysis.py` - 词频、标签建议、统计分析逻辑
- `ai_service.py` - AI 接口封装与分析请求处理
- `templates/` - Jinja2 页面模板
- `static/` - CSS/JS 静态资源
- `data/` - 数据文件，含 `works.json`、`literary_dna.json`、分析历史
- `uploads/` - 上传文件存放目录
- `exports/` - 导出文件目录
- `test_bugs.py` - 测试套件
- `streamlit_app.py` - Streamlit 备用界面

## 技术栈

- Python 3.13
- Flask 3.0
- Jinja2 模板
- ReportLab PDF 生成
- jieba 中文分词
- python-docx 文档读取

## 安装依赖

```bash
python -m pip install -r requirements.txt
```

如果你使用虚拟环境，请先激活：

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## 运行应用

```bash
python app.py
```

然后访问：

- `http://127.0.0.1:5000/`

## 运行测试

```bash
python -m pytest test_bugs.py -q
```

## 推荐 git 忽略规则

建议忽略以下运行时文件，以保持仓库整洁：

```gitignore
__pycache__/
*.pyc
exports/
data/dna_history.json
uploads/
```

## 重要说明

- `data/works.json` 为核心作品数据文件，需谨慎决定是否提交，避免泄露个人作品内容。
- `data/dna_history.json` 主要用于本地分析历史，不建议作为版本控制内容。
- `exports/` 下的 PDF 通常为导出结果，不应直接提交到仓库。

## 适用场景

- 个人写作者管理小说、散文、诗歌等作品
- 文学创作研究者做文本分析与风格对比
- 创作团队记录、归档和生成导出内容

## 未来扩展方向

- 添加 AI 自动写作辅助和续写建议
- 增强作品检索与全文搜索
- 支持更多导出格式（Markdown、Word、EPUB）
- 集成多用户登录和创作者空间
