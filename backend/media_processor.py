import asyncio
import shutil
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional
import fitz  # PyMuPDF


async def _run_ffmpeg_cmd(cmd: List[str]) -> Tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    return proc.returncode, stderr.decode("utf-8", errors="ignore").strip()


async def extract_audio_chunks_ffmpeg(
    input_media_path: Path,
    chunks_dir: Path,
    chunk_seconds: int = 300,
    optimize_cost: bool = False,
    start_seconds: Optional[int] = None,
    end_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """
    يحول الصوت إلى 16kHz Mono MP3 32kbps (~700KB لكل 3 دقائق) مع قص البداية/النهاية
    وقص الصمت + تسريع 1.25x لتوفير ~40% من الزمن والتكلفة.
    """
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg غير مثبت على السيرفر! يرجى تثبيت FFmpeg.")

    chunks_dir.mkdir(parents=True, exist_ok=True)
    output_pattern = str(chunks_dir / "chunk_%03d.mp3")

    trim_args: List[str] = []
    if start_seconds is not None and start_seconds > 0:
        trim_args.extend(["-ss", str(start_seconds)])
    if end_seconds is not None and end_seconds > 0:
        if start_seconds is not None and start_seconds > 0:
            if end_seconds <= start_seconds:
                raise ValueError("وقت النهاية يجب أن يكون أكبر من وقت البداية.")
            trim_args.extend(["-t", str(end_seconds - start_seconds)])
        else:
            trim_args.extend(["-to", str(end_seconds)])

    filter_applied = False
    if optimize_cost:
        audio_filter = "silenceremove=stop_periods=-1:stop_duration=0.5:stop_threshold=-38dB,atempo=1.25"
        cmd_opt = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *trim_args,
            "-i", str(input_media_path),
            "-vn",
            "-af", audio_filter,
            "-ac", "1", "-ar", "16000", "-b:a", "32k",
            "-f", "segment", "-segment_time", str(chunk_seconds),
            "-reset_timestamps", "1",
            output_pattern,
        ]
        rc, _ = await _run_ffmpeg_cmd(cmd_opt)
        chunks = sorted(chunks_dir.glob("chunk_*.mp3"))
        valid_chunks = [c for c in chunks if c.stat().st_size >= 4096]
        if rc == 0 and valid_chunks:
            filter_applied = True
            return {"chunks": valid_chunks, "filter_applied": filter_applied}

        for old_f in chunks_dir.glob("chunk_*.mp3"):
            old_f.unlink(missing_ok=True)

    cmd_plain = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *trim_args,
        "-i", str(input_media_path),
        "-vn",
        "-ac", "1", "-ar", "16000", "-b:a", "32k",
        "-f", "segment", "-segment_time", str(chunk_seconds),
        "-reset_timestamps", "1",
        output_pattern,
    ]
    rc, err = await _run_ffmpeg_cmd(cmd_plain)
    if rc != 0:
        raise RuntimeError(f"فشل FFmpeg في معالجة الصوت: {err or 'خطأ غير معروف'}")

    chunks = sorted(chunks_dir.glob("chunk_*.mp3"))
    valid_chunks = [c for c in chunks if c.stat().st_size >= 4096] or chunks
    if not valid_chunks:
        raise RuntimeError("لم يتم استخراج أي مسار صوتي ضمن النطاق الزمني المحدد.")

    return {"chunks": valid_chunks, "filter_applied": filter_applied}


def extract_compressed_slides(pdf_path: Path) -> Dict[str, Any]:
    """استخراج نص السلايدات المضغوط بدون صور لتوفير التوكنز والسرعة."""
    if not pdf_path.exists():
        return {"text": "No slides provided.", "pages": [], "total_pages": 0, "empty_pages": 0}

    compressed_pages = []
    empty_pages = 0

    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        for idx, page in enumerate(doc, start=1):
            raw = page.get_text("text").strip()
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().isdigit()]
            compact = " | ".join(lines)
            if not compact:
                empty_pages += 1
                compressed_pages.append(f"S{idx}: [Visual/No selectable text]")
            else:
                compressed_pages.append(f"S{idx}: {compact[:800]}")

    return {
        "text": "\n".join(compressed_pages),
        "pages": compressed_pages,
        "total_pages": total_pages,
        "empty_pages": empty_pages,
    }
