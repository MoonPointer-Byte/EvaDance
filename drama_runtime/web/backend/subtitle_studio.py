from __future__ import annotations
from slicer.atomic_io import atomic_write_json

import difflib
import importlib.util
import json
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from rapidfuzz.fuzz import ratio

from slicer.episode_discovery import episode_from_name
from slicer.llm_client import LLMClient
from slicer.models import SubtitleLine
from slicer.state import mark_stage_completed
from slicer.subtitle_gen.asr import transcribe_audio
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import parse_srt, write_srt
from slicer.tool_paths import with_media_tool_overrides
from web.backend.storage_paths import drama_config_path
from slicer.subtitle_gen.video import extract_audio_16k, probe_video
from slicer.process_control import run_ffmpeg


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
SUBTITLE_TASK_SLOTS = threading.BoundedSemaphore(1)


def get_subtitle_workspace(
    project_id: str,
    *,
    input_root: Path,
    outputs_root: Path,
    config_path: Path | None = None,
) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    project_dir = _project_dir(project_id, outputs_root)
    episodes = []
    for episode, video_path in _episode_videos(project_id, input_root=input_root, outputs_root=outputs_root).items():
        episode_dir = _episode_dir(project_dir, episode)
        review = _read_json(episode_dir / "review.json", default={})
        status = _read_json(episode_dir / "status.json", default={})
        artifacts = _artifacts(project_id, episode, episode_dir)
        episodes.append(
            {
                "episode": episode,
                "video_name": video_path.name,
                "video_path": str(video_path),
                "status": status,
                "cue_count": len(review.get("cues", [])) if isinstance(review, dict) else 0,
                "changed_count": sum(1 for cue in review.get("cues", []) if cue.get("changed")) if isinstance(review, dict) else 0,
                "reference_present": (episode_dir / "reference.txt").exists(),
                "reference_text": (episode_dir / "reference.txt").read_text(encoding="utf-8") if (episode_dir / "reference.txt").exists() else "",
                "artifacts": artifacts,
            }
        )
    return {
        "project_id": project_id,
        "episodes": episodes,
        "tools": subtitle_tool_status(config_path),
    }


def subtitle_tool_status(config_path: Path | None = None) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    config = _read_yaml(config_path)
    subtitle = config.get("subtitle_gen", {})
    render = config.get("render", {})
    media_tools = with_media_tool_overrides(
        {
            "ffmpeg_path": subtitle.get("ffmpeg_path") or render.get("ffmpeg_path") or "ffmpeg",
            "ffprobe_path": subtitle.get("ffprobe_path") or render.get("ffprobe_path") or "ffprobe",
        }
    )
    ffmpeg = _resolve_executable(media_tools["ffmpeg_path"])
    ffprobe = _resolve_executable(media_tools["ffprobe_path"])
    whisper = _resolve_whisper_bin(str(subtitle.get("whisper_cpp_bin") or ""))
    model = _resolve_whisper_model(str(subtitle.get("whisper_cpp_model") or ""))
    faster_installed = importlib.util.find_spec("faster_whisper") is not None
    faster_model = _resolve_faster_whisper_model(str(subtitle.get("asr_model") or "large-v3-turbo"))
    libass = _has_libass(ffmpeg) if ffmpeg else False
    return {
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "ffprobe_execution_timeout_sec": float(subtitle.get("ffprobe_execution_timeout_sec") or 60),
        "ffmpeg_execution_timeout_sec": float(subtitle.get("ffmpeg_execution_timeout_sec") or 3600),
        "lightweight_ffmpeg_execution_timeout_sec": float(subtitle.get("lightweight_ffmpeg_execution_timeout_sec") or 900),
        "media_termination_grace_sec": float(subtitle.get("media_termination_grace_sec") or 10),
        "libass": libass,
        "whisper_cpp": whisper,
        "whisper_model": model,
        "faster_whisper": faster_installed,
        "faster_whisper_model": faster_model,
        "asr_ready": bool((whisper and model) or (faster_installed and faster_model)),
        "burn_ready": bool(ffmpeg and libass),
        "notes": [
            note
            for note in (
                None if (whisper and model) or faster_model else "已有 whisper.cpp 模型但未发现 whisper-cli，且未发现本地 faster-whisper 模型；不会自动联网下载。",
                None if libass else "当前 ffmpeg 不含 libass，无法烧录字幕。",
            )
            if note
        ],
    }


def save_reference(project_id: str, episode: int, text: str, *, outputs_root: Path) -> dict[str, Any]:
    episode_dir = _episode_dir(_project_dir(project_id, outputs_root), episode)
    episode_dir.mkdir(parents=True, exist_ok=True)
    path = episode_dir / "reference.txt"
    path.write_text(text.strip() + ("\n" if text.strip() else ""), encoding="utf-8")
    return {"saved": True, "path": str(path), "length": len(text.strip())}


def get_review(project_id: str, episode: int, *, outputs_root: Path) -> dict[str, Any]:
    episode_dir = _episode_dir(_project_dir(project_id, outputs_root), episode)
    review = _read_json(episode_dir / "review.json", default={})
    if not review:
        raw = episode_dir / "asr_raw.srt"
        if raw.exists():
            review = _review_payload(parse_srt(raw), parse_srt(raw), {})
    return {"episode": episode, **review}


def save_manual_cues(project_id: str, episode: int, cues: list[dict[str, Any]], *, outputs_root: Path) -> dict[str, Any]:
    episode_dir = _episode_dir(_project_dir(project_id, outputs_root), episode)
    raw_path = episode_dir / "asr_raw.srt"
    if not raw_path.exists():
        raise FileNotFoundError("ASR subtitle not found")
    raw = parse_srt(raw_path)
    by_index = {int(item.get("index", 0)): str(item.get("text", "")).strip() for item in cues}
    corrected = [
        SubtitleLine(index=line.index, start_ms=line.start_ms, end_ms=line.end_ms, text=by_index.get(line.index, line.text) or line.text)
        for line in raw
    ]
    reasons = {line.index: "人工编辑" for line in raw if corrected[line.index - 1].text != line.text}
    _write_review_outputs(episode_dir, raw, corrected, reasons)
    return get_review(project_id, episode, outputs_root=outputs_root)


def run_asr_job(
    *,
    project_id: str,
    episode: int,
    input_root: Path,
    outputs_root: Path,
    config_path: Path | None = None,
    force: bool = False,
    language: str = "zh",
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    project_dir = _project_dir(project_id, outputs_root)
    video = _episode_video(project_id, episode, input_root=input_root, outputs_root=outputs_root)
    episode_dir = _episode_dir(project_dir, episode)
    episode_dir.mkdir(parents=True, exist_ok=True)
    raw_srt = episode_dir / "asr_raw.srt"
    if raw_srt.exists() and not force:
        raw = parse_srt(raw_srt)
        if not (episode_dir / "review.json").exists() or not (episode_dir / "subtitle_corrected.srt").exists():
            _write_review_outputs(episode_dir, raw, raw, {})
        _write_status(episode_dir, "completed", 100, "已跳过：ASR 结果已存在")
        return
    with SUBTITLE_TASK_SLOTS:
        try:
            _write_status(episode_dir, "running", 5, "正在检查本机 ASR 与媒体工具")
            tools = subtitle_tool_status(config_path)
            if not tools["ffmpeg"]:
                raise RuntimeError("找不到 ffmpeg，无法抽取音轨")
            audio = episode_dir / "audio16k.wav"
            if force or not audio.exists():
                _write_status(episode_dir, "running", 15, "正在抽取 16kHz 单声道音轨")
                extract_audio_16k(video, audio, ffmpeg_path=str(tools["ffmpeg"]))
            else:
                _write_status(episode_dir, "running", 25, "已复用现有 16kHz 音轨")

            config = _read_yaml(config_path).get("subtitle_gen", {})
            engine = "whisper-cpp" if tools["whisper_cpp"] and tools["whisper_model"] else "faster-whisper"
            if engine == "faster-whisper" and not tools["faster_whisper_model"]:
                raise RuntimeError("找不到 whisper-cli 或本地 faster-whisper 模型；为避免未经授权下载，任务已停止")
            settings = SubtitleGenSettings(
                **{
                    **config,
                    "asr_engine": engine,
                    "asr_model": tools["faster_whisper_model"] or config.get("asr_model", "large-v3-turbo"),
                    "asr_lang": language or config.get("asr_lang", "zh"),
                    "whisper_cpp_bin": tools["whisper_cpp"],
                    "whisper_cpp_model": tools["whisper_model"],
                    "ffmpeg_path": tools["ffmpeg"],
                    "ffprobe_path": tools["ffprobe"] or "ffprobe",
                }
            )
            _write_status(episode_dir, "running", 35, f"正在使用 {engine} 识别真实时间戳")
            lines, engine_used = transcribe_audio(audio, settings=settings, work_dir=episode_dir)
            if not lines:
                raise RuntimeError("ASR 未识别到可用台词")
            write_srt(lines, raw_srt)
            _write_review_outputs(episode_dir, lines, lines, {})
            _write_status(
                episode_dir,
                "completed",
                100,
                f"ASR 完成，共 {len(lines)} 条",
                engine=engine_used,
                artifacts=_artifacts(project_id, episode, episode_dir),
            )
        except Exception as exc:
            _write_status(episode_dir, "failed", 0, "ASR 失败", error=str(exc))
            raise


def run_correction_job(*, project_id: str, episode: int, outputs_root: Path) -> None:
    episode_dir = _episode_dir(_project_dir(project_id, outputs_root), episode)
    raw_path = episode_dir / "asr_raw.srt"
    if not raw_path.exists():
        raise FileNotFoundError("ASR subtitle not found")
    raw = parse_srt(raw_path)
    reference_path = episode_dir / "reference.txt"
    reference = reference_path.read_text(encoding="utf-8") if reference_path.exists() else ""
    try:
        _write_status(episode_dir, "running", 30, "正在按上下文校对；时间轴保持不变")
        replacements, reasons = _reference_corrections(raw, reference)
        client = LLMClient.from_env()
        if client is None:
            corrected = [
                SubtitleLine(index=line.index, start_ms=line.start_ms, end_ms=line.end_ms, text=replacements.get(line.index, line.text))
                for line in raw
            ]
            _write_review_outputs(episode_dir, raw, corrected, reasons)
            message = (
                f"参考台词本地对齐完成，修改 {len(replacements)} 条"
                if reference.strip()
                else "未提供参考且未配置语言模型，已生成可人工编辑版本"
            )
            _write_status(episode_dir, "completed", 100, message)
            return
        payload = client.chat_json(
            "你是字幕校对员。只修正明显的同音字、专有名词和错识别，不润色、不改意、不合并或拆分条目。"
            "输出 JSON 对象，键 corrections，值为数组；每项含 index、text、reason。只列实际改动。",
            "ASR字幕（时间戳不得改变）：\n"
            + "\n".join(f"{line.index}. {line.text}" for line in raw)
            + (f"\n\n台词参考（仅用于文字校对，不可据此改时间轴）：\n{reference}" if reference.strip() else ""),
        )
        changes = payload.get("corrections", []) if isinstance(payload, dict) else []
        for item in changes:
            if not isinstance(item, dict):
                continue
            index = int(item.get("index", 0) or 0)
            text = str(item.get("text", "")).strip()
            if 1 <= index <= len(raw) and text and index not in replacements:
                replacements[index] = text
                reasons[index] = str(item.get("reason", "自动纠错"))
        corrected = [
            SubtitleLine(index=line.index, start_ms=line.start_ms, end_ms=line.end_ms, text=replacements.get(line.index, line.text))
            for line in raw
        ]
        _write_review_outputs(episode_dir, raw, corrected, reasons)
        _write_status(episode_dir, "completed", 100, f"校对完成，修改 {len(replacements)} 条")
    except Exception as exc:
        _write_status(episode_dir, "failed", 0, "校对失败", error=str(exc))
        raise


def _reference_corrections(raw: list[SubtitleLine], reference: str) -> tuple[dict[int, str], dict[int, str]]:
    """Extract quoted dialogue from a long script and align it monotonically to ASR cues."""
    if not reference.strip() or not raw:
        return {}, {}
    candidates = _reference_dialogue_candidates(reference)
    if not candidates:
        return {}, {}

    # Dynamic programming permits unrelated quoted phrases in a long prompt while
    # preserving dialogue order. Skipping a reference phrase is cheap; replacing an
    # ASR cue requires a reasonably strong textual match.
    cue_count = len(raw)
    candidate_count = len(candidates)
    scores = [[float("-inf")] * (candidate_count + 1) for _ in range(cue_count + 1)]
    choices: list[list[tuple[int, int, bool] | None]] = [[None] * (candidate_count + 1) for _ in range(cue_count + 1)]
    for j in range(candidate_count + 1):
        scores[0][j] = 0.0
        if j:
            choices[0][j] = (0, j - 1, False)
    for i in range(1, cue_count + 1):
        scores[i][0] = scores[i - 1][0] - 20.0
        choices[i][0] = (i - 1, 0, False)
        for j in range(1, candidate_count + 1):
            skip_reference = scores[i][j - 1] - 3.0
            skip_cue = scores[i - 1][j] - 20.0
            similarity = ratio(_match_text(raw[i - 1].text), _match_text(candidates[j - 1]))
            match = scores[i - 1][j - 1] + similarity
            if match >= skip_reference and match >= skip_cue:
                scores[i][j] = match
                choices[i][j] = (i - 1, j - 1, True)
            elif skip_reference >= skip_cue:
                scores[i][j] = skip_reference
                choices[i][j] = (i, j - 1, False)
            else:
                scores[i][j] = skip_cue
                choices[i][j] = (i - 1, j, False)

    aligned: dict[int, tuple[str, float]] = {}
    i, j = cue_count, candidate_count
    while i > 0 or j > 0:
        choice = choices[i][j]
        if choice is None:
            break
        previous_i, previous_j, matched = choice
        if matched:
            similarity = ratio(_match_text(raw[i - 1].text), _match_text(candidates[j - 1]))
            if similarity >= 58:
                aligned[raw[i - 1].index] = (candidates[j - 1], similarity)
        i, j = previous_i, previous_j

    replacements: dict[int, str] = {}
    reasons: dict[int, str] = {}
    raw_by_index = {line.index: line for line in raw}
    for index, (text, similarity) in aligned.items():
        if text != raw_by_index[index].text:
            replacements[index] = text
            reasons[index] = f"参考台词本地对齐（相似度 {similarity:.0f}%）"
    return replacements, reasons


def _reference_dialogue_candidates(reference: str) -> list[str]:
    quoted = [
        _clean_reference_text(match.group(1))
        for match in re.finditer(r'["“]([^"”]{2,500})["”]', reference, flags=re.DOTALL)
    ]
    candidates = [item for item in quoted if _looks_like_dialogue(item)]
    if candidates:
        return candidates
    lines = [_clean_reference_text(line) for line in reference.splitlines()]
    return [item for item in lines if _looks_like_dialogue(item)]


def _clean_reference_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().strip('"“”')


def _looks_like_dialogue(text: str) -> bool:
    if not 2 <= len(text) <= 300:
        return False
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff]", text))


def _match_text(text: str) -> str:
    value = text.lower().replace("’", "'")
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", value)


def run_preview_job(
    *, project_id: str, episode: int, input_root: Path, outputs_root: Path, style: dict[str, Any], config_path: Path | None = None
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    _render_subtitles(project_id, episode, input_root=input_root, outputs_root=outputs_root, style=style, config_path=config_path, preview=True)


def run_burn_job(
    *, project_id: str, episode: int, input_root: Path, outputs_root: Path, style: dict[str, Any], config_path: Path | None = None
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    _render_subtitles(project_id, episode, input_root=input_root, outputs_root=outputs_root, style=style, config_path=config_path, preview=False)


def resolve_artifact(project_id: str, episode: int, name: str, *, outputs_root: Path) -> Path:
    allowed = {"asr_raw.srt", "subtitle_corrected.srt", "review.json", "corrections.txt", "reference.txt", "preview.jpg", "subtitle_burned.mp4"}
    if name not in allowed:
        raise FileNotFoundError(name)
    path = _episode_dir(_project_dir(project_id, outputs_root), episode) / name
    if not path.is_file():
        raise FileNotFoundError(name)
    return path


def _render_subtitles(
    project_id: str,
    episode: int,
    *,
    input_root: Path,
    outputs_root: Path,
    style: dict[str, Any],
    config_path: Path,
    preview: bool,
) -> None:
    project_dir = _project_dir(project_id, outputs_root)
    episode_dir = _episode_dir(project_dir, episode)
    srt = episode_dir / "subtitle_corrected.srt"
    if not srt.exists():
        raise FileNotFoundError("Corrected subtitle not found")
    video = _episode_video(project_id, episode, input_root=input_root, outputs_root=outputs_root)
    tools = subtitle_tool_status(config_path)
    if not tools["burn_ready"]:
        raise RuntimeError("找不到带 libass 的 ffmpeg，无法生成字幕预览或烧录")
    ffmpeg = str(tools["ffmpeg"])
    try:
        action = "预览" if preview else "烧录"
        _write_status(episode_dir, "running", 20, f"正在生成字幕{action}")
        meta = probe_video(
            video,
            episode=episode,
            ffprobe_path=str(tools["ffprobe"] or "ffprobe"),
            timeout_sec=float(tools["ffprobe_execution_timeout_sec"]),
            termination_grace_sec=float(tools["media_termination_grace_sec"]),
        )
        lines = parse_srt(srt)
        ass = episode_dir / "subtitle.ass"
        _write_ass(lines, ass, width=meta.width, height=meta.height, style=style)
        if preview:
            output = episode_dir / "preview.jpg"
            preview_line = max(lines, key=lambda line: _display_units(line.text), default=None)
            seek = max(0.0, ((preview_line.start_ms if preview_line else 0) + 300) / 1000)
            command = [ffmpeg, "-y", "-loglevel", "error", "-copyts", "-ss", f"{seek:.3f}", "-i", str(video), "-vf", "ass=subtitle.ass", "-frames:v", "1", "preview.jpg"]
        else:
            output = episode_dir / "subtitle_burned.mp4"
            temp = episode_dir / "subtitle_burned.tmp.mp4"
            command = [ffmpeg, "-y", "-i", str(video), "-vf", "ass=subtitle.ass", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", temp.name]
        with SUBTITLE_TASK_SLOTS:
            run_ffmpeg_in_dir(
                command,
                episode_dir,
                timeout_sec=float(
                    tools["lightweight_ffmpeg_execution_timeout_sec"]
                    if preview
                    else tools["ffmpeg_execution_timeout_sec"]
                ),
                termination_grace_sec=float(tools["media_termination_grace_sec"]),
                source_path=video,
                output_path=output if preview else temp,
            )
        if not preview:
            temp.replace(output)
        _write_status(episode_dir, "completed", 100, f"字幕{action}完成", artifacts=_artifacts(project_id, episode, episode_dir))
        if not preview:
            mark_stage_completed(
                project_dir / "state.json",
                drama_id=project_id,
                stage="subtitle",
                message=f"字幕制作完成：EP{episode:02d}",
                artifacts={"subtitle_burned": output, "subtitle_srt": srt},
                metrics={"episode": episode, "cue_count": len(lines)},
            )
    except Exception as exc:
        _write_status(episode_dir, "failed", 0, "字幕预览失败" if preview else "字幕烧录失败", error=str(exc))
        raise


def run_ffmpeg_in_dir(
    command: list[str],
    cwd: Path,
    *,
    timeout_sec: float = 3600.0,
    termination_grace_sec: float = 10.0,
    source_path: Path | None = None,
    output_path: Path | None = None,
):
    return run_ffmpeg(
        command,
        cwd=cwd,
        timeout_sec=timeout_sec,
        termination_grace_sec=termination_grace_sec,
        operation="subtitle_preview_or_burn",
        source_path=source_path,
        output_path=output_path,
    )


def _write_ass(lines: list[SubtitleLine], path: Path, *, width: int, height: int, style: dict[str, Any]) -> None:
    font = str(style.get("font") or "Hiragino Sans GB").replace(",", " ")
    size = max(12, min(180, int(style.get("font_size", 48))))
    margin_v = max(0, min(height, int(style.get("margin_v", 120))))
    kind = str(style.get("style") or "box")
    border_style = 3 if kind == "box" else 1
    outline = 0 if border_style == 3 else max(1, min(12, int(style.get("outline", 3))))
    header = f"""[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\n\n[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\nStyle: Default,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,0,0,0,0,100,100,0,0,{border_style},{outline},0,2,40,40,{margin_v},1\n\n[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n"""
    max_units = max(8.0, (width - 80) / size)
    events = [
        f"Dialogue: 0,{_ass_time(line.start_ms)},{_ass_time(line.end_ms)},Default,,0,0,0,,"
        f"{_ass_text(_wrap_subtitle_text(line.text, max_units=max_units))}"
        for line in lines
    ]
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")


def _write_review_outputs(episode_dir: Path, raw: list[SubtitleLine], corrected: list[SubtitleLine], reasons: dict[int, str]) -> None:
    write_srt(corrected, episode_dir / "subtitle_corrected.srt")
    payload = _review_payload(raw, corrected, reasons)
    _write_json(episode_dir / "review.json", payload)
    changes = [cue for cue in payload["cues"] if cue["changed"]]
    (episode_dir / "corrections.txt").write_text(
        "\n".join(f"{cue['asr_text']}=>{cue['text']} # {cue['reason']}" for cue in changes) + ("\n" if changes else ""), encoding="utf-8"
    )


def _review_payload(raw: list[SubtitleLine], corrected: list[SubtitleLine], reasons: dict[int, str]) -> dict[str, Any]:
    corrected_by_index = {line.index: line for line in corrected}
    cues = []
    for line in raw:
        current = corrected_by_index.get(line.index, line)
        changed = current.text != line.text
        cues.append({
            "index": line.index,
            "start_ms": line.start_ms,
            "end_ms": line.end_ms,
            "asr_text": line.text,
            "text": current.text,
            "changed": changed,
            "reason": reasons.get(line.index, ""),
            "diff": "\n".join(difflib.ndiff([line.text], [current.text])) if changed else "",
        })
    return {"cues": cues, "changed_count": sum(1 for cue in cues if cue["changed"]), "updated_at": _utc_now()}


def _episode_videos(project_id: str, *, input_root: Path, outputs_root: Path) -> dict[int, Path]:
    candidates: dict[int, Path] = {}
    for folder in (input_root / project_id, outputs_root / project_id / "preprocess" / "normalized"):
        if not folder.exists():
            continue
        for path in sorted(folder.iterdir()):
            episode = episode_from_name(path.name)
            if episode and path.suffix.lower() in VIDEO_EXTENSIONS:
                candidates[episode] = path
    return dict(sorted(candidates.items()))


def _episode_video(project_id: str, episode: int, *, input_root: Path, outputs_root: Path) -> Path:
    path = _episode_videos(project_id, input_root=input_root, outputs_root=outputs_root).get(episode)
    if path is None:
        raise FileNotFoundError(f"Episode {episode} video not found")
    return path


def _artifacts(project_id: str, episode: int, episode_dir: Path) -> list[dict[str, str]]:
    labels = {
        "asr_raw.srt": "ASR 原始 SRT", "subtitle_corrected.srt": "校对后 SRT", "review.json": "校对记录",
        "corrections.txt": "修改清单", "reference.txt": "台词参考", "preview.jpg": "烧录预览", "subtitle_burned.mp4": "字幕成片",
    }
    return [
        {"name": name, "label": label, "path": str(episode_dir / name), "url": f"/api/projects/{project_id}/subtitle-studio/{episode}/artifacts/{name}"}
        for name, label in labels.items() if (episode_dir / name).is_file()
    ]


def _resolve_executable(value: str) -> str | None:
    if value and Path(value).expanduser().is_file():
        return str(Path(value).expanduser())
    found = shutil.which(value) if value else None
    if found:
        return found
    if value in {"ffmpeg", "ffprobe"}:
        sibling = Path(__file__).resolve().parents[2] / "work" / "bin" / value
        if sibling.is_file():
            return str(sibling)
        try:
            import imageio_ffmpeg
            ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe())
            if value == "ffmpeg" and ffmpeg.is_file():
                return str(ffmpeg)
        except Exception:
            pass
    return None


def _resolve_whisper_bin(configured: str) -> str | None:
    for item in (configured, shutil.which("whisper-cli"), "/opt/homebrew/bin/whisper-cli", "/usr/local/bin/whisper-cli"):
        if item and Path(item).expanduser().is_file():
            return str(Path(item).expanduser())
    return None


def _resolve_whisper_model(configured: str) -> str | None:
    for item in (configured, "~/.cache/whisper.cpp/ggml-large-v3-turbo.bin", "~/.cache/whisper.cpp/ggml-large-v3.bin"):
        if item and Path(item).expanduser().is_file():
            return str(Path(item).expanduser())
    return None


def _resolve_faster_whisper_model(model_name: str) -> str | None:
    configured = Path(model_name).expanduser()
    if configured.is_dir() and (configured / "model.bin").exists():
        return str(configured)
    cache = Path.home() / ".cache" / "huggingface" / "hub"
    model_slug = model_name.replace("/", "--")
    repo_patterns = (
        f"models--*--faster-whisper-{model_slug}",
        f"models--*--{model_slug}",
    )
    for pattern in repo_patterns:
        for repo in sorted(cache.glob(pattern)):
            snapshots = repo / "snapshots"
            if not snapshots.is_dir():
                continue
            for candidate in sorted(snapshots.iterdir(), reverse=True):
                if (candidate / "model.bin").exists():
                    return str(candidate)
    return None


def _has_libass(ffmpeg: str) -> bool:
    try:
        proc = run_ffmpeg(
            [ffmpeg, "-hide_banner", "-filters"],
            timeout_sec=10,
            termination_grace_sec=2,
            operation="ffmpeg_capability_check",
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        return any(" subtitles " in line or " ass " in line for line in combined.splitlines())
    except Exception:
        return False


def _project_dir(project_id: str, outputs_root: Path) -> Path:
    root = Path(outputs_root).resolve()
    path = (root / project_id).resolve()
    if path.parent != root or not path.exists():
        raise FileNotFoundError("Project not found")
    return path


def _episode_dir(project_dir: Path, episode: int) -> Path:
    if episode < 1:
        raise ValueError("Episode must be positive")
    return project_dir / "subtitle_studio" / f"ep{episode:02d}"


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    atomic_write_json(path, payload)


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return value if isinstance(value, dict) else {}


def _write_status(episode_dir: Path, status: str, progress: int, message: str, **extra: Any) -> None:
    current = _read_json(episode_dir / "status.json", default={})
    payload = {**current, "status": status, "progress": progress, "message": message, "updated_at": _utc_now(), **extra}
    if status == "running":
        payload.pop("error", None)
    _write_json(episode_dir / "status.json", payload)


def _ass_time(ms: int) -> str:
    centiseconds = max(0, int(ms)) // 10
    hours, rem = divmod(centiseconds, 360000)
    minutes, rem = divmod(rem, 6000)
    seconds, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def _ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def _wrap_subtitle_text(text: str, *, max_units: float) -> str:
    """Wrap by approximate rendered width so long Latin and CJK cues stay on-screen."""
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return clean
    words = clean.split(" ")
    if len(words) == 1:
        return "\n".join(_split_token(words[0], max_units))
    lines: list[str] = []
    current = ""
    for word in words:
        pieces = _split_token(word, max_units)
        for piece_index, piece in enumerate(pieces):
            candidate = f"{current} {piece}".strip()
            if current and _display_units(candidate) > max_units:
                lines.append(current)
                current = piece
            else:
                current = candidate
            if piece_index < len(pieces) - 1:
                lines.append(current)
                current = ""
    if current:
        lines.append(current)
    return "\n".join(lines)


def _split_token(token: str, max_units: float) -> list[str]:
    if _display_units(token) <= max_units:
        return [token]
    pieces: list[str] = []
    current = ""
    for char in token:
        if current and _display_units(current + char) > max_units:
            pieces.append(current)
            current = char
        else:
            current += char
    if current:
        pieces.append(current)
    return pieces


def _display_units(text: str) -> float:
    return sum(1.0 if ord(char) > 127 else 0.55 for char in text)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
