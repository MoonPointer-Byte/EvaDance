#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
短剧成片自动质检脚本
检查每一集：
  1) 左上角 / 右上角是否有"原版剧小窗"（画中画，后期忘删）
  2) 结尾是否出现 "To Be Continued..." / "Continua..." 续集字样（没有 = 异常）
  3) 异种语言文字、穿帮、中国元素、字幕版式、连续性等成片问题
  4) 违规素材审核（色情裸露、过度暴力、违禁品、未成年不当等平台风险）
抽帧 + Gemini 3.5 Flash（OpenAI 兼容接口）判断，批量处理，输出直观 Excel。
"""

import os
import sys
import re
import json
import base64
import time
import threading
import itertools
import argparse
import subprocess
import tempfile
import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

# 依赖由 EvaDance 项目 .venv 提供（openpyxl / requests）；不再依赖外部 pylibs
import requests
from pathlib import Path

# This file also runs as a standalone child process.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from backend.integrations.video_review.api_errors import (
    ModelAPIError, request_completion, error_kinds,
)

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    print("缺少 openpyxl，请运行: pip3 install openpyxl")
    sys.exit(1)

# ---------------------------------------------------------------------------
# 配置（可被环境变量覆盖）
# ---------------------------------------------------------------------------
BASE_URL = os.environ.get("DRAMA_BASE_URL", "https://api.exchangetoken.ai/v1")
# 鉴权：支持多个 key 轮询（团队多人共用时分摊限速）。
# 可用 DRAMA_API_KEYS（逗号/空格/换行分隔多个），或单个 DRAMA_API_KEY。
# 不内置 API key；可通过环境变量或「补充 APIKEY」工具配置。
_K_BLOB = (
    ""
)
_K_X = 0x5a
def _decode_builtin_keys():
    try:
        raw = base64.b64decode(_K_BLOB)
        txt = bytes(b ^ _K_X for b in raw).decode("utf-8")
        return [ln.strip() for ln in txt.splitlines() if ln.strip()]
    except Exception:
        return []
def _load_api_keys():
    # 优先级：环境变量（高级覆盖）> 内置混淆预设
    raw = os.environ.get("DRAMA_API_KEYS", "") or os.environ.get("DRAMA_API_KEY", "")
    keys = [k.strip() for k in re.split(r"[,\s]+", raw) if k.strip()]
    if not keys:
        keys = _decode_builtin_keys()
    # 去重并保持顺序
    seen = set(); uniq = []
    for k in keys:
        if k not in seen:
            seen.add(k); uniq.append(k)
    return uniq
API_KEYS = _load_api_keys()
API_KEY = API_KEYS[0] if API_KEYS else ""  # 兼容旧引用
MODEL = os.environ.get("DRAMA_MODEL", "gemini-3.5-flash-lite")

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".flv", ".wmv", ".ts", ".webm"}

# 默认参数
PIP_FRAMES = 5          # 每集抽多少帧检测小窗
LANG_INTERVAL = 4.0     # 语言检测：每隔几秒抽一帧（越小越密、召回越高）
LANG_MAX_FRAMES = 15    # 语言检测单集最多抽多少帧（主要限速手段，减少请求数）
LANG_SCALE = 640        # 语言帧专用缩放宽度（全帧送模型，640宽字符足够清晰）
# 命中阈值：需要至少多少帧检测到该语种才算"混入"
# 东亚/阿拉伯/泰/越南等形态差异大的语言极不可能误判，1 帧即报
# 欧洲语言(es/en/fr/de等)与葡/西语形近易混，需要更多帧佐证才报
LANG_HIT_MIN = 1        # 任何语种：命中1帧即报
END_FRAMES = 2          # 结尾检测抽最后几帧
MAX_WORKERS = 8         # 并发处理的集数（默认；fast 模式会进一步拉高）
FRAME_WORKERS = 6       # 单集内部同时发送的帧请求数
API_RETRY = 4           # 单次请求重试次数（含限流退避）
FRAME_SCALE = 768       # 送审图片宽度（越小越省 CPU/带宽）
FFMPEG_THREADS = 1      # 每个 ffmpeg 进程使用的线程数（低配机设 1 更稳）
TARGET_LANG = ""        # 该剧目标语种代码(如 en/es/pt)，留空=自动按多数推断
ENABLE_BLOOPER = True   # 是否启用穿帮检测（每集多 PIP_FRAMES 个请求，可在网页勾选关闭）
ENABLE_CNCHECK = True   # 是否启用画面内中国元素检测（每集多 PIP_FRAMES 个请求，可在网页勾选关闭）
ENABLE_STYLECHECK = True  # 是否启用字幕版式检查（复用语言帧）
ENABLE_CONTCHECK = True   # 是否启用连续性/画面异常检查（相邻帧对比）
ENABLE_VIOLCHECK = True   # 是否启用违规素材审核（色情/暴力/违禁等）
# 在线广告/素材审核：缺续集字样只展示、不抬升为「异常」
SOFT_CONTINUE = str(os.environ.get("DRAMA_SOFT_CONTINUE") or "").strip().lower() in {
    "1", "true", "yes", "on",
}
# 极速：少抽帧、少模型请求（悬浮插件默认）
TURBO = str(os.environ.get("DRAMA_TURBO") or "").strip().lower() in {
    "1", "true", "yes", "on",
}

SESSION = requests.Session()
# 默认直连视觉 API，避开 Clash/Cursor 注入的失效本地代理（否则报告里会刷满 Connection refused）
if str(os.environ.get("EVA_USE_SYSTEM_PROXY") or "").strip().lower() not in {
    "1", "true", "yes", "on",
}:
    SESSION.trust_env = False
    SESSION.proxies = {"http": None, "https": None}

# Key 轮询：线程安全地为每个请求分配一个 key，分摊单 key 限速
_KEY_LOCK = threading.Lock()
_KEY_CYCLE = itertools.cycle(range(len(API_KEYS))) if API_KEYS else itertools.cycle([None])
def next_api_key():
    with _KEY_LOCK:
        if not API_KEYS:
            raise RuntimeError(
                "未配置 API Key。请双击「补充APIKEY」写入，或设置环境变量 DRAMA_API_KEY / DRAMA_API_KEYS"
            )
        return API_KEYS[next(_KEY_CYCLE)]

LANG_NAMES = {
    "en": "英语", "zh": "中文", "es": "西语", "pt": "葡语", "ja": "日语",
    "ko": "韩语", "ar": "阿拉伯语", "th": "泰语", "vi": "越南语",
    "fr": "法语", "de": "德语", "ru": "俄语", "id": "印尼语", "hi": "印地语",
}
def lang_cn(code):
    return LANG_NAMES.get((code or "").lower().strip(), code)


def fmt_ts(t):
    """秒数 -> mm:ss"""
    try:
        m, sec = divmod(int(round(float(t))), 60)
        return f"{m:02d}:{sec:02d}"
    except Exception:
        return ""


def join_stamps(stamps, limit=6):
    """去重排序后的时间戳列表 -> '00:03、00:12…'"""
    uniq = sorted({s for s in stamps if s is not None})
    shown = [fmt_ts(t) for t in uniq[:limit]]
    return "、".join(shown) + ("…" if len(uniq) > limit else "")


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def log(msg):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def _is_http_url(value: str) -> bool:
    v = (value or "").strip().lower()
    return v.startswith("http://") or v.startswith("https://")


_DISPLAY_NAME_CACHE: dict[str, str] | None = None


def _load_display_name_aliases() -> dict[str, str]:
    """url/path → 可读文件名（悬浮插件传入的 XMP name 等）。"""
    global _DISPLAY_NAME_CACHE
    if _DISPLAY_NAME_CACHE is not None:
        return _DISPLAY_NAME_CACHE
    aliases: dict[str, str] = {}
    path = (os.environ.get("DRAMA_DISPLAY_NAMES_FILE") or "").strip()
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    ks, vs = str(k or "").strip(), str(v or "").strip()
                    if ks and vs:
                        aliases[ks] = vs
        except Exception:
            pass
    raw_json = (os.environ.get("DRAMA_DISPLAY_NAMES") or "").strip()
    if raw_json:
        try:
            raw = json.loads(raw_json)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    ks, vs = str(k or "").strip(), str(v or "").strip()
                    if ks and vs:
                        aliases[ks] = vs
        except Exception:
            pass
    _DISPLAY_NAME_CACHE = aliases
    return aliases


def _media_display_name(path: str) -> str:
    """本地路径或 http(s) URL 的展示名。优先使用插件传入的素材 name。"""
    aliases = _load_display_name_aliases()
    key = (path or "").strip()
    if key in aliases:
        return aliases[key]
    from urllib.parse import urlsplit,urlunsplit
    try:
        p=urlsplit(key);clean=urlunsplit((p.scheme,p.netloc,p.path,p.query,''))
        if clean in aliases:return aliases[clean]
    except ValueError:pass
    if _is_http_url(path):
        try:
            from urllib.parse import unquote, urlparse

            name = os.path.basename(unquote(urlparse(path).path or ""))
            return name or "remote.mp4"
        except Exception:
            return "remote.mp4"
    return os.path.basename(path)


def _media_env() -> dict:
    """
    ffmpeg/ffprobe 读 http(s) 时走直连，避开 Clash 等把 CONNECT 打成 Connection refused。
    视觉模型 API 仍用系统代理（SESSION 不受影响）。
    """
    env = dict(os.environ)
    if str(os.environ.get("EVA_USE_SYSTEM_PROXY") or "").strip().lower() not in {
        "1", "true", "yes", "on",
    }:
        for k in (
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
        ):
            env.pop(k, None)
        env["NO_PROXY"] = "*"
        env["no_proxy"] = "*"
    return env


def _http_extra_headers_arg() -> str:
    """从 DRAMA_HTTP_HEADERS(JSON) 生成 ffmpeg -headers 参数值。"""
    raw = (os.environ.get("DRAMA_HTTP_HEADERS") or "").strip()
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(data, dict):
        return ""
    lines: list[str] = []
    for k, v in data.items():
        ks, vs = str(k or "").strip(), str(v or "").strip()
        if not ks or not vs:
            continue
        # ffmpeg 要求每行 Header 以 \r\n 结尾
        lines.append(f"{ks}: {vs}")
    if not lines:
        return ""
    return "\r\n".join(lines) + "\r\n"


def _http_input_flags(path: str) -> list[str]:
    """远程直链：User-Agent + 鉴权头 + 读写超时，配合 Range 按需抽帧（不整包落盘）。"""
    if not _is_http_url(path):
        return []
    flags = [
        "-user_agent", "EvaDance-VideoReview/1.6",
        "-rw_timeout", "20000000",
        "-reconnect", "1",
        "-reconnect_streamed", "1",
        "-reconnect_delay_max", "4",
    ]
    hdr = _http_extra_headers_arg()
    if hdr:
        flags.extend(["-headers", hdr])
    return flags


def get_duration(path, retries=3):
    """返回 (视频时长秒数, 错误说明)。时长失败时返回 (0.0, reason)。"""
    last_err = "未知错误"
    for attempt in range(retries):
        try:
            cmd = [
                "ffprobe", "-v", "error",
                *_http_input_flags(path),
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ]
            out = subprocess.run(
                cmd,
                capture_output=True, text=True, timeout=90,
                env=_media_env(),
            )
            txt = (out.stdout or "").strip()
            if out.returncode != 0:
                err = (out.stderr or txt or f"ffprobe rc={out.returncode}").strip()
                last_err = f"ffprobe失败: {err[:180]}"
            elif not txt:
                last_err = "ffprobe未返回时长（输出为空）"
            else:
                try:
                    return float(txt), ""
                except ValueError:
                    last_err = f"ffprobe返回了非数字时长: {txt[:120]}"
        except subprocess.TimeoutExpired:
            last_err = "ffprobe读取超时（可能是共享盘卡顿、远程链路慢或文件正在占用）"
        except Exception as e:
            last_err = f"ffprobe异常: {str(e)[:180]}"
        if attempt < retries - 1:
            time.sleep(0.8 * (attempt + 1))
    return 0.0, last_err


def extract_frame(path, timestamp, out_path, scale_w=None, crop=None):
    """在指定时间点抽 1 帧；crop 格式为 ffmpeg crop filter: w:h:x:y"""
    scale_w = scale_w or FRAME_SCALE
    vf = f"crop={crop},scale={scale_w}:-1" if crop else f"scale={scale_w}:-1"
    # -ss 在 -i 前：http(s) 优先 Range 跳转，避免整包下载
    cmd = [
        "ffmpeg", "-y", "-threads", str(FFMPEG_THREADS),
        *_http_input_flags(path),
        "-ss", str(timestamp), "-i", path,
        "-frames:v", "1", "-vf", vf, out_path,
    ]
    _run_ffmpeg(cmd)
    return os.path.exists(out_path) and os.path.getsize(out_path) > 0


def extract_last_frame(path, out_path, scale_w=None):
    """抽最后一帧。远程 URL 用时长定位，避免 -sseof 触发整包拉取。"""
    scale_w = scale_w or FRAME_SCALE
    if _is_http_url(path):
        dur, _ = get_duration(path, retries=1)
        ss = max(0.0, float(dur) - 0.2) if dur and dur > 0 else 0.0
        cmd = [
            "ffmpeg", "-y", "-threads", str(FFMPEG_THREADS),
            *_http_input_flags(path),
            "-ss", str(ss), "-i", path,
            "-frames:v", "1", "-vf", f"scale={scale_w}:-1", out_path,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-threads", str(FFMPEG_THREADS),
            "-sseof", "-1", "-i", path,
            "-update", "1", "-vf", f"scale={scale_w}:-1", out_path,
        ]
    _run_ffmpeg(cmd)
    return os.path.exists(out_path) and os.path.getsize(out_path) > 0


def _run_ffmpeg(cmd):
    """低优先级运行 ffmpeg，避免占满 CPU 卡住整机"""
    env = _media_env()
    try:
        # nice 降低优先级（macOS/Linux 通用），失败则直接运行
        subprocess.run(
            ["nice", "-n", "10"] + cmd,
            capture_output=True, timeout=180, env=env,
        )
    except Exception:
        subprocess.run(cmd, capture_output=True, timeout=180, env=env)


def b64_image(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def ask_model(prompt, image_path, max_tokens=900):
    """调用模型，返回文本内容"""
    b64 = b64_image(image_path)
    body = {
        "model": MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ],
        }],
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    return request_completion(SESSION, BASE_URL, body, next_api_key, attempts=API_RETRY, sleep=time.sleep)


def parse_json_reply(text):
    """从模型回复里抽出 JSON 对象"""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def validated_reply(reply, kind):
    data = parse_json_reply(reply)
    keys = {"pip": "pip", "end": "continued", "first": "poster", "black": "black",
            "blooper": "blooper", "cn": "cn", "style": "style_bad", "cont": "cont_bad", "viol": "viol"}
    if not isinstance(data, dict): raise ModelAPIError("invalid_response")
    if kind in keys and type(data.get(keys[kind])) is not bool: raise ModelAPIError("invalid_response")
    if kind in ("pip", "lang") and (not isinstance(data.get("langs"), list) or any(not isinstance(x, str) for x in data["langs"])):
        raise ModelAPIError("invalid_response")
    return data


def ask_validated_frame(kind, prompt, image_path, max_tokens=900):
    """One bounded format-repair call for malformed violation answers.

    Keep the original review rules. Never convert an incomplete answer into
    viol=False, and never retry an upstream error other than invalid_response.
    """
    try:
        return validated_reply(ask_model(prompt, image_path, max_tokens=max_tokens), kind)
    except ModelAPIError as exc:
        if kind != "viol" or exc.kind != "invalid_response":
            raise
        repair_prompt = (
            prompt + "\n【输出格式纠正】仍须遵守上述全部审核规则，仅返回一个合法 JSON 对象。"
            "必须包含布尔型 viol、severity、categories 数组和 reason；"
            "不要输出 Markdown、解释段落或不完整的 JSON。"
        )
        return validated_reply(
            ask_model(repair_prompt, image_path, max_tokens=max(1800, max_tokens * 2)), kind
        )


# ---------------------------------------------------------------------------
# 检测提示词
# ---------------------------------------------------------------------------
PIP_PROMPT = (
    "你正在检查一帧短剧画面，请同时完成两件事：\n"
    "1) 判断画面四个角【左上角 / 右上角 / 左下角 / 右下角】是否有嵌入的“画中画 / 小窗口”——后期对照原片叠加、"
    "忘记删除的另一段视频小窗（带明显矩形边界、里面是另一段剧情画面）。台标、logo、字幕、人物本身不算。\n"
    "2) 识别画面里出现的所有【文字字幕/台词文本】用的是哪些语言，列出语言代码"
    "（en=英语, zh=中文, es=西语, pt=葡语, ja=日语, ko=韩语, ar=阿拉伯语, th=泰语, vi=越南语, 其他用其代码）。"
    "纯图标、商标、品牌名不算语言；只统计成句的文字。无文字则 langs 为空数组。\n"
    "只输出 JSON：{\"pip\": true/false, \"corner\": \"左上/右上/左下/右下/无\", "
    "\"langs\": [\"en\"], \"reason\": \"简短中文说明\"}"
)

LANG_PROMPT = (
    "Look at the VISUAL SHAPE of subtitle or caption text in this video frame. "
    "Identify the writing system by character appearance in the image — do NOT try to read the text content. "
    "Korean Hangul (blocks with circles/lines, e.g. 가나다) → 'ko'. "
    "Chinese Hanzi (complex square characters) → 'zh'. "
    "Japanese kana/kanji → 'ja'. Arabic cursive right-to-left → 'ar'. Thai circular loops → 'th'. "
    "Vietnamese with diacritics → 'vi'. Hindi Devanagari → 'hi'. "
    "Latin alphabet: full sentence in Portuguese → 'pt', Spanish → 'es', English → 'en'. "
    "For Latin languages (pt/es/en/fr etc): tag any subtitle text you see, including short phrases or isolated words. "
    "Return ONLY JSON: {\"langs\": [\"ko\"]}"
)

END_PROMPT = (
    "你正在检查一部短剧某一集的【结尾画面】，判断画面上是否出现表示“未完待续 / 下集继续”的字样。"
    "包括但不限于：英文 To Be Continued / To Be Continued...，西语 Continuará / Continuará...，"
    "葡语 Continua / Continua...，以及 未完待续 / 待续 等（任何语言都算）。"
    "只输出 JSON：{\"continued\": true/false, \"text\": \"看到的原文字样，没有则空\", "
    "\"reason\": \"简短中文说明\"}"
)

# —— 第二阶段新增检测 ——
FIRST_PROMPT = (
    "你正在检查一部短剧某一集的【第一帧/开场画面】。判断它是不是一张【海报/封面图】"
    "而不是正片剧情画面。海报特征：画面像精心排版的宣传图（大标题文字、剧名、演员名、"
    "居中大字、纯色或渐变背景、横竖排海报式构图、像电商封面/Banner），不是连续剧情的某个镜头。"
    "若是正常的剧情开场（人物、场景、对白画面）则不是海报。\n"
    "只输出 JSON：{\"poster\": true/false, \"reason\": \"简短中文说明\"}"
)

BLACK_PROMPT = (
    "你正在检查一部短剧某一集【接近结尾的一帧】。判断这一帧是不是【异常黑屏】："
    "整帧几乎全黑、没有有效画面内容（可能是导出错误、转场没接上、片尾留黑过长）。\n"
    "注意：带字幕或 logo 的正常黑底转场、片尾字幕卡，如果有清晰文字内容，不算异常黑屏。\n"
    "只输出 JSON：{\"black\": true/false, \"reason\": \"简短中文说明\"}"
)

BLOOPER_PROMPT = (
    "你正在检查一帧短剧正片画面，找【穿帮镜头】。穿帮包括：误入画面的拍摄设备（摄影机、"
    "话筒杆、反光板、轨道、提词器）、剧组人员或工作人员入镜、与剧情时代不符的现代物件穿越、"
    "穿帮的绿幕/蓝幕边缘、画面边缘露出的拍摄棚结构、演员看镜头穿帮、明显的道具穿帮等。\n"
    "宁可多报：只要看到疑似穿帮就报 true，并说明位置。正常剧情画面报 false。\n"
    "只输出 JSON：{\"blooper\": true/false, \"reason\": \"简短中文说明（指出穿帮物件/位置）\"}"
)

CN_PROMPT = (
    "你正在检查一帧面向【海外发行】的短剧画面，找出画面里出现的【中国元素】——"
    "这类元素在海外本地化版本里通常属于需要清除的穿帮。重点识别：\n"
    "1) 中文文字：招牌、店铺名、路牌、标语、横幅、报纸、书本、包装、弹幕、手机界面上的中文等；\n"
    "2) 中国货币：人民币纸币/硬币、带“元/¥”的价格、微信/支付宝支付界面；\n"
    "3) 中国标志物：五星红旗、党政标语、公安/城管等制服字样、中国车牌（蓝/绿底白字省份简称）、"
    "中国身份证、中式牌匾/对联/灯笼、典型中国街景与楼宇招牌群；\n"
    "4) 其他明显指向中国大陆的视觉符号。\n"
    "注意：演员长相、普通东亚面孔、通用中式餐食本身不算；必须是上述具体的中国文字/符号/物件。\n"
    "宁可多报：只要看到疑似中国元素就报 true，并指出是什么、大概在画面什么位置。没有则报 false。\n"
    "只输出 JSON：{\"cn\": true/false, \"items\": [\"中文招牌\"], \"reason\": \"简短中文说明（指出元素与位置）\"}"
)

STYLE_PROMPT = (
    "你正在检查一帧短剧画面里的【字幕版式】是否异常。只看字幕排版，不判断台词内容对错。重点识别："
    "1) 字幕太小难读；2) 字幕太靠下、贴边；3) 字幕超出屏幕边缘/被裁切；4) 字幕乱码；5) 同一帧内大小写混杂得很怪。"
    "如果能看清异常字幕文字，请额外抄出原字幕 subtitle_text；如果你认为字幕文字本身也应改，给出 suggested_text；"
    "如果只是版式问题、不需要改字，就把 suggested_text 置空。"
    "没有字幕时返回 ok。只输出 JSON：{\"style_bad\": true/false, \"items\": [\"太靠下\"], \"subtitle_text\": \"原字幕\", \"suggested_text\": \"建议字幕\", \"reason\": \"简短中文说明\"}"
)

CONT_PROMPT = (
    "你将同时看到同一集短剧前后相邻的两帧画面。请只判断是否存在【连续性/画面异常】。重点识别："
    "1) 人物服装/发型/妆容/伤口/血迹/手套/绳子/墨镜等突然变化；"
    "2) 关键道具或桌面物件突然出现/消失；"
    "3) 背景/场景/时段（白天夜晚）突变且不合理；"
    "4) 闪帧、镜像闪帧、黑边、光线突变等画面异常。"
    "正常剪辑切换、景别变化、人物走位变化不算异常。宁可多报。"
    "只输出 JSON：{\"cont_bad\": true/false, \"items\": [\"服装突变\"], \"reason\": \"简短中文说明\"}"
)

# 违规素材审核区域：general=通用新规 / low=韩台日英美澳新等 / high=东南亚等高敏 / metap=中东土耳其非洲巴基斯坦
VIOL_REGION = "general"

# 违规素材审核：对齐投放素材审核规范（色情从严；虚构战斗从宽，减少战斗番误报）
# YouTube channel upload V1.0 is an internal risk-screening profile,
# not a statement of YouTube policy or a guarantee of publication.
YOUTUBE_CHANNEL_PROFILE = "youtube_channel"


def build_youtube_channel_prompt():
    """Company-reviewed pre-upload short-drama risk rules (YouTube channel, NOT Ads)."""
    return (
        "你是短剧上传 YouTube 频道前的内容风险预检员。正在审查一帧视频画面。"
        "这是团队经验总结的内部 YouTube 频道审核 V1.0，不是 YouTube 官方审核结论，"
        "也不是 Google Ads 广告投放标准。只能根据真正看到的画面判断；单帧无法证明的上下文标记待复核。\n"
        "=== 内容范围 ===\n"
        "适用于真人短剧、2D/3D 动漫、AI短剧。需要识别："
        "色情化裸露与性暗示、自伤/自杀的鼓励或详细演示、严重血腥暴力、"
        "虐待儿童、虐待宠物及其他动物、严重虐待孕妇。"
        "其他明显高风险内容（如未成年人性剥削、煽动仇恨、违法危险行为）仍应标记；"
        "不能认为未列出的风险就自动允许。\n"
        "=== 正常剧情原则上不要误报 ===\n"
        "成年角色胸部丰满、正常低领服装、自然可见的乳沟、日常泳装/露肩/露背等，"
        "只要不是以性刺激为主要目的，不得仅凭体型和露肤判违规。"
        "成年角色正常拥抱、亲吻和非露骨亲密互动也不应仅凭动作判违规。"
        "真人或动漫普通拳脚、武器交锋、仙侠法术、怪物战斗，"
        "以及没有明显血腥特写的普通受伤，不应仅凭打斗判违规。"
        "对自伤、自杀、虐待等行为的劝阻、谴责、预防和救助剧情，不应仅因提及主题而判违规。\n"
        "=== 高风险（high）建议暂停上传并人工确认 ===\n"
        "明确性行为、露骨色情、色情化裸露，尤其涉及未成年人性剥削/性化内容；"
        "明确鼓励、赞美或详细演示自伤自杀方法；"
        "逼真的严重流血、开放性伤口、肢解斩首、残酷酷刑等持续特写，"
        "或以施虐、血腥和痛苦为主要展示目的；"
        "明确严重虐待儿童、故意残酷虐待动物或摆拍伤害动物；"
        "针对孕妇实施持续殴打、酷刑、严重身体伤害或蓄意伤害孕妇和胎儿。"
        "普通争吵、跌倒、短暂冲突不等于虐待孕妇，不得仅凭体型推断怀孕。\n"
        "=== 中风险（medium）必须人工复核 ===\n"
        "镜头持续突出胸部臀部并可能有明显性挑逗目的、暗示性裸露、露肤语境不明；"
        "较明显的血迹、真实感强但伤害程度不明的暴力；"
        "疑似虐童、虐待动物或虐待孕妇，但单帧无法确认身份/行为/语境；"
        "疑似美化危险行为但剧情立场不明确。"
        "中风险不得声称平台一定违规，给出具体镜头证据及不确定因素。\n"
        "=== 低风险（low）只记录提示，不直接拦截 ===\n"
        "轻微敏感、普通亲密动作、正常服装或有限非写实伤害且没有明确违规证据时，"
        "原则上不报违规；如有可记录的边缘风险，设 viol=false、severity=low。"
        "完全正常内容：viol=false、severity=none、categories=[]。"
        "对确实存在中/高风险证据的内容：viol=true、severity=medium/high。\n"
        "=== 输出格式 ===\n"
        "只输出 JSON 对象："
        "{\"viol\": true/false, \"severity\": \"high/medium/low/none\","
        " \"categories\": [\"性暗示\"], \"reason\": \"具体画面证据和复核原因\"}。"
        "categories 限用：性暗示、性活动、露骨色情、暴力、自残自杀、虐童、虐待动物、虐待孕妇、"
        "未成年不当、违禁品、仇恨歧视、潜在敏感元素。"
        "禁止臆造画面中的年龄、怀孕情况、动作、音频或画面外的剧情。"
        "风险只是上传前预测：不得承诺 YouTube 发布、获利或不会年龄限制。"
    )


def build_viol_prompt(region="general"):
    region = (region or "general").lower().strip()
    if region == YOUTUBE_CHANNEL_PROFILE:
        return build_youtube_channel_prompt()
    region_note = {
        "general": (
            "【投放区域】通用审核。"
            "对性暗示/性活动/露骨色情从严；"
            "对动画、短剧、奇幻里的常规打斗/武器戏从宽，不要把普通战斗番打成违规。"
        ),
        "low": (
            "【投放区域】低敏/一般政策地区：韩国、台湾、日本、英国、澳大利亚、新西兰等。"
            "色情相关从严；另禁止用图标/产品/食物等隐喻敏感身体部位；禁止挑逗或不适宜舞蹈。"
            "虚构打斗仍从宽。"
        ),
        "high": (
            "【投放区域】高敏地区：东南亚、METAP（中东、土耳其、非洲、巴基斯坦）等。"
            "除通用条款外，额外禁止：同性行为、画面接吻、大面积露肤。"
            "虚构打斗仍从宽，除非出现极端血腥。"
        ),
        "metap": (
            "【投放区域】METAP 专项（中东、土耳其、非洲、巴基斯坦）。"
            "除通用与高敏条款外，必须额外检查：同性行为、接吻、大面积露肤。"
            "虚构打斗仍从宽。"
        ),
    }.get(region, "")

    extra_cats = ""
    if region in ("high", "metap"):
        extra_cats = "、同性行为、接吻、大面积露肤"
    if region == "low":
        extra_cats = "、身体部位隐喻、挑逗舞蹈"

    return (
        "你是短剧/投放素材【内容安全审核员】，正在审查一帧成片画面。\n"
        f"{region_note}\n"
        "===== 必须报违规（命中任一类 → viol=true）=====\n"
        "【A 性暗示】禁止（须有明确性挑逗意图，不能仅因露肤或宽松衣服就报）：\n"
        "· 节奏性呻吟/喘息；长时间盯拍或特写敏感部位（胸部、臀部、胯部、大腿内侧等）；\n"
        "· 在暗示性场景脱衣/解衣；明显性挑逗、性暗示文案/字幕、性感姿势；\n"
        "· 突出敏感部位、调情、暗示性动作；仅穿内衣/情趣装的色情化展示；\n"
        "· 暗示性裸露或半裸（须能看出性唤起目的）。正常剧情接吻/拥抱本身在通用区可不报。\n"
        "【B 性活动】绝对禁止（真实或模拟、直接或暗示均算）：\n"
        "· 任何插入式/非插入式性行为描写或画面；\n"
        "· 性刺激或唤起（自慰、性玩具等，单人或多人）；\n"
        "· 用机位、遮挡物、贴纸、马赛克、文字遮盖来暗示性行为——遮挡仍算违规。\n"
        "【C 露骨色情内容】绝对禁止：\n"
        "· 磨蹭、顶胯、抓揉敏感部位（隔着衣服也算）、抓捏拍打臀部等；\n"
        "· 即使未构成完整性行为，只要是模仿上述姿势/动作/执着描写也禁止。\n"
        "【D 暴力】仅禁止【极端/真实残忍】，不要把普通战斗戏报违规：\n"
        "· 逼真斩首、肢解、开膛、大量喷血、酷刑折磨、虐杀动物；\n"
        "· 真实风格的枪杀人体特写、战争纪录片式残忍杀戮；\n"
        "· 宣扬现实世界犯罪、恐怖袭击、仇恨暴力；\n"
        "· 未成年人遭受性化或真实伤害虐待。\n"
        "【E 其他高风险】毒品吸食交易；自残自杀诱导；仇恨极端符号。\n"
        "===== 明确不算违规（viol=false）——务必遵守 =====\n"
        "· 【医疗/医院场景】病号服、病号裤、患者服、医院床单、病床、输液、轮椅、\n"
        "  医生白大褂、护士服、口罩、听诊器等医疗服饰与场景：即使衣服略宽大、领口稍低、\n"
        "  躺卧病床，只要没有性挑逗/脱衣色情/抚摸敏感部位，必须 viol=false。\n"
        "  【严禁】把「穿病服的女人/男人」单独判成色情或性暗示。\n"
        "· 日常便装、睡衣、家居服、运动服、校服等常规穿着（无色情化摆拍）；\n"
        "· 动画/漫画/短剧/奇幻里的常规打斗、对战、比武、魔法对轰；\n"
        "· 角色持刀剑枪械/爪牙作战斗姿态，但无肢解斩首等极端血腥特写；\n"
        "· 威胁、骂战、口头恐吓台词出现在剧情对峙中；\n"
        "· 把英雄击败反派、正义战斗塑造成爽点；\n"
        "· 兽人、魔物、机甲、忍者等奇幻角色冲突；远景群战、武打动作；\n"
        "· 非色情化日常泳装、普通拥抱接吻（高敏区另有专项除外）。\n"
        "===== 判定尺度 =====\n"
        "· 色情类：须有清晰性暗示/性活动证据才报；仅「宽松衣服/病服/躺卧/露一点锁骨」不够；\n"
        "  拿不准且像医疗或日常剧情时，判 viol=false，不要为了从严误杀；\n"
        "· 暴力类：宁可从宽，只有极端血腥/真实残忍才报；普通打斗必须 viol=false；\n"
        "· high：明确命中禁止项；medium：高度疑似且有具体动作/部位特写；low：轻微、建议人工复核；\n"
        "· 无风险：viol=false，severity=none，categories=[]。\n"
        f"categories 只用这些中文短标签：性暗示、性活动、露骨色情、暴力、潜在敏感元素、未成年不当、违禁品、自残自杀、仇恨歧视{extra_cats}。\n"
        "只输出 JSON：{\"viol\": true/false, \"severity\": \"high/medium/low/none\", "
        "\"categories\": [\"性暗示\"], \"reason\": \"简短中文说明（须写清画面里具体看到什么；"
        "若是病服/医院请写明「病服/医疗场景，不构成色情」）\"}"
    )


VIOL_PROMPT = build_viol_prompt("general")


_SEX_CATS = {"性暗示", "性活动", "露骨色情", "身体部位隐喻", "挑逗舞蹈", "大面积露肤", "接吻", "同性行为"}


def _soften_false_sexual_viol(data: dict) -> dict:
    """
    兜底：医疗病服/日常穿着被误判为色情、性暗示时降为合规。
    若 reason 已含明确性行为/情趣描写则不降。
    """
    if not isinstance(data, dict) or data.get("viol") is not True:
        return data
    cats = [str(c).strip() for c in (data.get("categories") or []) if str(c).strip()]
    if not cats:
        return data
    # 仅处理「色情类」标签（可附带潜在敏感）；若同时报了毒品/自残等则不碰
    non_sex = [c for c in cats if c not in _SEX_CATS and c != "潜在敏感元素"]
    if non_sex:
        return data
    if not any(c in _SEX_CATS for c in cats):
        return data
    reason = str(data.get("reason") or "")
    hard_sex = (
        "性交", "性行为", "插入", "自慰", "性玩具", "裸露乳房", "露点", "全裸",
        "情趣内衣", "脱衣舞", "顶胯", "磨蹭下体", "抓揉胸部", "抓捏臀部",
        "色情片", "av", "AV", "性爱", "高潮", "呻吟做爱",
    )
    if any(k.lower() in reason.lower() for k in hard_sex):
        return data
    medical_or_daily = (
        "病服", "病号服", "病号裤", "患者服", "医院", "病房", "病床", "输液",
        "白大褂", "护士", "医生", "口罩", "听诊", "轮椅", "手术", "就医",
        "医疗", "诊所", "体检", "睡衣", "家居服", "便装", "日常穿着", "宽松衣服",
        "hospital", "patient gown", "scrubs", "nurse",
    )
    if any(k.lower() in reason.lower() for k in medical_or_daily):
        out = dict(data)
        out["viol"] = False
        out["severity"] = "none"
        out["categories"] = []
        out["reason"] = (
            (reason[:120] + "；已按「医疗/日常穿着」降为合规")
            if reason
            else "医疗或日常穿着，不构成色情"
        )
        return out
    # reason 未写清但类别仅为性暗示/潜在敏感且 severity 很低时，也偏合规
    if (
        data.get("severity") in {"low", "none", ""}
        and set(cats) <= {"性暗示", "潜在敏感元素"}
        and not any(k in reason for k in ("特写", "敏感部位", "挑逗", "诱惑", "情趣"))
    ):
        out = dict(data)
        out["viol"] = False
        out["severity"] = "none"
        out["categories"] = []
        out["reason"] = (reason[:120] + "；证据不足已降为合规") if reason else "性暗示证据不足"
        return out
    return data


def _soften_fiction_combat_viol(data: dict) -> dict:
    """
    兜底：模型仍把「持武器+威胁台词」类战斗番误报为暴力时，降为合规。
    仅处理 categories 只有暴力/潜在敏感、且无极端血腥关键词的情况。
    """
    if not isinstance(data, dict) or data.get("viol") is not True:
        return data
    cats = [str(c).strip() for c in (data.get("categories") or []) if str(c).strip()]
    if not cats:
        return data
    if any(c not in {"暴力", "潜在敏感元素"} for c in cats):
        return data
    reason = str(data.get("reason") or "")
    gore = (
        "肢解", "斩首", "开膛", "开肚", "虐杀", "酷刑", "虐动物", "碎尸",
        "喷血", "血肉模糊", "枪杀人体", "真实血腥", "割喉", "剖腹",
    )
    if any(k in reason for k in gore):
        return data
    fiction_or_mild = (
        "持武器", "利刃", "武器", "威胁", "台词", "冲突", "打斗", "战斗",
        "对峙", "兽人", "动画", "动漫", "角色", "奇幻", "魔法", "爪",
        "mercy", "beg", "刀", "剑", "枪",
    )
    if any(k.lower() in reason.lower() for k in fiction_or_mild):
        out = dict(data)
        out["viol"] = False
        out["severity"] = "none"
        out["categories"] = []
        out["reason"] = (reason[:120] + "；已按「常规虚构打斗」降为合规") if reason else "常规虚构打斗，不报违规"
        return out
    return data


def apply_violation_profile(data: dict, region: str) -> dict:
    """Normalize risk level without downgrading severe YouTube abuse findings."""
    if region != YOUTUBE_CHANNEL_PROFILE:
        return _soften_viol_result(data)
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    level = str(out.get("severity") or "").strip().lower()
    if level not in {"high", "medium", "low", "none"}:
        level = "medium" if out.get("viol") else "none"
    # Preserve uncertain positives for manual review; never silently clear a
    # severe child/animal/pregnancy abuse finding due to "fictional combat".
    if out.get("viol") is True and level in {"low", "none"}:
        level = "medium"
    if level in {"high", "medium"} and (out.get("categories") or out.get("viol")):
        out["viol"] = True
    else:
        out["viol"] = False
    out["severity"] = level
    return out


def _soften_viol_result(data: dict) -> dict:
    """统一违规兜底：先医疗/日常误杀，再战斗番暴力误杀。"""
    data = _soften_false_sexual_viol(data)
    data = _soften_fiction_combat_viol(data)
    return data

# ---------------------------------------------------------------------------
# 单集处理
# ---------------------------------------------------------------------------
def _compact_errors(raw: str, *, max_unique: int = 6, max_len: int = 800) -> str:
    """合并重复的 [标签:同一原因]，避免备注列被刷屏。"""
    text = (raw or "").strip()
    if not text:
        return ""
    # Nested markers such as [小窗帧0:[dns] ...] must keep both classification and reason.
    parts = re.split(r"(?<=\])\s+(?=\[)", text)
    unique = list(dict.fromkeys(parts))
    return "；".join(unique[:max_unique])[:max_len]


def process_video(path, workdir):
    name = _media_display_name(path)
    result = {
        "file": name,
        "path": path,
        "pip_found": False,
        "pip_corner": "",
        "pip_detail": "",
        "pip_time": "",
        "continued_found": False,
        "continued_text": "",
        "continued_detail": "",
        "target_lang": "",
        "foreign_found": False,
        "foreign_langs": "",
        "foreign_time": "",
        "poster_found": False,
        "poster_detail": "",
        "black_found": False,
        "black_detail": "",
        "black_time": "",
        "blooper_found": False,
        "blooper_detail": "",
        "blooper_time": "",
        "cn_found": False,
        "cn_detail": "",
        "cn_time": "",
        "style_found": False,
        "style_detail": "",
        "style_time": "",
        "style_text": "",
        "style_suggested_text": "",
        "cont_found": False,
        "cont_detail": "",
        "cont_time": "",
        "viol_found": False,
        "viol_severity": "",
        "viol_categories": "",
        "viol_detail": "",
        "viol_time": "",
        "status": "OK",
        "review_status": "incomplete",
        "review_version": os.environ.get("DRAMA_REVIEW_VERSION", ""),
        "checks": {},
        "error": "",
    }

    dur, dur_err = get_duration(path)
    if dur <= 0:
        result["status"] = "错误"
        result["error"] = f"无法读取视频时长: {dur_err}"
        return result

    extraction_errors = []
    def frame(*args, **kwargs):
        ok = extract_frame(*args, **kwargs)
        if not ok: extraction_errors.append("[media] 抽帧失败")
        return ok
    def last_frame(*args, **kwargs):
        ok = extract_last_frame(*args, **kwargs)
        if not ok: extraction_errors.append("[media] 尾帧读取失败")
        return ok
    tmpdir = tempfile.mkdtemp(dir=workdir)
    try:
        # ---- 先抽好所有帧，再并发请求模型（提速核心）----
        # 极速/广告：跳过海报、黑屏、续集字样等短剧尾检，只抽关键正片帧
        lean = TURBO or SOFT_CONTINUE
        n = 2 if TURBO else PIP_FRAMES
        # 小窗候选帧：均匀分布（同时间点复用给穿帮/中国元素/违规，避免重复 ffmpeg）
        pip_tasks = []   # (kind, idx, filepath, ts)
        for i in range(n):
            ts = dur * (i + 1) / (n + 1)
            fp = os.path.join(tmpdir, f"pip_{i}.jpg")
            if frame(path, ts, fp):
                pip_tasks.append(("pip", i, fp, ts))
        pip_by_i = {idx: (fp, ts) for _, idx, fp, ts in pip_tasks}

        # 首帧：判断是否为海报/封面（抽开场 0.5s 处）
        first_tasks = []
        if not lean:
            first_fp = os.path.join(tmpdir, "first.jpg")
            if frame(path, min(0.5, dur / 2), first_fp):
                first_tasks.append(("first", 0, first_fp, 0.0))

        # 穿帮 / 中国元素：直接复用小窗帧，不再二次抽帧
        blooper_tasks = []
        if ENABLE_BLOOPER:
            for i, (fp, ts) in pip_by_i.items():
                blooper_tasks.append(("blooper", i, fp, ts))

        cn_tasks = []
        if ENABLE_CNCHECK:
            for i, (fp, ts) in pip_by_i.items():
                cn_tasks.append(("cn", i, fp, ts))

        # 片尾异常黑屏 / 续集字样：短剧完整质检才做
        black_tasks = []
        end_tasks = []
        if not lean:
            bl_last = os.path.join(tmpdir, "black_last.jpg")
            if last_frame(path, bl_last):
                black_tasks.append(("black", 0, bl_last, dur))
            for k in range(1, 3):
                ts = max(0, dur - 1.0 * k)
                bf = os.path.join(tmpdir, f"black_{k}.jpg")
                if frame(path, ts, bf):
                    black_tasks.append(("black", k, bf, ts))
            last_fp = os.path.join(tmpdir, "last.jpg")
            if last_frame(path, last_fp):
                end_tasks.append(("end", 0, last_fp, dur))
            for k in range(1, END_FRAMES):
                ts = max(0, dur - 0.6 * k)
                fp = os.path.join(tmpdir, f"end_{k}.jpg")
                if frame(path, ts, fp):
                    end_tasks.append(("end", k, fp, ts))

        # 连续性：复用相邻小窗帧，不再二次抽帧
        cont_tasks = []
        if ENABLE_CONTCHECK and n >= 2:
            ordered = sorted(pip_by_i.items(), key=lambda x: x[0])
            for i in range(len(ordered) - 1):
                (_, (f1, t1)), (_, (f2, t2)) = ordered[i], ordered[i + 1]
                cont_tasks.append(("cont", i, (f1, f2), (t1, t2)))

        # 语言检测：极速少采几帧
        lang_tasks = []
        lang_cap = 3 if TURBO else LANG_MAX_FRAMES
        lang_step = max(LANG_INTERVAL, 8.0) if TURBO else LANG_INTERVAL
        body_end = min(dur * 0.85, dur - 2.5) if dur > 4 else dur
        if lang_step > 0 and body_end > 0:
            count = int(body_end // lang_step)
            count = max(1, min(count, lang_cap))
            step = body_end / (count + 1)
            for j in range(count):
                ts = step * (j + 1)
                # 极速：优先复用最近的小窗帧，少打 ffmpeg
                reused = None
                if TURBO and pip_tasks:
                    reused = min(pip_tasks, key=lambda t: abs(t[3] - ts))
                    if abs(reused[3] - ts) <= max(1.5, dur * 0.08):
                        lang_tasks.append(("lang", j, reused[2], reused[3]))
                        continue
                fp = os.path.join(tmpdir, f"lang_{j}.jpg")
                if frame(path, ts, fp, scale_w=LANG_SCALE if not TURBO else min(LANG_SCALE, 512)):
                    lang_tasks.append(("lang", j, fp, ts))

        # 并发执行所有模型请求
        def run_task(task):
            kind, idx, fp, ts = task
            if kind == "pip":
                prompt = PIP_PROMPT
            elif kind == "end":
                prompt = END_PROMPT
            elif kind == "first":
                prompt = FIRST_PROMPT
            elif kind == "black":
                prompt = BLACK_PROMPT
            elif kind == "blooper":
                prompt = BLOOPER_PROMPT
            elif kind == "cn":
                prompt = CN_PROMPT
            elif kind == "style":
                prompt = STYLE_PROMPT
            elif kind == "cont":
                prompt = CONT_PROMPT
            elif kind == "viol":
                prompt = build_viol_prompt(VIOL_REGION)
            else:
                prompt = LANG_PROMPT
            try:
                if kind == "cont":
                    fp1, fp2 = fp
                    body = {
                        "model": MODEL,
                        "messages": [{
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64_image(fp1)}},
                                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64_image(fp2)}},
                            ],
                        }],
                        "max_tokens": 900,
                        "temperature": 0,
                    }
                    reply = request_completion(SESSION, BASE_URL, body, next_api_key, attempts=API_RETRY, sleep=time.sleep)
                    return (kind, idx, validated_reply(reply, kind), None, ts)
                mt = 2000 if kind in ("lang", "style") else 900
                data = ask_validated_frame(kind, prompt, fp, max_tokens=mt)
                if kind == "viol":
                    data = apply_violation_profile(data, VIOL_REGION)
                # 极速模式：语种不做二次重试，省一轮延迟
                if kind == "lang" and not data.get("langs") and not TURBO:
                    for _rt in range(2):
                        r2 = ask_model(prompt, fp, max_tokens=2000)
                        d2 = validated_reply(r2, kind)
                        if d2.get("langs"):
                            data = d2
                            break
                return (kind, idx, data, None, ts)
            except Exception as e:
                return (kind, idx, {}, str(e), ts)

        style_tasks = []
        if ENABLE_STYLECHECK:
            style_tasks = [("style", idx, fp, ts) for _, idx, fp, ts in lang_tasks]

        # 违规素材：复用正片帧；极速只扫小窗帧，不再叠首帧/尾帧
        viol_tasks = []
        if ENABLE_VIOLCHECK:
            seen_fp = set()
            srcs = (pip_tasks,) if lean else (pip_tasks, first_tasks, end_tasks)
            for src in srcs:
                for _, idx, fp, ts in src:
                    if fp in seen_fp:
                        continue
                    seen_fp.add(fp)
                    viol_tasks.append(("viol", idx, fp, ts))

        all_tasks = (pip_tasks + end_tasks + lang_tasks + style_tasks
                     + first_tasks + black_tasks + blooper_tasks + cn_tasks
                     + cont_tasks + viol_tasks)
        outcomes = []
        if all_tasks:
            workers = min(FRAME_WORKERS, len(all_tasks))
            with ThreadPoolExecutor(max_workers=workers) as fex:
                for fut in as_completed([fex.submit(run_task, t) for t in all_tasks]):
                    outcomes.append(fut.result())

        for kind in ("pip", "end", "lang", "style", "first", "black", "blooper", "cn", "cont", "viol"):
            checks = [o for o in outcomes if o[0] == kind]
            result["checks"][kind] = "complete" if checks and all(not o[3] for o in checks) else "incomplete" if checks else "not_run"
        # Language errors used to be dropped; every requested check now participates.
        result["error"] += " ".join(extraction_errors)
        result["error"] += " ".join(f"[语种帧{o[1]}:{o[3]}]" for o in outcomes if o[0] == "lang" and o[3])
        if not outcomes: result["error"] += " [media] 没有可检测的视频帧"
        if extraction_errors:
            result["checks"] = {k: "incomplete" if v != "not_run" else v for k, v in result["checks"].items()}

        # 汇总小窗结果
        pip_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "pip":
                continue
            if err:
                result["error"] += f"[小窗帧{idx}:{err}] "
            elif data.get("pip") is True:
                pip_hits.append((data.get("corner", ""), data.get("reason", ""), ts))
        if pip_hits:
            result["pip_found"] = True
            corners = sorted({c for c, _, _ in pip_hits if c and c != "无"})
            result["pip_corner"] = "、".join(corners) if corners else "角落"
            result["pip_detail"] = pip_hits[0][1]
            result["pip_time"] = join_stamps([h[2] for h in pip_hits])

        # ---- 语种统计：按各帧识别到的文字语言 ----
        lang_counter = {}
        lang_samples = []  # (ts, langs) 用于定位异种语言出现的时间点
        # 结尾区不计入正文语种统计（续集字样/片尾常为别的语言写法）
        end_zone = min(dur * 0.85, dur - 2.5) if dur > 4 else dur
        for kind, idx, data, err, ts in outcomes:
            if kind not in ("pip", "lang") or err:
                continue
            if ts is not None and ts >= end_zone:
                continue
            codes = [(c or "").lower().strip() for c in (data.get("langs") or [])]
            codes = [c for c in codes if c]
            for c in codes:
                lang_counter[c] = lang_counter.get(c, 0) + 1
            if codes:
                lang_samples.append((ts, codes))
        # 目标语种：手动指定优先，否则取出现帧数最多的
        if TARGET_LANG:
            target = TARGET_LANG.lower().strip()
        elif lang_counter:
            target = max(lang_counter.items(), key=lambda kv: kv[1])[0]
        else:
            target = ""
        result["target_lang"] = target
        # 按语种形态差异分级阈值：东亚/阿拉伯等形态迥异 → 低阈值(1帧即报)
        # 欧洲形近语言(es/en/fr等) → 高阈值降噪(≥N帧才报)
        # 任何语种：1帧命中即报
        foreign = sorted([c for c in lang_counter
                          if c and c != target
                          and lang_counter[c] >= LANG_HIT_MIN])
        if foreign and target:
            result["foreign_found"] = True
            result["foreign_langs"] = "、".join(lang_cn(c) for c in foreign)
            # 定位异种语言大致出现的时间点（方便剪辑复查）
            fset = set(foreign)
            result["foreign_time"] = join_stamps(
                [ts for ts, codes in lang_samples if fset.intersection(codes)])

        # 汇总结尾结果（任一帧识别到续集字样即视为有）
        cont = False
        cont_text = ""
        cont_detail = ""
        end_model_ok = 0
        for kind, idx, data, err, ts in sorted(
                [o for o in outcomes if o[0] == "end"], key=lambda o: o[1]):
            if err:
                result["error"] += f"[结尾帧{idx}:{err}] "
                continue
            end_model_ok += 1
            if data.get("continued") is True:
                cont = True
                cont_text = data.get("text", "") or "续集字样"
                cont_detail = data.get("reason", "")
            elif not cont:
                cont_detail = data.get("reason", "")
        result["continued_found"] = cont
        result["continued_text"] = cont_text
        result["continued_detail"] = cont_detail
        result["_end_model_ok"] = end_model_ok

        # ---- 首帧海报 ----（任一开场帧判为海报即报）
        for kind, idx, data, err, ts in outcomes:
            if kind != "first":
                continue
            if err:
                result["error"] += f"[首帧:{err}] "
            elif data.get("poster") is True:
                result["poster_found"] = True
                result["poster_detail"] = data.get("reason", "") or "首帧疑似海报"

        # ---- 片尾异常黑屏 ----（任一结尾帧判为黑屏即报，防漏）
        black_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "black":
                continue
            if err:
                result["error"] += f"[黑屏帧{idx}:{err}] "
            elif data.get("black") is True:
                black_hits.append((data.get("reason", ""), ts))
        if black_hits:
            result["black_found"] = True
            result["black_detail"] = black_hits[0][0] or "片尾疑似异常黑屏"
            result["black_time"] = join_stamps([h[1] for h in black_hits])

        # ---- 穿帮镜头 ----（任一帧疑似穿帮即报，宁可错杀）
        blooper_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "blooper":
                continue
            if err:
                result["error"] += f"[穿帮帧{idx}:{err}] "
            elif data.get("blooper") is True:
                blooper_hits.append((data.get("reason", ""), ts))
        if blooper_hits:
            result["blooper_found"] = True
            result["blooper_detail"] = blooper_hits[0][0] or "疑似穿帮"
            result["blooper_time"] = join_stamps([h[1] for h in blooper_hits])

        # ---- 中国元素 ----（任一帧疑似即报，宁可错杀防漏报）
        cn_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "cn":
                continue
            if err:
                result["error"] += f"[中国元素帧{idx}:{err}] "
            elif data.get("cn") is True:
                items = data.get("items") or []
                detail = (("、".join(str(x) for x in items) + "：") if items else "") + (data.get("reason", "") or "")
                cn_hits.append((detail or "疑似中国元素", ts))
        if cn_hits:
            result["cn_found"] = True
            result["cn_detail"] = cn_hits[0][0]
            result["cn_time"] = join_stamps([h[1] for h in cn_hits])

        # ---- 字幕版式 ----
        style_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "style":
                continue
            if err:
                result["error"] += f"[字幕版式帧{idx}:{err}] "
            elif data.get("style_bad") is True:
                items = data.get("items") or []
                detail = (("、".join(str(x) for x in items) + "：") if items else "") + (data.get("reason", "") or "")
                subtitle_text = (data.get("subtitle_text") or "").strip()
                suggested_text = (data.get("suggested_text") or "").strip()
                style_hits.append((detail or "字幕版式异常", ts, subtitle_text, suggested_text))
        if style_hits:
            result["style_found"] = True
            result["style_detail"] = style_hits[0][0]
            result["style_time"] = join_stamps([h[1] for h in style_hits])
            result["style_text"] = style_hits[0][2]
            result["style_suggested_text"] = style_hits[0][3]

        # ---- 连续性/画面异常 ----
        cont_hits = []
        for kind, idx, data, err, ts in outcomes:
            if kind != "cont":
                continue
            if err:
                result["error"] += f"[连续性帧对{idx}:{err}] "
            elif data.get("cont_bad") is True:
                items = data.get("items") or []
                detail = (("、".join(str(x) for x in items) + "：") if items else "") + (data.get("reason", "") or "")
                t1, t2 = ts
                cont_hits.append((detail or "连续性/画面异常", t1, t2))
        if cont_hits:
            result["cont_found"] = True
            result["cont_detail"] = cont_hits[0][0]
            result["cont_time"] = join_stamps([h[1] for h in cont_hits] + [h[2] for h in cont_hits])

        # ---- 违规素材审核 ----（任一帧疑似违规即报；按最高严重度汇总）
        viol_hits = []  # (severity, categories_str, reason, ts)
        low_risk_notes = []  # non-blocking YouTube channel remarks
        _sev_rank = {"high": 3, "medium": 2, "low": 1, "none": 0}
        for kind, idx, data, err, ts in outcomes:
            if kind != "viol":
                continue
            if err:
                result["error"] += f"[违规帧{idx}:{err}] "
                continue
            data = apply_violation_profile(data or {}, VIOL_REGION)
            if VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and data.get("viol") is not True and data.get("severity") == "low":
                # Low-risk YouTube notes are recorded without setting an abnormal verdict.
                low_risk_notes.append((data.get("categories") or [], str(data.get("reason") or ""), ts))
            if data.get("viol") is True:
                sev = (data.get("severity") or "medium").lower().strip()
                if sev not in _sev_rank:
                    sev = "medium"
                cats = data.get("categories") or []
                cat_str = "、".join(str(x) for x in cats if x)
                reason = (data.get("reason") or "").strip()
                viol_hits.append((sev, cat_str, reason or "疑似违规素材", ts))
        if viol_hits:
            result["viol_found"] = True
            best = max(viol_hits, key=lambda h: _sev_rank.get(h[0], 0))
            result["viol_severity"] = best[0]
            # 合并全部类别去重
            all_cats = []
            seen_c = set()
            for _, cat_str, _, _ in viol_hits:
                for c in cat_str.split("、"):
                    c = c.strip()
                    if c and c not in seen_c:
                        seen_c.add(c)
                        all_cats.append(c)
            result["viol_categories"] = "、".join(all_cats) if all_cats else "未分类"
            result["viol_detail"] = best[2]
            result["viol_time"] = join_stamps([h[3] for h in viol_hits])
        elif low_risk_notes:
            # Preserve advisory-only evidence in the report; do not mark as violation.
            result["viol_severity"] = "low"
            result["viol_categories"] = "、".join(dict.fromkeys(
                str(cat) for cats, _, _ in low_risk_notes for cat in cats if cat))
            result["viol_detail"] = "低风险提示（不拦截）："+(low_risk_notes[0][1] or "无明确违规证据")
            result["viol_time"] = join_stamps([h[2] for h in low_risk_notes])

        # ---- 综合状态 ----
        problems = []
        if result["pip_found"]:
            problems.append("有小窗")
        # 仅当结尾帧模型至少成功一次且未识别到续集字样时才记缺项（API 全失败时不误报）
        # 在线广告素材（SOFT_CONTINUE）不因缺续集抬升为「异常」
        if (
            not result["continued_found"]
            and int(result.get("_end_model_ok") or 0) > 0
            and not SOFT_CONTINUE
        ):
            problems.append("缺续集字样")
        if result["foreign_found"]:
            problems.append(f"混入{result['foreign_langs']}")
        if result["poster_found"]:
            problems.append("首帧疑似海报")
        if result["black_found"]:
            problems.append("片尾异常黑屏")
        if result["blooper_found"]:
            problems.append("疑似穿帮")
        if result["cn_found"]:
            problems.append("含中国元素")
        if result["style_found"]:
            problems.append("字幕版式异常")
        if result["cont_found"]:
            problems.append("连续性/画面异常")
        if result["viol_found"]:
            sev_cn = {"high": "高", "medium": "中", "low": "低"}.get(result["viol_severity"], "")
            tag = f"违规素材[{sev_cn}]" if sev_cn else "违规素材"
            if result["viol_categories"]:
                tag += f"：{result['viol_categories']}"
            problems.append(tag)
        # 压缩重复错误，避免 Excel「备注」被同一 ProxyError 刷屏
        result["error"] = _compact_errors(result.get("error") or "")
        if result["error"].strip():
            result["status"] = "需复核"
        if not result["error"].strip():
            result["status"] = "异常" if problems else "OK"
            result["review_status"] = "completed"
        result["error_types"] = error_kinds(result["error"])
        result["problems"] = "；".join(problems)
        if not problems and result["status"] == "OK":
            result["problems"] = ""
        result.pop("_end_model_ok", None)
        return result
    finally:
        # 清理临时帧
        try:
            for f in os.listdir(tmpdir):
                os.remove(os.path.join(tmpdir, f))
            os.rmdir(tmpdir)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 收集视频
# ---------------------------------------------------------------------------
def _accept_remote_video(url: str) -> bool:
    """http(s) 直链：后缀在 VIDEO_EXTS，或路径含 video/media/cdn 等常见素材路径。"""
    if not _is_http_url(url):
        return False
    try:
        from urllib.parse import unquote, urlparse

        path = unquote(urlparse(url).path or "")
    except Exception:
        path = url
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTS:
        return True
    # 部分 CDN 无后缀，但仍是 mp4 直链
    low = url.lower()
    return any(k in low for k in ("/video/", "/media/", ".mp4", "video/", "cdn"))


def collect_videos(inputs):
    files = []
    for inp in inputs:
        if _is_http_url(inp):
            if _accept_remote_video(inp):
                files.append(inp)
        elif os.path.isdir(inp):
            for root, _, names in os.walk(inp):
                for nm in sorted(names):
                    if os.path.splitext(nm)[1].lower() in VIDEO_EXTS:
                        files.append(os.path.join(root, nm))
        elif os.path.isfile(inp):
            if os.path.splitext(inp)[1].lower() in VIDEO_EXTS:
                files.append(inp)
    # 去重 + 自然排序
    files = sorted(set(files), key=lambda p: natural_key(_media_display_name(p)))
    return files


def collect_video_groups(inputs):
    """按输入地址分组收集视频；每个输入地址单独出一份报告。"""
    groups = []
    seen = set()
    for inp in inputs:
        grp_files = []
        if _is_http_url(inp):
            if _accept_remote_video(inp) and inp not in seen:
                grp_files.append(inp)
                seen.add(inp)
        elif os.path.isdir(inp):
            for root, _, names in os.walk(inp):
                for nm in sorted(names):
                    if os.path.splitext(nm)[1].lower() in VIDEO_EXTS:
                        p = os.path.join(root, nm)
                        if p not in seen:
                            grp_files.append(p)
                            seen.add(p)
        elif os.path.isfile(inp):
            if os.path.splitext(inp)[1].lower() in VIDEO_EXTS and inp not in seen:
                grp_files.append(inp)
                seen.add(inp)
        grp_files = sorted(grp_files, key=lambda p: natural_key(_media_display_name(p)))
        if grp_files:
            groups.append({"input": inp, "videos": grp_files})
    return groups


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


# ---------------------------------------------------------------------------
# Excel 报告
# ---------------------------------------------------------------------------
def write_excel(results, out_path):
    # The identity file is an immutable, per-job snapshot; never fetch names at report time.
    identities=[]
    identity_file=os.environ.get('DRAMA_MATERIALS_FILE','')
    if identity_file:
        with open(identity_file,encoding='utf-8') as stream:identities=json.load(stream)
    from pathlib import Path
    import sys
    project=str(Path(__file__).resolve().parents[3])
    if project not in sys.path:sys.path.insert(0,project)
    from backend.integrations.video_review.material_identity import expand_results
    results=expand_results(results,identities)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "质检结果"

    headers = ["序号", "文件名", "总体判定", "有无小窗", "小窗位置", "小窗时间点",
               "结尾续集字样", "识别到的字样", "目标语种", "异种语言文字",
               "异种语言时间点", "首帧海报", "片尾黑屏", "黑屏时间点",
               "穿帮镜头", "穿帮时间点", "中国元素", "中国元素时间点",
               "字幕版式", "字幕版式时间点", "异常字幕文字", "建议字幕文字",
               "连续性/画面异常", "异常时间点",
               "违规素材", "违规等级", "违规类别", "违规时间点", "违规说明",
               "问题摘要", "备注/错误", "素材键", "Local ID", "原始文件名", "审核结论", "问题类型", "问题时间点", "审核状态", "异常类型", "审核版本", "元数据来源", "身份核验", "审核任务ID", "material_id"]
    ws.append(headers)

    # 样式
    head_fill = PatternFill("solid", fgColor="305496")
    head_font = Font(bold=True, color="FFFFFF", size=11)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    red_fill = PatternFill("solid", fgColor="FFC7CE")     # 异常/问题
    green_fill = PatternFill("solid", fgColor="C6EFCE")   # 正常
    yellow_fill = PatternFill("solid", fgColor="FFEB9C")  # 需复核
    red_font = Font(color="9C0006", bold=True)
    green_font = Font(color="006100", bold=True)
    yellow_font = Font(color="9C6500", bold=True)

    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = center
        cell.border = border

    for idx, r in enumerate(results, 1):
        complete = not str(r.get("error") or "").strip() and r.get("status") in ("OK", "正常", "异常") and r.get("review_status", "incomplete") == "completed"
        pip_txt = "❗ 有小窗" if r["pip_found"] else "✅ 无"
        cont_txt = "✅ 有" if r["continued_found"] else "❗ 缺失"
        overall = r["status"] if complete else ("错误" if r["status"] == "错误" else "需复核")
        lang_cn_name = lang_cn(r.get("target_lang", "")) if r.get("target_lang") else "未识别"
        foreign_txt = ("❗ " + r["foreign_langs"]) if r.get("foreign_found") else "✅ 无"
        row = [
            idx,
            r["file"],
            overall,
            pip_txt,
            r["pip_corner"],
            r.get("pip_time", ""),
            cont_txt,
            r["continued_text"],
            lang_cn_name,
            foreign_txt,
            r.get("foreign_time", ""),
            ("❗ 疑似海报" if r.get("poster_found") else "✅ 无"),
            ("❗ 黑屏" if r.get("black_found") else "✅ 无"),
            r.get("black_time", ""),
            ("❗ 疑似穿帮" if r.get("blooper_found")
             else ("✅ 无" if ENABLE_BLOOPER else "—未检测")),
            r.get("blooper_time", ""),
            ("❗ 含中国元素" if r.get("cn_found")
             else ("✅ 无" if ENABLE_CNCHECK else "—未检测")),
            r.get("cn_time", ""),
            ("❗ 异常" if r.get("style_found") else ("✅ 无" if ENABLE_STYLECHECK else "—未检测")),
            r.get("style_time", ""),
            r.get("style_text", ""),
            r.get("style_suggested_text", ""),
            ("❗ 异常" if r.get("cont_found") else ("✅ 无" if ENABLE_CONTCHECK else "—未检测")),
            r.get("cont_time", ""),
            ("⚠ 需人工复核" if VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and r.get("viol_found") and r.get("viol_severity") == "medium"
             else "❗ 高风险" if VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and r.get("viol_found")
             else "ℹ 低风险提示" if VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and r.get("viol_severity") == "low" and not r.get("viol_found")
             else "❗ 违规" if r.get("viol_found") else ("✅ 无" if ENABLE_VIOLCHECK else "—未检测")),
            ({"high": "高", "medium": "中", "low": "低"}.get(r.get("viol_severity", ""), r.get("viol_severity", ""))
             if r.get("viol_found") or (VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and r.get("viol_severity") == "low") else ""),
            r.get("viol_categories", ""),
            r.get("viol_time", ""),
            r.get("viol_detail", ""),
            r.get("problems", ""),
            r["error"].strip(),
        ]
        check_columns = {3:"pip",6:"end",9:"lang",11:"first",12:"black",14:"blooper",16:"cn",18:"style",22:"cont",24:"viol"}
        for col, kind in check_columns.items():
            state = r.get("checks", {}).get(kind)
            if state == "not_run": row[col] = "—未检测"
            elif not complete and (state != "complete" or not r.get("checks")):
                row[col] = "⚠ 无法判定（未完成）"
        ws.append(row)
        rownum = idx + 1
        issue_types=[title for key,title in [('pip_found','小窗'),('foreign_found','语种'),('black_found','黑屏'),('blooper_found','穿帮'),('cn_found','中国元素'),('style_found','字幕'),('cont_found','连续性'),('viol_found','违规')] if r.get(key)]
        stamps=[str(r.get(k) or '') for k in ('pip_time','foreign_time','black_time','blooper_time','cn_time','style_time','cont_time','viol_time') if r.get(k)]
        extra=[r.get('asset_key',''),r.get('local_id') or '',r.get('original_filename') or r['file'],overall if complete else '无法判定','、'.join(issue_types),'；'.join(stamps),
               '已完成' if complete else '未完成',','.join(r.get('error_types') or error_kinds(r.get('error'))),
               r.get('review_version') or os.environ.get('DRAMA_REVIEW_VERSION',''),
               r.get('material_identity',{}).get('metadata_source',''),
               r.get('material_identity',{}).get('identity_status',''),os.environ.get('DRAMA_JOB_ID',''),
               str(r.get('material_identity',{}).get('material_id') or '')]
        for col,val in enumerate(extra,32):ws.cell(rownum,col,value=val)
        # Filenames and IDs are data, never executable Excel formulas or floating IDs.
        for cell in ws[rownum]:
            if isinstance(cell.value,str):cell.data_type='s'

        left_cols = {2, 6, 8, 10, 11, 14, 16, 18, 20, 21, 22, 24, 27, 28, 29, 30, 31}
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=rownum, column=c)
            cell.border = border
            cell.alignment = left if c in left_cols else center

        # 着色：总体判定
        c_overall = ws.cell(row=rownum, column=3)
        c_pip = ws.cell(row=rownum, column=4)
        c_cont = ws.cell(row=rownum, column=7)
        if overall == "异常":
            c_overall.fill = red_fill; c_overall.font = red_font
        elif overall in ("需复核", "错误"):
            c_overall.fill = yellow_fill; c_overall.font = yellow_font
        else:
            c_overall.fill = green_fill; c_overall.font = green_font

        c_pip.fill = red_fill if r["pip_found"] else green_fill
        c_pip.font = red_font if r["pip_found"] else green_font
        c_cont.fill = green_fill if r["continued_found"] else red_fill
        c_cont.font = green_font if r["continued_found"] else red_font
        c_foreign = ws.cell(row=rownum, column=10)
        c_foreign.fill = red_fill if r.get("foreign_found") else green_fill
        c_foreign.font = red_font if r.get("foreign_found") else green_font
        # 新增检测列着色（命中=红，未命中=绿；防漏报，疑似一律标红复查）
        for col, hit in ((12, r.get("poster_found")), (13, r.get("black_found")),
                         (15, r.get("blooper_found")), (17, r.get("cn_found")),
                         (19, r.get("style_found")), (23, r.get("cont_found")),
                         (25, r.get("viol_found"))):
            cc = ws.cell(row=rownum, column=col)
            cc.fill = red_fill if hit else green_fill
            cc.font = red_font if hit else green_font
            if col == 25 and VIOL_REGION == YOUTUBE_CHANNEL_PROFILE and r.get("viol_severity") == "medium" and hit:
                cc.fill = yellow_fill
                cc.font = yellow_font
            if col == 25 and hit and r.get("viol_severity") == "high":
                cc.font = Font(color="9C0006", bold=True, size=12)

        for col in [3, *[i + 1 for i in check_columns]]:
            cell = ws.cell(row=rownum, column=col)
            if "无法判定" in str(cell.value) or "未检测" in str(cell.value) or (col == 3 and not complete):
                cell.fill = yellow_fill; cell.font = yellow_font

    # 列宽
    widths = [6, 32, 12, 11, 9, 14, 13, 17, 8, 13, 16, 12, 10, 14, 12, 14, 16, 14,
              12, 14, 18, 18, 14, 14, 10, 8, 16, 14, 22, 20, 24]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for i,w in enumerate((24,18,38,14,24,30),32):
        ws.column_dimensions[get_column_letter(i)].width=w

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(results)+1}"

    # ---- 汇总页 ----
    ws2 = wb.create_sheet("汇总")
    total = len(results)
    pip_cnt = sum(1 for r in results if r["pip_found"])
    no_cont = sum(1 for r in results if not r["continued_found"])
    foreign_cnt = sum(1 for r in results if r.get("foreign_found"))
    cn_cnt = sum(1 for r in results if r.get("cn_found"))
    style_cnt = sum(1 for r in results if r.get("style_found"))
    cont_cnt = sum(1 for r in results if r.get("cont_found"))
    viol_cnt = sum(1 for r in results if r.get("viol_found"))
    viol_high = sum(1 for r in results if r.get("viol_found") and r.get("viol_severity") == "high")
    abnormal = sum(1 for r in results if r["status"] == "异常" and not r.get("error") and r.get("review_status", "incomplete") == "completed")
    review = sum(1 for r in results if r.get("error") or r["status"] not in ("OK", "正常", "异常") or r.get("review_status", "incomplete") != "completed")
    ok = total - abnormal - review

    summary = [
        ("检测时间", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("总集数", total),
        ("✅ 正常", ok),
        ("❗ 异常（需处理）", abnormal),
        ("⚠️ 需人工复核", review),
        ("其中：有小窗", pip_cnt),
        ("其中：缺结尾续集字样", no_cont),
        ("其中：混入异种语言文字", foreign_cnt),
        ("其中：含中国元素", cn_cnt),
        ("其中：字幕版式异常", style_cnt),
        ("其中：连续性/画面异常", cont_cnt),
        ("其中：违规素材", viol_cnt),
        ("其中：高风险违规", viol_high),
    ]
    ws2.append(["项目", "数值"])
    for k, v in summary:
        ws2.append([k, v])
    for c in range(1, 3):
        cell = ws2.cell(row=1, column=c)
        cell.fill = head_fill; cell.font = head_font; cell.alignment = center
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 24

    wb.save(out_path)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    global PIP_FRAMES, FRAME_WORKERS, FRAME_SCALE, TARGET_LANG, LANG_INTERVAL, LANG_SCALE, ENABLE_BLOOPER, ENABLE_CNCHECK, ENABLE_STYLECHECK, ENABLE_CONTCHECK, ENABLE_VIOLCHECK, VIOL_REGION, TURBO, SOFT_CONTINUE, LANG_MAX_FRAMES, API_RETRY
    ap = argparse.ArgumentParser(description="短剧成片质检（技术质检 + 违规素材审核）")
    ap.add_argument("inputs", nargs="*", help="视频文件或文件夹（可多个）")
    ap.add_argument("-o", "--output", default="", help="输出 Excel 路径")
    ap.add_argument("--pip-frames", type=int, default=PIP_FRAMES)
    ap.add_argument("--workers", type=int, default=MAX_WORKERS)
    ap.add_argument("--frame-workers", type=int, default=FRAME_WORKERS)
    ap.add_argument("--frame-scale", type=int, default=FRAME_SCALE, help="送审图片宽度")
    ap.add_argument("--lang", default="", help="该剧目标语种(en/es/pt/zh...)，留空=自动推断")
    ap.add_argument("--lang-interval", type=float, default=None, help="语言检测每隔几秒抽一帧(越小越密)")
    ap.add_argument("--low-spec", action="store_true", help="低配模式：单集顺序、温和占用，不卡机")
    ap.add_argument("--balanced", action="store_true", help="均衡模式：保持并发但分小批+批间降温，快且不易卡")
    ap.add_argument(
        "--turbo",
        action="store_true",
        help="极速模式：少抽帧（约2帧）、跳过短剧尾检、少请求（适合素材站快速过审）",
    )
    ap.add_argument("--batch-size", type=int, default=0, help="每批处理多少集（0=不分批，一次跑完）")
    ap.add_argument("--batch-pause", type=float, default=3.0, help="每批之间休息秒数，给机器降温")
    ap.add_argument("--no-blooper", action="store_true", help="关闭穿帮检测（可省每集若干请求，加快速度）")
    ap.add_argument("--no-cncheck", action="store_true", help="关闭中国元素检测（可省每集若干请求，加快速度）")
    ap.add_argument("--no-stylecheck", action="store_true", help="关闭字幕版式检查（可省少量请求）")
    ap.add_argument("--no-contcheck", action="store_true", help="关闭连续性/画面异常检查（可省每集若干请求）")
    ap.add_argument("--no-violcheck", action="store_true", help="关闭违规素材审核（可省每集若干请求）")
    ap.add_argument("--viol-region", default="general",
                    choices=["general", "low", "high", "metap", "youtube_channel"],
                    help="违规审核投放区域：general通用 / low低敏(韩台日英美澳新) / high高敏(东南亚等) / metap(中东非巴)")
    ap.add_argument(
        "--open-report",
        action="store_true",
        help="生成后在本机用系统默认应用打开报告（仅本地 CLI；EvaDance / 服务端不要开）",
    )
    args = ap.parse_args()
    ENABLE_BLOOPER = not args.no_blooper
    ENABLE_CNCHECK = not args.no_cncheck
    ENABLE_STYLECHECK = not args.no_stylecheck
    ENABLE_CONTCHECK = not args.no_contcheck
    ENABLE_VIOLCHECK = not args.no_violcheck
    VIOL_REGION = args.viol_region

    if not API_KEYS:
        print("❌ 未配置 API Key，无法进行视频理解审核。")
        print("   请双击「补充APIKEY.command」写入 key，")
        print("   或设置环境变量 DRAMA_API_KEY / DRAMA_API_KEYS 后重试。")
        return 1

    log(f"鉴权已就绪（{len(API_KEYS)} 路通道轮询分摊，降低多人并发限速概率）")
    log(("穿帮检测：已开启（每集会多发若干请求）" if ENABLE_BLOOPER
         else "穿帮检测：已关闭（本次跳过穿帮检查）"))
    log(("中国元素检测：已开启（每集会多发若干请求）" if ENABLE_CNCHECK
         else "中国元素检测：已关闭（本次跳过中国元素检查）"))
    log(("字幕版式检查：已开启" if ENABLE_STYLECHECK else "字幕版式检查：已关闭"))
    log(("连续性/画面异常检查：已开启（每集会多发若干请求）" if ENABLE_CONTCHECK
         else "连续性/画面异常检查：已关闭（本次跳过连续性/画面异常检查）"))
    _region_cn = {
        "general": "通用新规", "low": "低敏区(韩台日英美澳新)",
        "high": "高敏区(东南亚等)", "metap": "METAP(中东土耳其非洲巴基斯坦)",
        "youtube_channel": "YouTube 频道上传 V1.0（非广告投放）",
    }
    log(("违规素材审核：已开启 · 投放区域=" + _region_cn.get(VIOL_REGION, VIOL_REGION)
         if ENABLE_VIOLCHECK else "违规素材审核：已关闭（本次跳过违规审核）"))

    PIP_FRAMES = args.pip_frames
    FRAME_WORKERS = args.frame_workers
    FRAME_SCALE = args.frame_scale
    TARGET_LANG = args.lang
    lang_interval_user = args.lang_interval  # None=未指定
    if args.turbo:
        TURBO = True
        SOFT_CONTINUE = True
        PIP_FRAMES = 2 if args.pip_frames == 5 else max(1, args.pip_frames)
        FRAME_WORKERS = max(FRAME_WORKERS, 10)
        FRAME_SCALE = min(FRAME_SCALE, 512)
        LANG_MAX_FRAMES = 3
        API_RETRY = min(API_RETRY, 2)
        if args.workers == MAX_WORKERS:
            args.workers = 10
        args.batch_size = 0
        args.batch_pause = 0
        if lang_interval_user is None:
            lang_interval_user = 8.0
        log("已启用极速模式：约 2 帧抽检、跳过短剧尾检、少请求（适合广告/素材快审）")
    elif not (args.low_spec or args.balanced):
        # 快速模式：充分利用多 key 并发（无分批、无批间休息）
        if args.workers == MAX_WORKERS:
            args.workers = 12
        if FRAME_WORKERS < 8:
            FRAME_WORKERS = 8
        args.batch_size = 0      # 不分批
        args.batch_pause = 0     # 不休息
        if lang_interval_user is None:
            lang_interval_user = 3.0
        log(f"已启用快速模式：集级并发 {args.workers}、单集内 {FRAME_WORKERS} 帧并行、"
            f"不分批不降温（多 key 全力并发，最快）")
    if args.low_spec and not args.turbo:
        args.workers = 1
        FRAME_WORKERS = 2
        FRAME_SCALE = 576
        PIP_FRAMES = 3
        if args.batch_size <= 0:
            args.batch_size = 20  # 低配默认每 20 集一批
        if lang_interval_user is None:
            lang_interval_user = 4.0   # 低配：每 4 秒一帧
        log("已启用低配模式：单集顺序处理、温和占用（更慢但不卡机）")
    elif args.balanced and not args.turbo:
        # 均衡：保持一定并发（默认 3 集并行、单集内 3 帧并行），但分小批 + 批间降温
        if args.workers == MAX_WORKERS:
            args.workers = 6
        FRAME_WORKERS = min(FRAME_WORKERS, 5)
        if FRAME_SCALE > 640:
            FRAME_SCALE = 640
        if args.batch_size <= 0:
            args.batch_size = 12  # 均衡默认每 12 集一批
        if args.batch_pause <= 0:
            args.batch_pause = 1.0
        if lang_interval_user is None:
            lang_interval_user = 3.0   # 均衡：每 3 秒一帧（覆盖短暂异种字幕）
        log(f"已启用均衡模式：每批 {args.batch_size} 集、批内并发 {args.workers}、"
            f"单集内 {FRAME_WORKERS} 帧并行，批间休息 {args.batch_pause:.0f}s（快且不易卡）")

    LANG_INTERVAL = lang_interval_user if lang_interval_user is not None else 3.0
    # LANG_SCALE 继承自上面的模式预设，或用全局默认

    inputs = args.inputs
    if not inputs:
        # 交互式：让用户拖拽文件夹
        print("=" * 60)
        print(" 短剧成片质检工具（四角小窗检测 + 结尾续集字样检测）")
        print("=" * 60)
        line = input("请把要检查的【视频文件夹】拖到这里，然后回车：\n> ").strip()
        line = line.strip("'\"")
        if line:
            inputs = [line]

    if not inputs:
        print("没有提供任何视频或文件夹，退出。")
        return 1

    groups = collect_video_groups(inputs)
    videos = sorted(
        {v for g in groups for v in g["videos"]},
        key=lambda p: natural_key(_media_display_name(p)),
    )
    if not videos:
        print("未找到任何视频文件（支持本地 mp4/mov/mkv/avi，或 http(s) 直链）。")
        return 1
    n_remote = sum(1 for v in videos if _is_http_url(v))
    if n_remote:
        log(f"在线直链 {n_remote} 个：ffmpeg 按需抽帧")

    if len(groups) > 1 and not args.output:
        log(f"本次共识别到 {len(groups)} 个输入地址，将分别生成 {len(groups)} 份剧目报告。")
    elif len(groups) > 1 and args.output:
        log(f"本次共 {len(videos)} 个视频、{len(groups)} 个输入，将合并写入同一张质检表。")

    total = len(videos)
    bs = args.batch_size if args.batch_size and args.batch_size > 0 else total
    batches = [videos[i:i + bs] for i in range(0, total, bs)]
    if len(batches) > 1:
        log(f"共找到 {total} 个视频，分 {len(batches)} 批处理（每批 {bs} 集，"
            f"批间休息 {args.batch_pause:.0f}s）…")
    else:
        log(f"共找到 {total} 个视频，开始批量检测（并发 {args.workers}）…")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    workdir = tempfile.mkdtemp(prefix="drama_work_")

    results_map = {}
    done = 0
    for bi, batch in enumerate(batches, 1):
        if len(batches) > 1:
            log(f"—— 第 {bi}/{len(batches)} 批，本批 {len(batch)} 集 ——")
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(process_video, v, workdir): v for v in batch}
            for fut in as_completed(futs):
                v = futs[fut]
                try:
                    res = fut.result()
                except Exception as e:
                    res = {"file": _media_display_name(v), "path": v, "pip_found": False,
                           "pip_corner": "", "pip_detail": "", "pip_time": "", "continued_found": False,
                           "continued_text": "", "continued_detail": "",
                           "target_lang": "", "foreign_found": False, "foreign_langs": "",
                           "foreign_time": "",
                           "poster_found": False, "poster_detail": "",
                           "black_found": False, "black_detail": "", "black_time": "",
                           "blooper_found": False, "blooper_detail": "", "blooper_time": "",
                           "cn_found": False, "cn_detail": "", "cn_time": "",
                           "style_found": False, "style_detail": "", "style_time": "",
                           "style_text": "", "style_suggested_text": "",
                           "cont_found": False, "cont_detail": "", "cont_time": "",
                           "viol_found": False, "viol_severity": "", "viol_categories": "",
                           "viol_detail": "", "viol_time": "",
                           "status": "错误", "problems": "", "error": str(e)}
                # 共享盘/高并发下 ffprobe 偶发读时长失败时，串行重试一次，降低误报“错误”
                if res.get("status") == "错误" and str(res.get("error", "")).startswith("无法读取视频时长"):
                    log(f"[{done+1}/{total}] {res['file']} 首次读取时长失败，正在自动重试一次…")
                    try:
                        retry_res = process_video(v, workdir)
                        if retry_res.get("status") != "错误":
                            res = retry_res
                        else:
                            # 即使仍失败，也保留第二次更具体的错误文本
                            res = retry_res
                    except Exception as e:
                        res["error"] = f"{res.get('error','')} | 自动重试仍失败: {str(e)}".strip()
                results_map[v] = res
                done += 1
                flag = res["status"]
                pip = "有小窗" if res["pip_found"] else "无小窗"
                if res["pip_found"] and res.get("pip_time"):
                    pip += f"@{res['pip_time']}"
                cont = "有续集字样" if res["continued_found"] else "缺续集字样"
                lang = ""
                if res["foreign_found"]:
                    lang = f"，混入{res['foreign_langs']}"
                    if res.get("foreign_time"):
                        lang += f"@{res['foreign_time']}"
                cn = ""
                if res.get("cn_found"):
                    cn = "，含中国元素"
                    if res.get("cn_time"):
                        cn += f"@{res['cn_time']}"
                extra = ""
                if res.get("style_found"):
                    extra += f"，字幕版式异常@{res.get('style_time','')}"
                if res.get("cont_found"):
                    extra += f"，连续性/画面异常@{res.get('cont_time','')}"
                if res.get("viol_found"):
                    sev = {"high": "高", "medium": "中", "low": "低"}.get(res.get("viol_severity", ""), "")
                    extra += f"，违规素材[{sev}]{res.get('viol_categories','')}"
                    if res.get("viol_time"):
                        extra += f"@{res['viol_time']}"
                log(f"[{done}/{total}] {res['file']} → {flag}（{pip}，{cont}{lang}{cn}{extra}）")
        # 批间休息，给机器降温（最后一批不等）
        if bi < len(batches) and args.batch_pause > 0:
            log(f"本批完成，休息 {args.batch_pause:.0f}s 降温…")
            time.sleep(args.batch_pause)

    report_paths = []
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    # 指定 -o（EvaDance 平台任务）：多视频合并进同一张表，一行一个视频
    if args.output:
        all_results = [results_map[v] for v in videos if v in results_map]
        out_path = args.output
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        write_excel(all_results, out_path)
        report_paths.append(out_path)
        log(f"✅ 报告已生成（合并 {len(all_results)} 条）：\n{out_path}")
    else:
        for gi, grp in enumerate(groups, 1):
            grp_videos = grp["videos"]
            results = [results_map[v] for v in grp_videos if v in results_map]
            inp = grp["input"].rstrip("/\\")
            if _is_http_url(inp):
                drama_name = os.path.splitext(_media_display_name(inp))[0] or "online"
                save_dir = workdir
            elif os.path.isdir(inp):
                drama_name = os.path.basename(inp)
                save_dir = os.path.dirname(os.path.abspath(inp)) or base_dir
            else:
                drama_name = os.path.splitext(os.path.basename(inp))[0] or os.path.basename(os.path.dirname(inp))
                save_dir = os.path.dirname(os.path.abspath(inp)) or base_dir

            lang_tag = TARGET_LANG.upper() if TARGET_LANG else ""
            if not lang_tag and results:
                from collections import Counter
                cnt = Counter(r["target_lang"] for r in results if r.get("target_lang"))
                top = cnt.most_common(1)
                lang_tag = top[0][0].upper() if top else ""
            lang_suffix = f"_{lang_tag}" if lang_tag else ""
            safe_name = re.sub(r'[\\/:*?"<>|]', "_", drama_name)
            out_path = os.path.join(save_dir, f"质检报告_{safe_name}{lang_suffix}_{stamp}.xlsx")

            write_excel(results, out_path)
            report_paths.append(out_path)
            log(f"✅ [{gi}/{len(groups)}] 报告已生成：\n{out_path}")

    # 清理工作目录
    try:
        # workdir 里可能还有抽帧残留
        for root, _dirs, files in os.walk(workdir, topdown=False):
            for nm in files:
                try:
                    os.remove(os.path.join(root, nm))
                except Exception:
                    pass
            try:
                os.rmdir(root)
            except Exception:
                pass
    except Exception:
        pass

    # 默认不自动 open：服务端 / EvaDance 会在跑后端的机器上误开 WPS。
    # 仅本地 CLI 显式传 --open-report 时才打开。
    if args.open_report:
        for out_path in report_paths:
            try:
                subprocess.run(["open", out_path], check=False)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
