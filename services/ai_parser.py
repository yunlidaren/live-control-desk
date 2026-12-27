"""轻量级 Google Gemini 官方 REST API 解析服务 (`services/ai_parser.py`)。

设计原则：
- 仅使用 `requests` 发起标准 HTTPS 请求，零 gRPC / Protobuf 重型依赖，100% 避免 Windows 10 PyInstaller 打包后动态库缺失崩溃。
- 统一接口地址：`https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}`
- 完整支持自定义本地 HTTP/SOCKS 代理（留空则自动走系统环境变量代理或直连）。
- 针对排班表纵向合并单元格、`24:00` 时间边界、微信多段零散聊天记录提供严格的 JSON Schema 约束与代码层二次防呆清洗。
"""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any
from urllib.parse import quote

import requests

from core.config_manager import DEFAULT_GEMINI_MODEL
from core.time_utils import normalize_start_end

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

SCHEDULE_SYSTEM_PROMPT = """你是一名专业的电商直播中控排班表 OCR 与结构化提取助手。
请仔细识别用户上传的直播排班表截图，并严格输出符合 Schema 的 JSON 数据。

必须遵守以下表格特征与提取规则：
1. 【纵向合并单元格向下继承补齐（极其重要）】：
   - 排班表左侧的“直播间名称”（例如：直播间1、直播间2…直播间7、出差1 等）以及中间的“品牌/商家名称”经常是纵向合并单元格（即同一个直播间或同一个品牌跨越多行时间段/主播）。
   - 你必须按视觉行顺序从上到下逐行继承补齐 `room_name` 和 `brand_name`，任何一行都绝对不允许把 `room_name` 或 `brand_name` 留空！
2. 【时间段拆分与 24:00 兼容】：
   - 将表格中的时间段（例如 `10:00-14:00`、`22:00-24:00`、`08:00~12:00`、`19:00-23:59`）准确拆分为 `start_time` 和 `end_time` 两个字段，统一使用 `HH:MM` 格式（允许保留 `24:00` 或 `23:59`）。
3. 【字段提取要求】：
   - 提取每一条有效排班行的 `room_name`（直播间）、`brand_name`（品牌/商家名）、`start_time`（开始时间）、`end_time`（结束时间）、`anchor_name`（主播姓名；若一格有多位主播用 `/` 连接，若无主播则填 `""`）。
   - 忽略纯表头行、日期标题行、空白备注行或休息占位行（如“休息/停播/空置”）。
   - 严禁凭空编造截图中不存在的场次。"""

WECHAT_CHAT_SYSTEM_PROMPT = """你是一名专业的电商直播中控微信对接群信息结构化拆解助手。
用户会粘贴甲方/运营在微信群发来的多段乱序文字（可能混杂商品链接序号、长串数字商品ID、秒杀价与库存限购、福袋奖品口令时长、以及口播话术或临时叮嘱）。

请将原文严格拆解为以下 JSON 结构（包含 `links`、`lucky_bag`、`live_script` 三个顶层键）：
1. `links`：数组，每个元素包含：
   - `seq`：整数序号（若原文有“1号链接/一号品/#3”则提取对应数字；若原文未标序号则按出现顺序从 1 递增编号）
   - `name`：商品名称
   - `product_id`：纯数字商品 ID 或原始商品编码/短链标识（原文未提供则填 `""`）
   - `flash_rule`：秒杀价/日常价对比、开价时间点、库存数量、限购说明或赠品机制（原文未提供则填 `""`）
2. `lucky_bag`：对象，包含：
   - `prize`：福袋奖品名称
   - `condition`：口令内容或参与条件（如“关注+发口令：新年大吉”）
   - `duration`：福袋倒计时/发放时长（如“10分钟”）
   - `count`：发放份数、轮次或补充备注（如“3个/共2轮”）
3. `live_script`：字符串，提取出的直播口播话术、卖点强调、违禁词提醒或甲方临时叮嘱正文（保留清晰分段）。

【铁律】：原文未提及的字段必须返回空数组 `[]` 或空字符串 `""`，严禁猜测、补全或编造任何数据！"""

SCHEDULE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "schedules": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "room_name": {"type": "STRING"},
                    "brand_name": {"type": "STRING"},
                    "start_time": {"type": "STRING"},
                    "end_time": {"type": "STRING"},
                    "anchor_name": {"type": "STRING"},
                },
                "required": ["room_name", "brand_name", "start_time", "end_time", "anchor_name"],
            },
        }
    },
    "required": ["schedules"],
}

WECHAT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "links": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "seq": {"type": "INTEGER"},
                    "name": {"type": "STRING"},
                    "product_id": {"type": "STRING"},
                    "flash_rule": {"type": "STRING"},
                },
                "required": ["seq", "name", "product_id", "flash_rule"],
            },
        },
        "lucky_bag": {
            "type": "OBJECT",
            "properties": {
                "prize": {"type": "STRING"},
                "condition": {"type": "STRING"},
                "duration": {"type": "STRING"},
                "count": {"type": "STRING"},
            },
            "required": ["prize", "condition", "duration", "count"],
        },
        "live_script": {"type": "STRING"},
    },
    "required": ["links", "lucky_bag", "live_script"],
}


class AIParserError(RuntimeError):
    """可读性友好的 AI 接口调用或解析异常，直接用于界面弹窗提示。"""


def _build_proxies(proxy_url: str | None) -> dict[str, str] | None:
    """构造 requests 代理字典；留空时返回 None 以沿用系统环境变量代理或直连。"""
    cleaned = (proxy_url or "").strip()
    if not cleaned:
        return None
    if "://" not in cleaned:
        cleaned = f"http://{cleaned}"
    return {"http": cleaned, "https": cleaned}


def _strip_json_fences(raw_text: str) -> str:
    """剥离偶发包裹在 JSON 外层的 ```json ... ``` Markdown 代码块。"""
    text = (raw_text or "").strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return text


def _extract_candidate_text(resp_data: dict[str, Any]) -> str:
    """从 Gemini REST 返回包中安全提取文本内容。"""
    candidates = resp_data.get("candidates")
    if not candidates or not isinstance(candidates, list):
        prompt_feedback = resp_data.get("promptFeedback") or {}
        block_reason = prompt_feedback.get("blockReason")
        if block_reason:
            raise AIParserError(f"请求内容被安全策略拦截（原因: {block_reason}）。")
        raise AIParserError("Gemini 接口未返回有效候选结果（candidates 为空）。")

    first = candidates[0] or {}
    finish_reason = first.get("finishReason", "")
    content = first.get("content") or {}
    parts = content.get("parts") or []
    texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and "text" in p]
    joined = "".join(texts).strip()
    if not joined:
        raise AIParserError(f"Gemini 返回文本为空（finishReason={finish_reason or '未知'}）。")
    return joined


def _post_generate_content(
    *,
    api_key: str,
    model_name: str,
    payload: dict[str, Any],
    proxy_url: str | None = None,
    timeout: tuple[float, float] = (12.0, 75.0),
) -> tuple[dict[str, Any], int]:
    """统一调用 Gemini REST `generateContent` 接口并将网络/HTTP 错误转换为清晰的中文诊断。"""
    key = (api_key or "").strip()
    if not key:
        raise AIParserError("尚未配置 Gemini API Key！\n请先点击顶部【⚙️ 设置】填入 API Key（未配置时仍可正常使用全部手动功能）。")

    model = (model_name or "").strip() or DEFAULT_GEMINI_MODEL
    if model.startswith("models/"):
        model = model[len("models/") :]

    url = f"{GEMINI_API_BASE}/{quote(model, safe='.-_')}:generateContent?key={quote(key, safe='')}"
    proxies = _build_proxies(proxy_url)

    t0 = time.perf_counter()
    try:
        response = requests.post(
            url,
            headers={"Content-Type": "application/json"},
            json=payload,
            proxies=proxies,
            timeout=timeout,
        )
    except requests.exceptions.ProxyError as exc:
        raise AIParserError(
            f"代理服务器连接失败（当前代理：{proxy_url or '系统代理'}）。\n"
            f"请检查 Clash / v2rayN 等代理软件是否已启动、端口是否正确。\n底层详情：{exc}"
        ) from exc
    except (requests.exceptions.ConnectTimeout, requests.exceptions.ReadTimeout) as exc:
        proxy_tip = (
            f"当前代理 {proxy_url} 响应超时，请检查代理节点是否可用。"
            if (proxy_url or "").strip()
            else "当前未填写代理地址，国内网络直连 Google 接口通常受阻，请在【⚙️ 设置】中配置本地代理（如 http://127.0.0.1:7890）。"
        )
        raise AIParserError(f"连接 Gemini API 超时！\n{proxy_tip}") from exc
    except requests.exceptions.SSLError as exc:
        raise AIParserError(
            f"SSL/TLS 握手失败，通常是代理软件开启了异常证书劫持或节点不通。\n请切换代理节点后重试。\n底层详情：{exc}"
        ) from exc
    except requests.exceptions.ConnectionError as exc:
        raise AIParserError(
            "网络连接失败，无法访问 generativelanguage.googleapis.com。\n"
            "请检查电脑网络是否正常，或在【⚙️ 设置】中填写可用的网络代理地址。"
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise AIParserError(f"HTTP 请求异常：{exc}") from exc

    latency_ms = int((time.perf_counter() - t0) * 1000)

    if response.status_code != 200:
        err_msg = ""
        try:
            err_json = response.json()
            err_obj = err_json.get("error") or {}
            err_msg = str(err_obj.get("message") or "")
        except Exception:
            err_msg = response.text[:300]

        code = response.status_code
        if code in (400, 401, 403):
            if "API_KEY" in err_msg.upper() or "API KEY" in err_msg.upper() or code in (401, 403):
                raise AIParserError(
                    f"API Key 无效或无访问权限（HTTP {code}）。\n请检查【⚙️ 设置】中的 Gemini API Key 是否复制完整、有无多余空格。\n接口反馈：{err_msg}"
                )
            raise AIParserError(f"请求参数被拒绝（HTTP {code}）：{err_msg}")
        if code == 404:
            raise AIParserError(
                f"找不到指定的模型 `{model}`（HTTP 404）。\n请在【⚙️ 设置】中检查模型名称（推荐使用 `gemini-2.5-flash`）。\n接口反馈：{err_msg}"
            )
        if code == 429:
            raise AIParserError(
                f"API 请求过于频繁或当前 Key 配额已达上限（HTTP 429）。\n请稍等片刻后重试，或更换 API Key。\n接口反馈：{err_msg}"
            )
        raise AIParserError(f"Gemini 服务端返回异常（HTTP {code}）：{err_msg or '未知错误'}")

    try:
        return response.json(), latency_ms
    except ValueError as exc:
        raise AIParserError("Gemini 接口返回的不是合法 JSON 响应。") from exc


class GeminiAIParser:
    """封装测试连接、排班表截图识别、微信零散聊天记录结构化解析三大能力。"""

    @staticmethod
    def test_connection(
        api_key: str,
        model_name: str = DEFAULT_GEMINI_MODEL,
        proxy_url: str = "",
    ) -> dict[str, Any]:
        """发送一条极简请求验证 API Key、模型名称与代理网络是否畅通。"""
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": "请仅回复 OK 两个字母，不要输出其他内容。"}],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 16,
            },
        }
        data, latency_ms = _post_generate_content(
            api_key=api_key,
            model_name=model_name,
            payload=payload,
            proxy_url=proxy_url,
            timeout=(10.0, 20.0),
        )
        reply = _extract_candidate_text(data)
        return {
            "ok": True,
            "model": (model_name or DEFAULT_GEMINI_MODEL).strip(),
            "latency_ms": latency_ms,
            "reply": reply[:60],
        }

    @staticmethod
    def parse_schedule_image(
        image_bytes: bytes,
        mime_type: str = "image/png",
        api_key: str = "",
        model_name: str = DEFAULT_GEMINI_MODEL,
        proxy_url: str = "",
    ) -> list[dict[str, Any]]:
        """将排班表截图转为 Base64 调用 Gemini 提取结构化排班列表，并执行合并单元格二次补齐与 24:00 时间清洗。"""
        if not image_bytes:
            raise AIParserError("未读取到有效的排班表图片数据，请重新粘贴截图或选择图片文件。")

        b64_image = base64.b64encode(image_bytes).decode("ascii")
        payload: dict[str, Any] = {
            "systemInstruction": {
                "parts": [{"text": SCHEDULE_SYSTEM_PROMPT}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "inline_data": {
                                "mime_type": mime_type or "image/png",
                                "data": b64_image,
                            }
                        },
                        {
                            "text": (
                                "请识别这张直播排班表截图中的全部有效排班行。"
                                "注意左侧直播间名称和中间品牌名称若有纵向合并单元格，必须逐行向下继承补齐；"
                                "时间段拆分为 start_time 和 end_time。"
                            )
                        },
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": SCHEDULE_RESPONSE_SCHEMA,
            },
        }

        resp_data, _ = _post_generate_content(
            api_key=api_key,
            model_name=model_name,
            payload=payload,
            proxy_url=proxy_url,
            timeout=(15.0, 90.0),
        )
        raw_text = _strip_json_fences(_extract_candidate_text(resp_data))
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise AIParserError(f"AI 返回的排班 JSON 解析失败：{exc}\n原始片段：{raw_text[:200]}") from exc

        if isinstance(parsed, list):
            raw_rows = parsed
        elif isinstance(parsed, dict):
            raw_rows = (
                parsed.get("schedules")
                or parsed.get("rows")
                or parsed.get("items")
                or parsed.get("data")
                or []
            )
        else:
            raw_rows = []

        if not isinstance(raw_rows, list):
            raise AIParserError("AI 返回的排班列表结构异常，未能识别到表格行。")

        return GeminiAIParser.clean_schedule_rows(raw_rows)

    @staticmethod
    def clean_schedule_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """代码层二次防呆：向下补齐漏继承的直播间/品牌合并单元格，并安全标准化 24:00 / 23:59 时间。"""
        cleaned: list[dict[str, Any]] = []
        last_room = ""
        last_brand_in_room: dict[str, str] = {}

        skip_keywords = {"休息", "停播", "空置", "暂无", "/"}

        for item in raw_rows:
            if not isinstance(item, dict):
                continue

            room = str(item.get("room_name", "") or "").strip()
            brand = str(item.get("brand_name", "") or "").strip()
            start_raw = str(item.get("start_time", "") or item.get("time", "") or "").strip()
            end_raw = str(item.get("end_time", "") or "").strip()
            anchor = str(item.get("anchor_name", "") or "").strip()

            # 向下继承纵向合并的直播间名称
            if room:
                last_room = room
            elif last_room:
                room = last_room

            # 若同一直播间下的子行漏填了合并的品牌单元格，则向下继承该直播间上一行品牌
            if brand:
                if room:
                    last_brand_in_room[room] = brand
            elif room and room in last_brand_in_room:
                brand = last_brand_in_room[room]

            if not room and not brand and not start_raw:
                continue
            if brand in skip_keywords and not anchor:
                continue

            start_time, end_time = normalize_start_end(start_raw, end_raw)
            cleaned.append(
                {
                    "room_name": room or "直播间1",
                    "brand_name": brand or "待确认品牌",
                    "start_time": start_time,
                    "end_time": end_time,
                    "anchor_name": "" if anchor in {"-", "无", "None", "null"} else anchor,
                    "is_mine": True,
                    "in_group": False,
                }
            )

        return cleaned

    @staticmethod
    def parse_wechat_chat(
        chat_text: str,
        api_key: str = "",
        model_name: str = DEFAULT_GEMINI_MODEL,
        proxy_url: str = "",
    ) -> dict[str, Any]:
        """调用 Gemini 将甲方微信群零散多段文字拆解为 `links`、`lucky_bag`、`live_script` 标准结构。"""
        text = (chat_text or "").strip()
        if not text:
            raise AIParserError("请先粘贴需要解析的微信聊天记录文本！")

        payload: dict[str, Any] = {
            "systemInstruction": {
                "parts": [{"text": WECHAT_CHAT_SYSTEM_PROMPT}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                "请将下方微信对接群聊天记录拆解为 links、lucky_bag、live_script 三个部分（未提及的字段留空，严禁编造）：\n\n"
                                f"{text}"
                            )
                        }
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": WECHAT_RESPONSE_SCHEMA,
            },
        }

        resp_data, _ = _post_generate_content(
            api_key=api_key,
            model_name=model_name,
            payload=payload,
            proxy_url=proxy_url,
            timeout=(12.0, 60.0),
        )
        raw_text = _strip_json_fences(_extract_candidate_text(resp_data))
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise AIParserError(f"AI 返回的聊天解析 JSON 格式异常：{exc}\n原始片段：{raw_text[:200]}") from exc

        if not isinstance(parsed, dict):
            raise AIParserError("AI 返回结果不是 JSON 对象结构。")

        return GeminiAIParser.clean_wechat_result(parsed)

    @staticmethod
    def clean_wechat_result(parsed: dict[str, Any]) -> dict[str, Any]:
        """标准化清洗 `links`、`lucky_bag`、`live_script`，确保字段齐全、类型严格安全。"""
        raw_links = parsed.get("links")
        links: list[dict[str, Any]] = []
        if isinstance(raw_links, list):
            for idx, item in enumerate(raw_links, start=1):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", "") or "").strip()
                pid = str(item.get("product_id", "") or "").strip()
                rule = str(item.get("flash_rule", "") or "").strip()
                if not (name or pid or rule):
                    continue
                try:
                    seq = int(item.get("seq") or idx)
                except (TypeError, ValueError):
                    seq = idx
                links.append(
                    {
                        "seq": seq,
                        "name": name,
                        "product_id": pid,
                        "flash_rule": rule,
                    }
                )

        raw_bag = parsed.get("lucky_bag")
        bag_dict = raw_bag if isinstance(raw_bag, dict) else {}
        lucky_bag = {
            "prize": str(bag_dict.get("prize", "") or "").strip(),
            "condition": str(bag_dict.get("condition", "") or "").strip(),
            "duration": str(bag_dict.get("duration", "") or "").strip(),
            "count": str(bag_dict.get("count", "") or "").strip(),
        }

        live_script = str(parsed.get("live_script", "") or "").strip()
        return {
            "links": links,
            "lucky_bag": lucky_bag,
            "live_script": live_script,
        }
