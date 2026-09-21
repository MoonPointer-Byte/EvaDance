from __future__ import annotations
from slicer.execution_guard import child_guard_options

import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from slicer.models import SubtitleLine
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import normalize_text, parse_srt, reindex_lines


class ASRError(RuntimeError):
    pass


@lru_cache(maxsize=2)
def _load_faster_whisper_model(
    model_name: str,
    device: str,
    compute_type: str,
    download_root: str | None,
):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ASRError("faster-whisper is not installed") from exc
    return WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        download_root=download_root,
    )


class _NativeFasterWhisperRunner:
    """Used only inside the killable Whisper child process."""

    def __init__(self, *, model_name: str, device: str, compute_type: str, download_root: str | None):
        self.model = _load_faster_whisper_model(model_name, device, compute_type, download_root)

    def transcribe(self, audio_path: Path, *, language: str, use_vad: bool) -> list[SubtitleLine]:
        segments, _info = self.model.transcribe(
            str(audio_path),
            language=language,
            vad_filter=use_vad,
            beam_size=5,
        )
        lines: list[SubtitleLine] = []
        # Iteration is where CTranslate2 performs most inference. It deliberately
        # remains in the child process and inside the parent's hard deadline.
        for i, segment in enumerate(segments, start=1):
            text = normalize_text(segment.text)
            if not text:
                continue
            start_ms = int(round(segment.start * 1000))
            end_ms = int(round(segment.end * 1000))
            if end_ms <= start_ms:
                end_ms = start_ms + 100
            lines.append(SubtitleLine(index=i, start_ms=start_ms, end_ms=end_ms, text=text))
        return reindex_lines(lines)


def _default_whisper_cpp_bin() -> str | None:
    candidates = [
        shutil.which("whisper-cli"),
        "/opt/homebrew/bin/whisper-cli",
        "/usr/local/bin/whisper-cli",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def _default_whisper_cpp_model() -> str | None:
    candidates = [
        Path.home() / ".cache/whisper.cpp/ggml-large-v3-turbo.bin",
        Path.home() / ".cache/whisper.cpp/ggml-large-v3.bin",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def transcribe_audio(
    audio_path: Path,
    *,
    settings: SubtitleGenSettings,
    work_dir: Path,
) -> tuple[list[SubtitleLine], str]:
    engine = settings.asr_engine
    if engine == "auto":
        try:
            return transcribe_faster_whisper(audio_path, settings=settings), "faster-whisper"
        except Exception as first_error:
            from slicer.subtitle_gen.whisper_process import RetryableWhisperError

            if isinstance(first_error, RetryableWhisperError):
                raise
            try:
                return transcribe_whisper_cpp(audio_path, settings=settings, work_dir=work_dir), "whisper-cpp"
            except Exception as second_error:
                raise ASRError(
                    f"faster-whisper failed: {first_error}; whisper.cpp failed: {second_error}"
                ) from second_error
    if engine == "faster-whisper":
        return transcribe_faster_whisper(audio_path, settings=settings), "faster-whisper"
    if engine == "whisper-cpp":
        return transcribe_whisper_cpp(audio_path, settings=settings, work_dir=work_dir), "whisper-cpp"
    raise ASRError(f"Unsupported ASR engine: {engine}")


def transcribe_faster_whisper(audio_path: Path, *, settings: SubtitleGenSettings) -> list[SubtitleLine]:
    from slicer.subtitle_gen.whisper_process import (
        RetryableWhisperError,
        WhisperProcessError,
        get_whisper_process_service,
    )

    compute_type = "default" if settings.asr_compute_type == "auto" else settings.asr_compute_type
    try:
        payload = get_whisper_process_service().transcribe(
            audio_path=audio_path,
            model_name=settings.asr_model,
            device=settings.asr_device,
            compute_type=compute_type,
            download_root=settings.faster_whisper_download_root,
            language=settings.asr_lang,
            use_vad=settings.asr_use_vad,
            execution_timeout_sec=settings.whisper_execution_timeout_sec,
            queue_timeout_sec=settings.whisper_queue_timeout_sec,
        )
    except RetryableWhisperError:
        raise
    except WhisperProcessError as exc:
        raise ASRError(str(exc)) from exc
    return [SubtitleLine.model_validate(line) for line in payload]


def transcribe_whisper_cpp(
    audio_path: Path,
    *,
    settings: SubtitleGenSettings,
    work_dir: Path,
) -> list[SubtitleLine]:
    whisper_bin = settings.whisper_cpp_bin or _default_whisper_cpp_bin()
    model_path = settings.whisper_cpp_model or _default_whisper_cpp_model()
    if not whisper_bin:
        raise ASRError("whisper-cli not found")
    if not model_path:
        raise ASRError("whisper.cpp model not found")

    output_prefix = work_dir / "asr_whisper_cpp"
    cmd = [
        whisper_bin,
        "-m",
        model_path,
        "-f",
        str(audio_path),
        "-l",
        settings.asr_lang,
        "-osrt",
        "-of",
        str(output_prefix),
        "-t",
        str(settings.whisper_cpp_threads),
    ]
    vad_model = settings.whisper_cpp_vad_model
    if settings.asr_use_vad and vad_model and Path(vad_model).exists():
        cmd.extend(["--vad", "-vm", vad_model])
    proc = subprocess.run(
        cmd,
        **child_guard_options(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    srt_path = output_prefix.with_suffix(".srt")
    if proc.returncode != 0 or not srt_path.exists():
        raise ASRError(proc.stdout[-4000:])
    return parse_srt(srt_path)
