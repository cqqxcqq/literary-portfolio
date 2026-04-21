import requests
import json
import logging
import re
import time
from functools import wraps
from typing import Optional

logger = logging.getLogger(__name__)


def retry_on_failure(max_retries=2, delay=1):
    """遇到临时性错误时自动重试。"""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exception = e
                    error_str = str(e).lower()
                    # 认证错误不重试，直接报错
                    if any(
                        k in error_str
                        for k in [
                            "401",
                            "403",
                            "invalid",
                            "authentication",
                            "unauthorized",
                            "api key",
                        ]
                    ):
                        raise
                    if attempt < max_retries:
                        wait = delay * (attempt + 1)
                        logger.warning(
                            f"第 {attempt + 1} 次调用失败，{wait}秒后重试: {e}"
                        )
                        time.sleep(wait)
            raise last_exception

        return wrapper

    return decorator


def extract_json_from_response(text):
    """
    从 AI 的回复中提取 JSON。
    AI 的回复经常带有 markdown 代码块或前后废话，这里做清理。
    """
    if not text or not text.strip():
        return None

    cleaned = text.strip()

    # 去掉 markdown 代码块
    fence_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    # 直接尝试解析
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # 从文本中找第一个完整的 JSON 对象或数组
    for start_char, end_char in [("{", "}"), ("[", "]")]:
        start_idx = cleaned.find(start_char)
        if start_idx == -1:
            continue
        depth = 0
        in_string = False
        escape_next = False
        for i in range(start_idx, len(cleaned)):
            ch = cleaned[i]
            if escape_next:
                escape_next = False
                continue
            if ch == "\\" and in_string:
                escape_next = True
                continue
            if ch == '"' and not escape_next:
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == start_char:
                depth += 1
            elif ch == end_char:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(cleaned[start_idx : i + 1])
                    except json.JSONDecodeError:
                        break

    return None


class AIServiceError(Exception):
    """AI 服务的基础异常。"""

    pass


class APIKeyMissingError(AIServiceError):
    pass


class APIConnectionError(AIServiceError):
    pass


class APIResponseError(AIServiceError):
    pass


class AIService:
    """
    统一的 AI 服务层，支持多家大模型供应商。
    所有供应商都走 OpenAI 兼容的接口格式。
    """

    PROVIDERS = {
        "kimi": {
            "name": "Kimi (Moonshot)",
            "base_url": "https://api.moonshot.cn/v1",
            "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
            "default_model": "moonshot-v1-8k",
            "max_context": 128000,
            "supports_json_mode": False,
            "notes": "中文理解优秀，长上下文窗口大",
        },
        "openrouter": {
            "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "models": [
                "anthropic/claude-sonnet-4",
                "google/gemini-2.5-flash",
                "openai/gpt-4o-mini",
                "deepseek/deepseek-chat-v3-0324",
                "qwen/qwen3-235b-a22b",
            ],
            "default_model": "openai/gpt-4o-mini",
            "max_context": 128000,
            "supports_json_mode": True,
            "notes": "聚合多家模型，一个 key 用所有模型",
        },
        "groq": {
            "name": "Groq",
            "base_url": "https://api.groq.com/openai/v1",
            "models": [
                "llama-3.3-70b-versatile",
                "llama-3.1-8b-instant",
                "mixtral-8x7b-32768",
                "gemma2-9b-it",
            ],
            "default_model": "llama-3.3-70b-versatile",
            "embedding_model": "text-embedding-3-large",
            "max_context": 32768,
            "supports_json_mode": True,
            "notes": "速度极快，免费额度慷慨",
        },
        "deepseek": {
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com/v1",
            "models": ["deepseek-chat", "deepseek-reasoner"],
            "default_model": "deepseek-chat",
            "max_context": 64000,
            "supports_json_mode": True,
            "notes": "中文能力强，价格极低",
        },
        "openai": {
            "name": "OpenAI",
            "base_url": "https://api.openai.com/v1",
            "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-nano"],
            "default_model": "gpt-4o-mini",
            "embedding_model": "text-embedding-3-large",
            "max_context": 128000,
            "supports_json_mode": True,
            "notes": "生态最成熟",
        },
        "siliconflow": {
            "name": "SiliconFlow",
            "base_url": "https://api.siliconflow.cn/v1",
            "models": [
                "Qwen/Qwen2.5-7B-Instruct",
                "deepseek-ai/DeepSeek-V3",
                "THUDM/glm-4-9b-chat",
            ],
            "default_model": "Qwen/Qwen2.5-7B-Instruct",
            "max_context": 32000,
            "supports_json_mode": True,
            "notes": "国内直连，多种开源模型",
        },
        "custom": {
            "name": "自定义端点",
            "base_url": "",
            "models": [],
            "default_model": "",
            "embedding_model": "text-embedding-3-large",
            "max_context": 8000,
            "supports_json_mode": False,
            "notes": "任何兼容 OpenAI 接口的服务",
        },
    }

    def __init__(self, settings: dict):
        self.ai_settings = settings.get("ai_settings", {})
        self.active_provider = self.ai_settings.get("active_provider", "kimi")
        self.model = self.ai_settings.get("model", "")
        self.default_temperature = self.ai_settings.get("temperature", 0.7)

        if not self.model:
            provider_info = self.PROVIDERS.get(self.active_provider, {})
            self.model = provider_info.get("default_model", "")

    # ─── 配置相关 ─────────────────────────────────────────────

    def _get_api_key(self) -> str:
        return self.ai_settings.get(f"{self.active_provider}_key", "").strip()

    def _get_base_url(self) -> str:
        if self.active_provider == "custom":
            return self.ai_settings.get("custom_base_url", "").strip().rstrip("/")
        return self.PROVIDERS.get(self.active_provider, {}).get("base_url", "")

    def _get_max_context(self) -> int:
        return self.PROVIDERS.get(self.active_provider, {}).get("max_context", 8000)

    def _get_embedding_model(self) -> str:
        provider_info = self.PROVIDERS.get(self.active_provider, {})
        return self.ai_settings.get(
            "embedding_model",
            provider_info.get("embedding_model", provider_info.get("default_model", "")),
        )

    def _supports_json_mode(self) -> bool:
        return self.PROVIDERS.get(self.active_provider, {}).get(
            "supports_json_mode", False
        )

    def _truncate(self, text: str, max_chars: Optional[int] = None) -> str:
        """截断过长的文本，给模型留出余量。粗略按1个汉字≈2个token估算。"""
        if max_chars is None:
            max_chars = int(self._get_max_context() * 0.4)
        if len(text) > max_chars:
            return text[:max_chars] + "\n\n……（原文过长，已截取前半部分）"
        return text

    def is_configured(self) -> bool:
        return bool(self._get_api_key() and self._get_base_url())

    @classmethod
    def get_all_providers_info(cls) -> dict:
        """给设置页面用的供应商信息。"""
        return {
            key: {
                "name": val["name"],
                "models": val["models"],
                "default_model": val.get("default_model", ""),
                "notes": val.get("notes", ""),
            }
            for key, val in cls.PROVIDERS.items()
        }

    # ─── 核心调用 ─────────────────────────────────────────────

    @retry_on_failure(max_retries=2, delay=1.5)
    def chat_completion(
        self,
        messages: list,
        temperature: Optional[float] = None,
        max_tokens: int = 2000,
        json_mode: bool = False,
    ) -> str:
        api_key = self._get_api_key()
        base_url = self._get_base_url()

        if not api_key:
            provider_name = self.PROVIDERS.get(self.active_provider, {}).get(
                "name", self.active_provider
            )
            raise APIKeyMissingError(
                f"还没有填写 {provider_name} 的 API Key，去设置里填一下。"
            )

        if not base_url:
            raise APIConnectionError("API 地址没有配置。")

        if temperature is None:
            temperature = self.default_temperature

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        if self.active_provider == "openrouter":
            headers["HTTP-Referer"] = self.ai_settings.get(
                "site_url", "http://localhost:5000"
            )
            headers["X-Title"] = "Literary Portfolio"

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if json_mode and self._supports_json_mode():
            payload["response_format"] = {"type": "json_object"}

        logger.info(
            f"调用 AI: {self.active_provider}/{self.model}, {len(messages)} 条消息"
        )

        try:
            response = requests.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=90,
            )
        except requests.exceptions.Timeout:
            raise APIConnectionError("等了90秒还没回应，可能是模型太忙了，稍后再试。")
        except requests.exceptions.ConnectionError:
            raise APIConnectionError(f"连不上 {base_url}，检查一下网络或者地址对不对。")
        except requests.exceptions.RequestException as e:
            raise APIConnectionError(f"网络出了问题: {str(e)}")

        if response.status_code != 200:
            error_msg = f"HTTP {response.status_code}"
            try:
                err_body = response.json()
                api_error = err_body.get("error", {})
                if isinstance(api_error, dict):
                    error_msg = api_error.get("message", error_msg)
                elif isinstance(api_error, str):
                    error_msg = api_error
            except (json.JSONDecodeError, KeyError):
                error_msg = response.text[:300] if response.text else error_msg

            if response.status_code == 401:
                raise APIKeyMissingError(f"API Key 不对或者过期了: {error_msg}")
            elif response.status_code == 429:
                raise APIResponseError(f"调用太频繁了，歇一会儿: {error_msg}")
            else:
                raise APIResponseError(
                    f"接口报错了 ({response.status_code}): {error_msg}"
                )

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            logger.info(f"收到回复，{len(content)} 字")
            return content.strip()
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise APIResponseError(f"回复格式不对，解析不了: {str(e)}")

    def check_connection(self) -> tuple:
        """测试一下能不能通。"""
        if not self.is_configured():
            return False, "还没配置 API Key 或地址"
        try:
            self.chat_completion(
                [{"role": "user", "content": "请回复「好」。"}],
                temperature=0,
                max_tokens=10,
            )
            provider_name = self.PROVIDERS.get(self.active_provider, {}).get(
                "name", "?"
            )
            return True, f"通了 ({provider_name} / {self.model})"
        except AIServiceError as e:
            return False, str(e)
        except Exception as e:
            return False, f"出了点意外: {str(e)}"

    # ─── 内部工具 ─────────────────────────────────────────────

    def _ask(
        self,
        system_prompt: str,
        content: str,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        max_input_chars: Optional[int] = None,
    ) -> str:
        """最常用的调用方式：一条系统指令 + 一条用户内容，返回文本。"""
        messages = [
            {"role": "system", "content": system_prompt.strip()},
            {"role": "user", "content": self._truncate(content, max_input_chars)},
        ]
        return self.chat_completion(
            messages, temperature=temperature, max_tokens=max_tokens
        )

    def create_embedding(self, text: str, max_chars: Optional[int] = 3000) -> list:
        if not text:
            return []

        api_key = self._get_api_key()
        base_url = self._get_base_url()
        model = self._get_embedding_model()
        text = self._truncate(text, max_chars)

        if not api_key:
            provider_name = self.PROVIDERS.get(self.active_provider, {}).get(
                "name", self.active_provider
            )
            raise APIKeyMissingError(
                f"还没有填写 {provider_name} 的 API Key，去设置里填一下。"
            )

        if not base_url:
            raise APIConnectionError("API 地址没有配置。")

        if not model:
            raise APIResponseError("没有配置 Embedding 模型。")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        if self.active_provider == "openrouter":
            headers["HTTP-Referer"] = self.ai_settings.get(
                "site_url", "http://localhost:5000"
            )
            headers["X-Title"] = "Literary Portfolio"

        payload = {"model": model, "input": text}

        try:
            response = requests.post(
                f"{base_url}/embeddings",
                headers=headers,
                json=payload,
                timeout=90,
            )
        except requests.exceptions.Timeout:
            raise APIConnectionError("等了90秒还没回应，可能是模型太忙了，稍后再试。")
        except requests.exceptions.ConnectionError:
            raise APIConnectionError(f"连不上 {base_url}，检查一下网络或者地址对不对。")
        except requests.exceptions.RequestException as e:
            raise APIConnectionError(f"网络出了问题: {str(e)}")

        if response.status_code != 200:
            error_msg = f"HTTP {response.status_code}"
            try:
                err_body = response.json()
                api_error = err_body.get("error", {})
                if isinstance(api_error, dict):
                    error_msg = api_error.get("message", error_msg)
                elif isinstance(api_error, str):
                    error_msg = api_error
            except (json.JSONDecodeError, KeyError):
                error_msg = response.text[:300] if response.text else error_msg

            if response.status_code == 401:
                raise APIKeyMissingError(f"API Key 不对或者过期了: {error_msg}")
            elif response.status_code == 429:
                raise APIResponseError(f"调用太频繁了，歇一会儿: {error_msg}")
            else:
                raise APIResponseError(
                    f"接口报错了 ({response.status_code}): {error_msg}"
                )

        try:
            data = response.json()
            vector = data["data"][0]["embedding"]
            return vector
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise APIResponseError(f"Embedding 回复格式不对，解析不了: {str(e)}")

    def _ask_for_json(
        self,
        system_prompt: str,
        content: str,
        temperature: float = 0.5,
        max_tokens: int = 1500,
        max_input_chars: Optional[int] = None,
    ) -> Optional[dict]:
        """需要结构化数据时用。会在提示词里要求 JSON，并尝试解析。"""
        full_prompt = (
            system_prompt.strip() + "\n\n请严格以 JSON 格式返回，不要加其他文字。"
        )
        messages = [
            {"role": "system", "content": full_prompt},
            {"role": "user", "content": self._truncate(content, max_input_chars)},
        ]
        raw = self.chat_completion(
            messages, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        parsed = extract_json_from_response(raw)
        if parsed is None:
            logger.warning(f"JSON 解析失败，原始回复: {raw[:200]}")
        return parsed

    # ─── 单篇作品分析 ─────────────────────────────────────────

    def analyze_deep_theme(self, text: str) -> str:
        """挖掘一篇作品深处可能连作者自己都没察觉的主题。"""
        prompt = """
你是一位沉浸文学多年的评论家，现在读到一篇作品。
请不要做表面的关键词提取，而是沉下去——这篇文字的底下埋着什么？
写作者也许自己没有完全意识到，但文字泄露了ta真正在乎的东西。

用两到三段话来写。
像给一个你尊重的朋友写信，谈你读完后的真实想法。
不要列清单，不要用学术腔，就是好好说话。
"""
        return self._ask(prompt, text, temperature=0.8, max_tokens=2000)

    def simulate_reader_feedback(self, text: str, persona: str = "general") -> str:
        """
        模拟一个读者读完之后的真实反应。

        persona 可选：
          general  — 普通读者
          critical — 严格的评论家
          emotional — 很感性的读者
          editor — 出版社编辑
          student — 中文系学生
        """
        personas = {
            "general": (
                "你是一个普通的读者，平时喜欢看书但不做学术研究。"
                "你读完了这篇东西，现在和朋友聊天时说起它。"
                "你会怎么说？哪里你停下来多看了一遍，哪里你觉得有点无聊，"
                "最后读完你心里是什么感觉。"
                "说人话，别像在写书评。"
            ),
            "critical": (
                "你是一个在文学���志写了十几年评论的人，眼光很毒。"
                "请认真评价这篇作品——结构好不好，语言有没有力量，立意到不到位。"
                "好的地方要说到点子上，差的地方要举出具体的句子。"
                "你可以严格，但不要刻薄。"
            ),
            "emotional": (
                "你是一个特别容易被文字打动的人。读诗会哭，看小说会失眠。"
                "请描述你读这篇东西时的感受——"
                "在哪一句你心里动了一下，哪个画面你看到了，结尾让你怎样。"
                "不用分析，只说感受。"
            ),
            "editor": (
                "你是出版社的编辑，桌上堆着几百份来稿，你在看这一篇。"
                "你关心的是：文字功底怎样，这个题材有没有读者，"
                "如果要出版需要改什么，你对这个作者有什么建议。"
                "说话直接一点，别绕弯子。"
            ),
            "student": (
                "你是中文系大三的学生，正在写一篇关于当代散文的课程论文。"
                "你从文学理论的角度看这篇作品——叙事策略、修辞、互文性。"
                "但你说话还是像个年轻人，不要装老教授的腔调。"
            ),
        }
        prompt = personas.get(persona, personas["general"])
        return self._ask(prompt, text, temperature=0.7, max_tokens=2000)

    def suggest_tags(self, text: str) -> list:
        """读完一篇作品后建议几个细粒度的标签，像「南方」「雨」「告别」而不是「散文」。"""
        prompt = """
读完这篇作品，请给出3到5个最贴切的标签。
不要体裁标签（散文、诗歌这种），要意象和主题层面的。
比如"铁轨""深夜""父亲""潮湿""遗忘"。

返回格式：{"tags": ["标签1", "标签2", "标签3"]}
"""
        result = self._ask_for_json(prompt, text, temperature=0.5, max_tokens=500)
        if result and isinstance(result.get("tags"), list):
            return [str(t).strip() for t in result["tags"] if t and str(t).strip()][:5]

        # 解析失败的话从原始回复里捞
        raw = self._ask(
            "请给这篇作品起3到5个标签词，用逗号分隔，只给标签不要别的。",
            text,
            temperature=0.5,
            max_tokens=200,
        )
        tags = [
            t.strip().strip("\"'") for t in re.split(r"[,，、\n]", raw) if t.strip()
        ]
        return [t for t in tags if len(t) < 10][:5]

    def assess_difficulty(self, text: str) -> str:
        """评估一篇作品的阅读门槛，说人话。"""
        prompt = """
请评估这篇作品的阅读难度。

我想知道的是：
- 大概适合什么样的读者（年龄、阅读经验）
- 用词是不是偏难
- 有没有需要特定知识背景才能读懂的地方
- 大概需要几分钟读完

不要打分，不要用表格，就像跟我聊天一样说几句。
"""
        return self._ask(prompt, text, temperature=0.4, max_tokens=800)

    def diagnose_narrative_rhythm(self, text: str) -> str:
        """诊断一篇作品的叙事节奏有没有问题。"""
        prompt = """
你是一个对节奏特别敏感的编辑。请看看这篇作品的节奏。

具体来说：
- 有没有哪里铺垫太长，读着读着走神了
- 有没有哪里转弯太急，读者还没反应过来就跳到下一件事了
- 长段和短段的搭配有没有喘息的空间
- 长句子和短句子的交替有没有创造节奏感

引用原文里的句子来说明问题（不用引全，几个字能定位就行）。
然后给一两个具体可操作的修改方向。

不要面面俱到，挑最重要的两三点说透就好。
"""
        return self._ask(prompt, text, temperature=0.6, max_tokens=2000)

    def check_redundancy(self, text: str) -> str:
        """找出可以删掉的冗余句子。好文章是删出来的。"""
        prompt = """
帮我看看这篇作品里有没有可以删掉的句子。

找那些：
- 删了不影响意思也不影响美感的
- 和前后句说了同样的事情的
- 形容词堆得太多的地方
- 已经用画面表达了的东西又用旁白解释了一遍的

对每个你觉得可以删的句子，引用原文，然后用一句话说为什么可以删。
最后大概估一下你建议总共删多少字。

语气温和但诚实，像一个帮你改稿子的老朋友。
"""
        return self._ask(prompt, text, temperature=0.5, max_tokens=2500)

    def assess_opening(self, text: str) -> str:
        """专门评价一篇作品的开头好不好。"""
        opening = text[:800]
        prompt = """
只看这篇作品的开头（前几段），回答我四个问题：

第一句话吸不吸引人？看到第一句我想不想继续往下读？
开头有没有画面感？我能不能迅速"看到"一个场景？
有没有什么让我好奇的东西？有没有悬念或疑问被抛出来？
前几句的语速和气息对不对？是太急了还是太慢了？

每个问题说两三句话就够了。
如果你觉得开头可以更好，说一个方向性的建议——但不要帮作者重写。
"""
        return self._ask(prompt, opening, temperature=0.6, max_tokens=1200)

    def rewrite_perspectives(self, text: str) -> str:
        """对一个段落提供几种不同方向的改写，供参考。"""
        excerpt = text[:600]
        prompt = """
下面是一段文字。请提供四种不同方向的改写，每种都是对同一段话的重新表达：

1. 更口语化 —— 像和朋友说话
2. 更文雅 —— 提升文字的典雅程度
3. 更简洁 —— 用最少的字说同样的事
4. 换个视角 —— 如果原文是第三人称就改成第一人称，反之亦然

直接给出改写后的文字，每种前面标注方向名称。
这些只是参考，原文可能本来就是最好的。
"""
        return self._ask(prompt, excerpt, temperature=0.7, max_tokens=2000)

    def literary_translate(self, text: str, direction: str = "to_classical") -> str:
        """文学性的语体转换。不是机械翻译，而是保持韵味的再创造。"""
        prompts = {
            "to_classical": (
                "请把这段白话文���成半文言的风格。"
                "不要生硬地套古文句式，追求的是一种自然的典雅感——"
                "就像一个读过很多古书的人在用文言的气韵写现代的事。"
            ),
            "to_modern": (
                "请把这段偏文言的文字翻成流畅的现代白话。"
                "不是逐字翻译，而是用今天的中文重新表达同样的意境。"
                "翻完之后应该像一段好的当代散文。"
            ),
            "to_english": (
                "请把这段中文翻���成英文。"
                "追求文学翻译的水准——不是直译，而是传达原文的意境和节奏。"
                "读英文的人应该���感受到和读中文原文类似的东西。"
            ),
        }
        prompt = prompts.get(direction, prompts["to_classical"])
        return self._ask(prompt, text[:3000], temperature=0.7, max_tokens=2000)

    def break_through_block(self, text: str) -> str:
        """
        写作卡住时用。不续写，而是通过提问帮作者打开思路。
        这个功能刻意不帮你写，只问你问题。
        """
        prompt = """
这位作者写到这里卡住了，不知道接下来该怎么写。

你的任务不是帮ta续写。你要做的是提出5到7个问题，帮ta打开思路。

问具体的、感官性的问题，比如：
"这时候主角手里拿着什么东西？"
"如果有风，是从哪个方向吹来的？"
"场景里最不起眼的一样东西是什么？"
"主角最怕被谁看到现在的样子？"

不要给任何关于情节走向的建议。只问问题。
让作者自己从问题里找到答案。
"""
        return self._ask(prompt, text, temperature=0.8, max_tokens=1200)

    def suggest_imagery(self, concept: str) -> str:
        """给一个抽象概念，找具体的意象和隐喻来表达它。"""
        prompt = f"""
「{concept}」这个概念太抽象了，写出来容易空。
请帮我找一些具体的意象和隐喻来表达它。

分三组：
一、从中国古典诗词和典故里找的（附出处）
二、从现当代文学里找的
三、从日常生活的小细节里找的——那些大家天天见但很少注意的东西

每组找五个左右。
每个意象用一两句话说清楚它怎么和「{concept}」关联。
"""
        return self._ask(prompt, concept, temperature=0.8, max_tokens=2500)

    def generate_ending_options(self, text: str) -> str:
        """写到快结束但不知道怎么收，给几种结尾策略参考。"""
        prompt = """
这篇作品写到快结尾了，但作者不确定怎么收。

请根据已有内容的基调，给三种不同的结尾方向：

一、回环式 —— 和开头呼应，形成闭环
二、开放式 —— 留下余韵，不给答案
三、戛然而止 —— 在某个意象或动作上突然停住

每种方向：
- 说说为什么它适合这篇作品
- 建议结尾应该落在什么意象或动作上
- 给一句示范性的最后一句话（仅供参考，只写一句）

不要写完整的结尾段落。让作者自己来。
"""
        return self._ask(prompt, text, temperature=0.7, max_tokens=2000)

    def generate_outline(self, text: str) -> dict:
        """整理并升华用户的大纲草稿，输出层次清晰、富有启发性的文学创作结构。"""
        prompt = """
你面前是一份写作大纲的草稿——可能是随手记的笔记、散乱的要点、或者半成品的提纲。

你的任务是：**整理、完善并适度升华**。
在忠实于原意的前提下，不仅要理清结构，还要通过你的文学理解力，为作者提供更具深度和画面感的补充建议：
- 理清层次：区分章节/段落与具体的子情节/细节，构建逻辑严密的文学骨架。
- 提炼核心：将每个段落的核心动作或情感浓缩为精准的概括（不超过两句话）。
- 创造性补充：在原有的细节基础上，根据上下文逻辑，建议 1-2 个可以深化的文学细节或意象。
- 主题升华：找出贯穿全文的关键意象、象征或潜在主题，并用富有美感的词汇描述。
- 结构建议：判断最适合该内容的文学结构（如：倒叙、多线交织、环绕式等）。

请按照以下格式返回JSON（严格遵守，不要加额外字段）：
{
  "title": "大纲的标题，体现其文学核心（如果没有就用最核心的主题词）",
  "writing_note": "一段写给作者的深情备注，提醒其在写作中需要坚守的基调或灵魂（像便利贴一样，富有启发性）",
  "main_points": [
    {
      "content": "章节标题或核心情节，语言需精炼且具张力",
      "tone": "这段的情绪色彩，如：阴郁而充满希望、克制下的爆发……（3-6个字）",
      "details": ["原有的核心要点1", "建议加入的文学细节A（标注'建议'）", "画面感补足B"]
    }
  ],
  "key_themes": ["具体的意象/象征1", "具体的意象/象征2"],
  "structure_type": "文体与结构判断，如：意识流叙事/三幕式戏剧结构/并置意象诗……",
  "writing_tips": ["针对这份大纲的 2-3 条深度写作建议，包括叙述视角、节奏控制、或意象处理等方案"]
}

要求：
- main_points 严禁打乱作者原有的叙事逻辑顺序。
- content 不仅是索引，更应是情节的灵魂概括，激发作者动笔的欲望。
- details 应包含作者原有的要点，并根据逻辑延伸出更具画面感的补足，不要太精干，适当加补充。
- key_themes 应是原文中自然生发的，而非凭空臆造。
- 语言风格应专业且富有文学底蕴。
"""
        return self._ask_for_json(prompt, text, temperature=0.35, max_tokens=3000)

    # ─── 跨作品分析 ───────────────────────────────────────────

    def generate_style_fingerprint(self, all_works_sample: str) -> str:
        """
        读完一个人的所有作品后，给出一份风格指纹报告。
        传入各篇作品的拼接片段。
        """
        prompt = """
你是一个读了很多很多书的文体研究者。
现在你读完了一位作者的多篇作品，请写一份关于ta的「风格指纹」。

我想知道：

ta的句子倾向——是短促有力还是绵长舒缓？
ta嘴边最常挂着的修辞手法是什么？
ta的文字世界里反复出现哪些东西——什么样的天气、什么样的物件、什么样的场所？
ta习惯站在什么位置叙述——第一人称、第三人称、还是一个旁观者？
ta的文字底色是什么情绪——是温暖的还是清冷的，是克制的还是汹涌的？

最后，用一小段话描绘"这是一个怎样的写作者"——
就像你在一个文学沙龙里向别人介绍ta。

不要列清单，像写一篇短文一样写出来。
"""
        return self._ask(
            prompt,
            all_works_sample,
            temperature=0.7,
            max_tokens=3000,
            max_input_chars=12000,
        )

    def get_literary_coordinates(self, all_works_sample: str) -> str:
        """
        把一个作者的风格放在一个二维坐标系上定位。
        横轴：古典 ←→ 现代
        纵轴：内省 ←→ 外向
        """
        prompt = """
请读完这位作者的作品片段后，做一件有趣的事——
把ta的写作风格放在一个坐标系里定位。

横轴是「古典 ←→ 现代」，从0到10。
纵轴是「内省 ←→ 外向」，从0到10。

告诉我：
- ta大概在什么位置，为什么
- 在这个位置附近有哪两三个知名的中文作家，为什么觉得风格相近
- 这个象限的写作者通常有什么共同特征

这个定位不需要精确——它更像是一个帮助作者认识自己的工具。
用聊天的方式说就好。
"""
        return self._ask(
            prompt,
            all_works_sample,
            temperature=0.5,
            max_tokens=1500,
            max_input_chars=10000,
        )

    def analyze_evolution(self, works_chronological: list) -> str:
        """
        分析一个人不同时期的写作是怎么变化的。

        传入按时间排序的列表，每项包含 date、title、content_sample。
        """
        lines = []
        for w in works_chronological:
            sample = w.get("content_sample", "")[:400]
            lines.append(
                f"【{w.get('date', '未知')}】《{w.get('title', '无题')}》\n{sample}"
            )
        text = "\n\n---\n\n".join(lines)

        prompt = """
以下是一位作者不同时期的作品片段，按时间排列。

请读完后谈谈你看到了什么变化：
- 早期在写什么，后来转向了什么
- 语言控制力有没有明显的进步
- 情感基调变了没有——是变沉了还是变亮了
- 有没有某个时间点风格突然转了弯

不要只念时间线，要有判断和洞见。
像一个读了ta所有作品的老读者在回顾ta的创作路。
"""
        return self._ask(
            prompt, text, temperature=0.7, max_tokens=3000, max_input_chars=12000
        )

    def suggest_sorting(self, works_metadata: list) -> str:
        """
        帮一本文集建议最佳的编排顺序。

        传入作品列表，每项含 id、title、category、excerpt、char_count。
        """
        data_str = json.dumps(works_metadata, ensure_ascii=False, indent=1)
        prompt = """
你是一个有经验的文学编辑，正在帮一个作者排文集的目录。

这些是待收录的作品。请建议一个编排顺序，并解释你的考虑：
- 哪一篇放在开头来定调，为什么
- 中间怎么安排，考虑主题的衔接和长短的搭配
- 哪一篇放在最后压轴，为什么

请把建议的顺序按作品标题列出来，然后用一两段话说说你的整体编排思路。
"""
        return self._ask(prompt, data_str, temperature=0.6, max_tokens=2000)

    def suggest_sections(self, works_metadata: list) -> str:
        """建议把作品分成几个辑，每辑起个名字。"""
        data_str = json.dumps(works_metadata, ensure_ascii=False, indent=1)
        prompt = """
这些作品要编成一本文集。请帮忙分成三到五个辑。

每个辑：
- 起一个有诗意的名字
- 用一两句话说这个辑的气质
- 列出属于这个辑的作品标题

最后简单说一下你分辑的整体逻辑是什么。
"""
        return self._ask(prompt, data_str, temperature=0.6, max_tokens=2000)

    def gap_analysis(self, works_summaries: str) -> str:
        """看看一个作者的创作版图上还有什么空白。"""
        prompt = """
读完这位作者所有作品的摘要，请想想——
如果ta要出一本丰满的文集，还缺什么？

不要笼统地说"你应该写更多关于爱情的作品"。
要具体——比如"你写了很多离别但从未写过重逢，这个对照会很有力"。

先说ta现在覆盖了哪些领域（做得好的），
再说有哪些值得探索但还没碰的方向。
最后给一两个具体的、让人想动笔的建议。
"""
        return self._ask(
            prompt,
            works_summaries,
            temperature=0.8,
            max_tokens=2000,
            max_input_chars=10000,
        )

    def batch_analyze_works(self, works: list, batch_size: int = 5) -> list:
        """分批分析作品，返回每批的分析结果"""
        results = []
        for i in range(0, len(works), batch_size):
            batch = works[i : i + batch_size]
            batch_text = "\n\n".join(batch)

            prompt = """
分析这一组作品，识别以下内容：

1. 主要主题：这一组作品在写什么？
2. 常用意象：有哪些反复出现的东西（自然、物品、人物类型等）？
3. 情感基调：整体是温暖/清冷/克制/汹涌？
4. 叙事特点：第一/第三人称？主观/客观？
5. 句子风格：短促/绵长？口语化/书面化？

用简洁的列表形式回复。
"""
            analysis = self._ask(
                prompt,
                batch_text,
                temperature=0.5,
                max_tokens=1000,
                max_input_chars=3000,
            )
            results.append(f"【第{i // batch_size + 1}批】\n{analysis}")

        return results

    def synthesize_style_fingerprint(self, batch_results: list) -> str:
        """综合多批分析结果，生成风格指纹报告"""
        combined = "\n\n".join(batch_results)

        prompt = """
你是文体研究者，已分析了一位作者的多组作品。现在请综合所有分析，生成一份完整的「风格指纹」报告。

报告需要包含：
1. 句式特点：短促有力还是绵长舒缓？
2. 常用修辞：哪些修辞手法最常见？
3. 意象图谱：反复出现的事物（天气、物件、场所、人物类型）
4. 叙事视角：站在什么位置叙述？
5. 情感底色：温暖/清冷/克制/汹涌？

最后用一段话描绘"这是一个怎样的写作者"，就像在文学沙龙里向别人介绍ta。

不要列清单，像写一篇短文一样。
"""
        return self._ask(
            prompt, combined, temperature=0.7, max_tokens=2500, max_input_chars=8000
        )

    def synthesize_literary_coordinates(self, batch_results: list) -> str:
        """综合多批分析结果，定位文学坐标"""
        combined = "\n\n".join(batch_results)

        prompt = """
你是文学评论家，已分析了一位作者的多组作品。现在请综合所有分析，给出ta的「文学坐标」。

横轴是「古典 ←→ 现代」(0-10)
纵轴是「内省 ←→ 外向」(0-10)

请给出：
- 大概位置和理由
- 附近的两三位中文作家（为什么风格相近）
- 这个象限写作者的一般特征

用聊天的方式说，不要太学术。
"""
        return self._ask(
            prompt, combined, temperature=0.5, max_tokens=1500, max_input_chars=6000
        )

    def batch_analyze_themes(self, works: list, batch_size: int = 5) -> list:
        """分批分析作品主题，返回每批的主题列表"""
        results = []
        for i in range(0, len(works), batch_size):
            batch = works[i : i + batch_size]
            batch_text = "\n\n".join(
                [f"《{w.get('title', '')}》：{w.get('excerpt', '')}" for w in batch]
            )

            prompt = """
阅读这组作品摘要，识别每个作品的主题领域：
- 写了什么类型的情感/经历
- 涉及哪些场景/人物
- 有哪些独特的切入点

按以下格式回复：
作品名：主题1、主题2...
"""
            analysis = self._ask(
                prompt,
                batch_text,
                temperature=0.5,
                max_tokens=800,
                max_input_chars=2000,
            )
            results.append(f"【第{i // batch_size + 1}批】\n{analysis}")

        return results

    def synthesize_gap_analysis(self, batch_results: list) -> str:
        """综合多批主题分析，识别创作缺口"""
        combined = "\n\n".join(batch_results)

        prompt = """
你是编辑顾问，已分析了一位作者的所有作品。现在请综合所有分析，识别ta的「创作版图」。

请：
1. 列出ta已经覆盖的主题领域（做得好的是什么）
2. 指出还有哪些值得探索但尚未触碰的方向
3. 给1-2个具体的、可操作的写作建议

不要泛泛而谈，要有具体洞察。
例如："你写了很多离别，但从未写过重逢——这个对照会很有力量"
"""
        return self._ask(
            prompt, combined, temperature=0.8, max_tokens=2000, max_input_chars=8000
        )

    def batch_analyze_evolution(self, works_by_period: list) -> list:
        """分批分析不同时期的作品，返回每批的分析"""
        results = []
        for period_data in works_by_period:
            period_name = period_data.get("name", "未知时期")
            works_text = "\n\n".join(period_data.get("works", []))

            if not works_text.strip():
                continue

            prompt = """
分析这个时期的文学作品特点：

1. 这个时期在写什么主题？
2. 情感基调是怎样的？
3. 语言风格有什么特点？
4. 和之前的时期相比有什么变化迹象？

用简洁的语言描述。
"""
            analysis = self._ask(
                prompt,
                works_text,
                temperature=0.6,
                max_tokens=800,
                max_input_chars=2000,
            )
            results.append(f"【{period_name}】\n{analysis}")

        return results

    def synthesize_evolution(self, period_results: list) -> str:
        """综合多时期分析，生成创作演变报告"""
        combined = "\n\n".join(period_results)

        prompt = """
你是这位作者的老读者，刚读完ta所有时期的作品。请回顾ta的创作演变之路。

请分析：
1. 早期在写什么，后来转向了什么
2. 语言控制力有没有明显的进步
3. 情感基调变了没有——变沉了还是变亮了
4. 有没有某个时间点风格突然转了弯
5. 整体创作轨迹是怎样的弧线？

要有判断和洞见，不要只念时间线。像老朋友在回顾ta的创作生涯。
"""
        return self._ask(
            prompt, combined, temperature=0.7, max_tokens=2500, max_input_chars=6000
        )

    # ─── 文集生成辅助 ─────────────────────────────────────────

    def generate_preface_draft(
        self, works_summaries: str, author_name: str = ""
    ) -> str:
        """帮作者草拟一段序言。是草稿，作者自己再改。"""
        context = works_summaries
        if author_name:
            context = f"作者：{author_name}\n\n{context}"

        prompt = """
请为这本文集草拟一段序言，300到500字。

序言应该：
- 说说这些文字是怎么来的
- 点出这本集子里反复出现的关切
- 对文字和读者说几句真心话

用第一人称写。
语气要真诚、朴素——像一个人坐下来对读者说话，而不是在发表获奖感言。
这只是草稿，作者会在这个基础上改的，所以不必字字斟酌。
"""
        return self._ask(
            prompt, context, temperature=0.8, max_tokens=2000, max_input_chars=8000
        )

    def generate_book_review(
        self, works_summaries: str, collection_title: str = "文集"
    ) -> str:
        """假装是书评人，给这本文集写一篇短评。"""
        context = f"文集名：《{collection_title}》\n\n收录作品：\n{works_summaries}"
        prompt = """
假设你是一个文学杂志的书评人，刚读完这本文集。
请写一篇300字左右的短评。

提到一两篇具体作品作为例子。
优点要说，不足也可以提。
最后用一句话给一个整体评价。

风格参考《读书》或《收获》上的书评——
不用太学术，但要内行、有见地。
"""
        return self._ask(
            prompt, context, temperature=0.7, max_tokens=2000, max_input_chars=8000
        )

    def generate_author_bio(
        self, works_metadata: list, author_name: str = "", extra_info: str = ""
    ) -> str:
        """帮作者写一段简介，正式版和随意版各一个。"""
        meta_str = json.dumps(works_metadata[:20], ensure_ascii=False, indent=1)
        context = ""
        if author_name:
            context += f"作者：{author_name}\n"
        if extra_info:
            context += f"补充信息：{extra_info}\n"
        context += f"\n作品：\n{meta_str}"

        prompt = """
请根据提供的信息写两个版本的作者简介：

正式版（100字左右）——适合出版物、投稿附件。第三人称，简练得体。
随意版（50字左右）——适合个人网站或微信公号。可以有一点个性。

不要编造不存在的信息。如果信息不够，就用模糊但不假的方式处理。
两个版本之间空一行，分别标注「正式版」和「随意版」。
"""
        return self._ask(prompt, context, temperature=0.7, max_tokens=1000)

    def generate_literary_dna(self, text_sample: str) -> dict:
        """
        分析作者的"文学基因"，提取8个核心指标。
        返回 JSON 格式。
        """
        prompt = """
请**通读并综合分析**提供的所有作品片段，提取出这位作者整体的「文学基因」报告。
注意：你的分析应基于对**全部样本的宏观观察**，总结出贯穿始终的风格特征，而不仅仅是基于某一篇作品。

请严格以 JSON 格式返回，包含以下 8 个字段。每个字段请返回一个对象，包含以下属性：
- "value": (核心结果/标签，需代表整体风格)
- "quote": (原文引用，作为最具代表性的证据，30字以内)
- "source": (引用出自的作品标题，如果没有明确标题则填"未知")
- "reason": (深度分析，解释为什么这个特征能代表作者的**整体风格**，50字以内)

1. "imagery": { "value": List[str], "quote": str, "source": str, "reason": str } - 最常用的3-5个意象
2. "vocabulary": { "value": List[str], "quote": str, "source": str, "reason": str } - 最独特的3个用词
3. "rhythm": { "value": str, "quote": str, "source": str, "reason": str } - 句式节奏特征
4. "punctuation": { "value": str, "quote": str, "source": str, "reason": str } - 标点使用性格
5. "inspiration_time": { "value": str, "quote": str, "source": str, "reason": str } - 灵感时刻
6. "colors": { "value": List[str], "quote": str, "source": str, "reason": str } - 常用色调
7. "voice": { "value": str, "quote": str, "source": str, "reason": str } - 叙事声音
8. "season": { "value": str, "quote": str, "source": str, "reason": str } - 季节偏好

JSON 结构示例：
{
  "imagery": { 
    "value": ["月", "雪"], 
    "quote": "月亮已经僵成弓形...", 
    "source": "《雪月》", 
    "reason": "综观全集，作者多次借月抒发冷冽的孤独感，这一意象贯穿其创作生涯..." 
  },
  ...
}

请确保返回的是合法的 JSON。
"""
        return self._ask_for_json(
            prompt, text_sample, temperature=0.7, max_tokens=1500, max_input_chars=30000
        )

    def generate_continuation(
        self,
        context: str,
        work_type: str = "prose",
        style_hints: dict = None,
        user_works: list = None,
    ) -> str:
        """
        Generates a short, style-consistent continuation (up to half a sentence).
        Uses RAG to analyze user's existing works for personalized style matching.
        """
        # Build style context from user's works (RAG)
        style_context = ""
        if user_works and len(user_works) > 0:
            # Use recent works to build style reference
            recent_works = user_works[:5]  # Use last 5 works
            style_sample = "\n\n---\n\n".join(
                [w.get("content", "")[:800] for w in recent_works if w.get("content")]
            )
            if style_sample:
                style_context = f"""
参考这位作者最近的作品风格：
{style_sample}
"""

        # Additional style hints from DNA
        style_desc = ""
        if style_hints:
            voice = style_hints.get("voice", {}).get("value", "")
            imagery = "、".join(style_hints.get("imagery", {}).get("value", [])[:3])
            rhythm = style_hints.get("rhythm", {}).get("value", "")
            if voice or imagery or rhythm:
                style_desc = f"作者的写作特点：叙事声音偏{voice or '自然'}；常用意象包括{imagery or '自然意象'}；节奏特点是{rhythm or '流畅'}。"

        # Take the last 1200 chars and extract the last paragraph for immediate rhythm
        ctx_tail = context[-1200:]
        paragraphs = [p.strip() for p in ctx_tail.split("\n") if p.strip()]
        last_para = paragraphs[-1] if paragraphs else ctx_tail[-300:]

        type_guide = {
            "poetry": "这是诗歌，注意换行节奏，延续意象，不要凑字。",
            "prose": "这是散文，语感应自然流动，不要刻意。",
            "novel": "这是小说，延续叙事语气，可以稍长。",
        }.get(work_type, "保持原有语气。")

        prompt = f"""你是一个精通中文写作的文体顾问，正在辅助作者在光标处续写。

{style_context}

{style_desc if style_desc else ""}

要求：
1. 只输出补全内容，不重复光标前的任何文字，不加解释，不加引号。
2. 补全长度：最多半句话（8至15字），让作者有继续创作的空间。
3. {type_guide}
4. 延续最后一句的语气、节奏和情感温度。
5. 尽量模仿这位作者本人的写作风格（用词、句式、意象偏好）。

最近的段落：
{last_para}

光标在末尾，直接续写："""

        return (
            self._ask(prompt, "", temperature=0.2, max_tokens=40)
            .strip()
            .replace('"', "")
            .replace("'", "")
            .strip()
        )

    def extract_best_phrases(self, text: str) -> list:
        """从文字中提取 3-5 个最具文学美感的佳句。"""
        if not text or len(text) < 50:
            return []

        prompt = """
你是一位眼光毒辣的文学编辑。请从下文中提取 3 到 5 个最具文学美感、最动人、或最能代表作者风格的佳句。

要求：
1. 必须是原文中的原句，不要改动任何字词。
2. 每句长度最好在 10 到 40 字之间。
3. 避免太平淡的叙述句，挑选那些有画面感、有韵味、或有深刻洞察的句子。
4. 返回格式必须是纯 JSON，如下：{"phrases": ["句子1", "句子2", "句子3"]}

下文：
"""
        result = self._ask_for_json(
            prompt, text, temperature=0.4, max_tokens=1000, max_input_chars=8000
        )
        if result and isinstance(result.get("phrases"), list):
            return [
                str(p).strip()
                for p in result["phrases"]
                if p and len(str(p).strip()) > 5
            ][:5]
        return []

    # ─── 新增分析功能 ─────────────────────────────────────────

    def compare_two_works(
        self, text1: str, text2: str, title1: str = "", title2: str = ""
    ) -> str:
        """对比分析两篇作品"""
        context = (
            f"作品一：《{title1}》\n{text1}\n\n---\n\n作品二：《{title2}》\n{text2}"
        )
        prompt = """
请对比分析这两篇作品，从以下维度展开：

1. **主题与立意**：两篇在探讨什么？有何异同？
2. **语言风格**：句式、用词、修辞的差异
3. **叙事视角**：叙述角度和人称的选择
4. **情感基调**：整体情绪色彩的对比
5. **意象运用**：各自偏好的意象类型
6. **优劣互见**：各自的优势和可以互相借鉴的地方

最后给出一个整体判断：这两篇作品是同一个人在不同时期写的，还是两种完全不同的创作倾向？

用对话的语气，像在和作者讨论ta的两篇作品。
"""
        return self._ask(
            prompt, context, temperature=0.7, max_tokens=3000, max_input_chars=10000
        )

    def diagnose_writing_block(self, text: str) -> str:
        """诊断写作问题和瓶颈"""
        prompt = """
你是一位经验丰富的写作教练。请诊断这篇作品可能存在的写作问题：

1. **结构问题**：段落之间是否有断裂？逻辑是否通顺？
2. **语言问题**：是否有冗余、重复、空洞的表达？
3. **节奏问题**：长句短句的搭配是否合理？
4. **视角问题**：叙述视角是否稳定？
5. **情感问题**：情感表达是否过度或不足？
6. **常见病句**：是否有明显的语法或用词问题？

对每个问题，引用原文中的具体例子，并给出修改建议。

最后，总结这篇作品最大的2-3个改进方向，按优先级排序。

语气要鼓励但诚实，像一个认真的写作伙伴在帮你改稿。
"""
        return self._ask(
            prompt, text, temperature=0.6, max_tokens=3000, max_input_chars=15000
        )

    def generate_inspiration(self, works_sample: str) -> str:
        """基于现有作品生成写作灵感"""
        prompt = """
读完这位作者的所有作品后，请生成5个新的写作灵感。

要求：
1. 基于作者已有的风格和偏好，但探索新的方向
2. 每个灵感包含：
   - 一个具体的开头场景或意象（100字以内）
   - 一个可能的发展方向
   - 为什么这个灵感适合这位作者
3. 灵感之间应该有差异性（不同的主题、情绪、场景）

用激发创作欲望的语气，像在和作者聊天时突然想到的点子。

格式：
**灵感一：[简短标题]**
开头：[具体场景]
方向：[可能的发展]
原因：[为什么适合你]

（以此类推）
"""
        return self._ask(
            prompt,
            works_sample,
            temperature=0.9,
            max_tokens=3000,
            max_input_chars=10000,
        )

    def answer_custom_question(self, question: str, context: str) -> str:
        """回答关于作品的自定义问题"""
        prompt = f"""有人问了你一个问题，请基于提供的作品内容来回答。

问题：{question}

请：
1. 直接回答问题
2. 引用作品中的具体例子来支持你的观点
3. 如果问题超出作品内容的范围，诚实说明并给出你基于已有信息的推测

用自然的语气，像在和提问者对话。
"""
        return self._ask(
            prompt, context, temperature=0.7, max_tokens=2000, max_input_chars=12000
        )

    def generate_style_radar(self, works_sample: str) -> dict:
        """生成风格雷达图数据"""
        prompt = """
请分析这位作者的写作风格，返回以下6个维度的评分（1-10分）：

1. 语言精炼度：用词是否精准、简洁
2. 意象丰富度：比喻、象征等修辞的使用
3. 情感深度：情感表达的层次和细腻度
4. 叙事技巧：结构、视角、节奏的掌控
5. 创新性：是否有独特的表达方式
6. 可读性：是否容易理解和阅读

返回JSON格式：
{
  "dimensions": ["语言精炼", "意象丰富", "情感深度", "叙事技巧", "创新性", "可读性"],
  "scores": [8, 7, 9, 6, 7, 8],
  "summary": "一句话总结风格特点"
}
"""
        result = self._ask_for_json(
            prompt, works_sample, temperature=0.5, max_tokens=800, max_input_chars=8000
        )
        if result:
            return result
        return {
            "dimensions": [
                "语言精炼",
                "意象丰富",
                "情感深度",
                "叙事技巧",
                "创新性",
                "可读性",
            ],
            "scores": [5, 5, 5, 5, 5, 5],
            "summary": "分析中...",
        }

    def analyze_emotion_curve(self, works_sample: str) -> dict:
        """分析情感曲线"""
        prompt = """
请分析这段文字的情感起伏，将其分成5-10个段落（按内容自然分段），为每个段落标注情感强度（-5到+5，负数为消极，正数为积极）。

返回JSON格式：
{
  "segments": [
    {"index": 1, "label": "开头描述", "score": 2, "keyword": "平静"},
    {"index": 2, "label": "冲突出现", "score": -3, "keyword": "焦虑"},
    ...
  ],
  "overall_trend": "从平静到激烈再到释然",
  "peak_moment": "描述情感最高/最低点的内容"
}
"""
        result = self._ask_for_json(
            prompt, works_sample, temperature=0.5, max_tokens=1000, max_input_chars=8000
        )
        if result:
            return result
        return {"segments": [], "overall_trend": "分析中...", "peak_moment": ""}

    def generate_dna_report(self, dna: dict) -> str:
        """基于已有的 DNA 数据，生成一段优雅的作家小传式报告（~200字）。"""
        imagery = dna.get("imagery", {}).get("value", [])
        if isinstance(imagery, str):
            imagery = [imagery]
        voice = dna.get("voice", {}).get("value", "") or dna.get("voice", "") or ""
        rhythm = dna.get("rhythm", {}).get("value", "") or dna.get("rhythm", "") or ""
        season = dna.get("season", {}).get("value", "") or dna.get("season", "") or ""
        colors = dna.get("colors", {}).get("value", [])
        if isinstance(colors, str):
            colors = [colors]

        prompt = f"""请根据以下文学基因数据，以文学评论家的视角，为这位作者写一段**作家小传式**的评述（约150-200字）。

要求：
- 语言要优雅、有文学性，像在文学沙龙里介绍一位作者
- 融合意象、叙事声音、句式节奏、季节偏好等特征
- 结尾点到为止，留有余韵
- 不要使用 JSON，直接返回文字

文学基因摘要：
- 常用意象：{", ".join(imagery[:5]) if imagery else "未提取"}
- 叙事声音：{voice}
- 句式节奏：{rhythm}
- 季节偏好：{season}
- 常用色调：{", ".join(colors[:3]) if colors else "未提取"}
"""
        return self._ask(prompt, "", temperature=0.7, max_tokens=500)

    def generate_dna_suggestions(self, dna: dict) -> list:
        """基于 DNA 生成 2-3 条具体的写作方向建议。"""
        imagery = dna.get("imagery", {}).get("value", [])
        if isinstance(imagery, str):
            imagery = [imagery]
        voice = dna.get("voice", {}).get("value", "") or dna.get("voice", "") or ""
        rhythm = dna.get("rhythm", {}).get("value", "") or dna.get("rhythm", "") or ""
        colors = dna.get("colors", {}).get("value", [])
        if isinstance(colors, str):
            colors = [colors]

        prompt = f"""基于以下文学基因，为这位作者提供 **3 条具体、可操作的写作建议**。

要求：
- 每条建议要具体（指出方向，不只是笼统的"多练习"）
- 结合作者已有的优势（如擅长意象、抒情等）提出
- 指出可以尝试突破的方向（如叙事结构、人物塑造等）
- 避免空洞的鼓励，给出可执行的建议
- 直接返回一个 JSON 数组，如：["建议1", "建议2", "建议3"]
- 每条建议 20-50 字，不要加编号或序号

文学基因摘要：
- 常用意象：{", ".join(imagery[:5]) if imagery else "未提取"}
- 叙事声音：{voice}
- 句式节奏：{rhythm}
- 常用色调：{", ".join(colors[:3]) if colors else "未提取"}
"""
        result = self._ask_for_json(prompt, "", temperature=0.7, max_tokens=500)

        if isinstance(result, list) and result:
            return result

        if isinstance(result, dict):
            for key in ["suggestions", "advice", "tips", "items", "data"]:
                val = result.get(key)
                if isinstance(val, list) and val:
                    return val

        logger.warning(f"JSON 解析失败，尝试从原始回复中提取建议: {str(result)[:200]}")

        raw = self._ask(prompt, "", temperature=0.7, max_tokens=500)
        suggestions = self._extract_suggestions_from_text(raw)
        if suggestions:
            return suggestions
        return ["建议生成失败"]

    def _extract_suggestions_from_text(self, text: str) -> list:
        """从纯文本回复中提取建议行。"""
        if not text or not text.strip():
            return []
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        suggestions = []
        for line in lines:
            clean = line.strip("-.、0123456789.）) ").strip()
            if len(clean) >= 8:
                suggestions.append(clean)
            if len(suggestions) >= 3:
                break
        return suggestions[:3]
