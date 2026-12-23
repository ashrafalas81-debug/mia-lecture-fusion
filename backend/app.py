import asyncio
import hashlib
import shutil
import time
import uuid
from pathlib import Path
from typing import Dict, Any, Optional, Tuple

import httpx
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import (
    FRONTEND_DIR,
    JOBS_DIR,
    CACHE_DB_PATH,
    ENV_GEMINI_API_KEY,
    ENV_BACKUP_GEMINI_API_KEY,
    ENV_OPENROUTER_API_KEY,
    DEFAULT_MODEL,
    FALLBACK_MODEL,
    PORT,
    ALLOWED_AUDIO_EXTS,
)
from backend.cache_manager import LectureCacheManager
from backend.media_processor import extract_audio_chunks_ffmpeg, extract_compressed_slides
from backend.llm_engine import MultiProviderTurboClient

CACHE = LectureCacheManager(CACHE_DB_PATH)
JOBS: Dict[str, Dict[str, Any]] = {}

app = FastAPI(title="MIA Study — Pro Audio Lecture Studio", version="15.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/css", StaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
app.mount("/js", StaticFiles(directory=str(FRONTEND_DIR / "js")), name="js")


def _append_log(job: Dict[str, Any], message: str) -> None:
    ts = time.strftime("%H:%M:%S")
    job["logs"].append(f"[{ts}] {message}")


def _is_valid_audio_upload(upload: UploadFile) -> Tuple[bool, str]:
    fname = upload.filename or "audio.mp3"
    ext = Path(fname).suffix.lower()
    ctype = (upload.content_type or "").lower()
    if ext in ALLOWED_AUDIO_EXTS or ctype.startswith("audio/"):
        return True, ext if ext else ".mp3"
    return False, ext


async def _stream_upload_and_hash(upload: UploadFile, dest: Path) -> Tuple[int, str]:
    total_bytes = 0
    chunk_size = 2 * 1024 * 1024
    hasher = hashlib.sha256()
    with open(dest, "wb") as out_f:
        while True:
            data = await upload.read(chunk_size)
            if not data:
                break
            out_f.write(data)
            hasher.update(data)
            total_bytes += len(data)
    await upload.close()
    return total_bytes, hasher.hexdigest()


async def _run_job_pipeline(job_id: str, stage: str = "full") -> None:
    """
    stage:
      - "full": extract -> transcribe -> format
      - "retry_chunks": re-run only failed audio chunks -> format
      - "resume_pdf": skip audio completely, build Smart PDF from saved transcript
    """
    job = JOBS[job_id]
    job_dir = Path(job["job_dir"])
    chunks_dir = job_dir / "chunks"

    try:
        turbo = MultiProviderTurboClient(
            api_key=job["api_key"],
            backup_api_key=job["backup_api_key"],
            openrouter_key=job.get("openrouter_key", ""),
            model=job["model"],
            fallback_model=job["fallback_model"],
            concurrency=job["concurrency"],
        )
        job["active_keys_label"] = f"{len(turbo.providers)} ({' + '.join(turbo.active_labels())})"

        if stage == "full":
            job["status"] = "extracting_audio"
            job["headline"] = "جاري تجهيز المقاطع الصوتية (16kHz Mono)..."
            job["subtext"] = "FFmpeg: 16kHz Mono 32k — صوت نظيف بدون فلاتر (100% من الكلام والتوقيت الحقيقي)"
            job["progress"] = 12

            slides_task = None
            if job.get("pdf_path"):
                slides_task = asyncio.to_thread(extract_compressed_slides, Path(job["pdf_path"]))

            extract_res = await extract_audio_chunks_ffmpeg(
                Path(job["media_path"]),
                chunks_dir,
                chunk_seconds=job["chunk_seconds"],
                optimize_cost=job["optimize_cost"],
                start_seconds=job.get("start_seconds"),
                end_seconds=job.get("end_seconds"),
            )
            audio_chunks = extract_res["chunks"]

            try:
                Path(job["media_path"]).unlink(missing_ok=True)
            except Exception:
                pass

            if slides_task:
                pdf_res = await slides_task
                job["slides_pages"] = pdf_res["pages"]
                job["slides_count"] = pdf_res["total_pages"]
                if pdf_res["empty_pages"] > 0:
                    job["warnings"].append(
                        f"يوجد {pdf_res['empty_pages']} سلايد بدون نص قابل للنسخ — تم الاعتماد فيها على شرح الدكتور."
                    )

            total_audio_mb = sum(p.stat().st_size for p in audio_chunks) / (1024 * 1024)
            opt_tag = "silenceremove + 1.25x" if extract_res["filter_applied"] else "standard 16kHz"
            _append_log(job, f"⚡ FFmpeg ({opt_tag}) -> {len(audio_chunks)} MP3 chunks ({total_audio_mb:.2f} MB).")

            job["chunks"] = [
                {"index": idx, "path": str(p), "status": "pending", "transcript": "", "error": ""}
                for idx, p in enumerate(audio_chunks)
            ]
            job["total_chunks"] = len(job["chunks"])
            job["done_chunks"] = 0
            job["progress"] = 22

        async with httpx.AsyncClient() as client:
            if stage in ("full", "retry_chunks"):
                job["status"] = "transcribing"
                job["headline"] = "جاري التفريغ التوربو بالتوازي..."
                job["subtext"] = f"معالجة {job['total_chunks']} مقطع صوتي على {job['active_keys_label']}"

                async def process_one(c_info: Dict[str, Any]) -> None:
                    try:
                        res = await turbo.transcribe_chunk_single_pass(
                            client,
                            Path(c_info["path"]),
                            c_info["index"],
                            job["total_chunks"],
                            chunk_seconds=job["chunk_seconds"],
                            start_offset_sec=job.get("start_seconds", 0),
                            filter_offtopic=job.get("filter_offtopic", False),
                            custom_notes=job.get("custom_notes", ""),
                            log_cb=lambda m: _append_log(job, m),
                        )
                        c_info["status"] = "done"
                        c_info["transcript"] = res["text"]
                        c_info["error"] = ""
                        job["actual_model"] = f"{res['actual_model']} ({res['label']})"
                    except Exception as exc:
                        c_info["status"] = "failed"
                        c_info["error"] = str(exc)
                        _append_log(job, f"❌ Chunk {c_info['index'] + 1} failed: {exc}")
                    finally:
                        done_count = sum(1 for c in job["chunks"] if c["status"] == "done")
                        job["done_chunks"] = done_count
                        job["progress"] = 22 + int((done_count / max(1, job["total_chunks"])) * 55)

                pending_chunks = [c for c in job["chunks"] if c["status"] != "done"]
                await asyncio.gather(*(process_one(c) for c in pending_chunks))

                failed_chunks = [c for c in job["chunks"] if c["status"] == "failed"]
                if failed_chunks:
                    job["status"] = "partial_failed"
                    job["headline"] = f"توقف مؤقت ({len(failed_chunks)} مقطع يحتاج إعادة)"
                    job["subtext"] = failed_chunks[0]["error"]
                    job["elapsed_seconds"] = round(time.perf_counter() - job["started_at"], 1)
                    return

                chunk_texts = [c["transcript"] for c in job["chunks"]]
                job["chunk_texts"] = chunk_texts
                job["full_transcript"] = "\n\n".join(chunk_texts)

            if job["mode"] == "strict_doctor":
                job["primary_markdown"] = job["full_transcript"]
                job["smart_data"] = None
            else:
                job["status"] = "formatting"
                job["progress"] = 84
                job["headline"] = "جاري بناء كروت الـ PDF الذكي (نوافذ 30 دقيقة بالتوازي)..."
                job["subtext"] = "بدون تكرار أو تهييس مع خريطة Key Points في النهاية"
                try:
                    smart_data = await turbo.build_smart_pdf_windowed(
                        client,
                        title=job["title"],
                        chunk_transcripts=job["chunk_texts"],
                        slides_pages=job.get("slides_pages", []),
                        chunk_seconds=job["chunk_seconds"],
                        custom_notes=job.get("custom_notes", ""),
                        log_cb=lambda m: _append_log(job, m),
                    )
                    job["smart_data"] = smart_data
                    job["primary_markdown"] = job["full_transcript"]
                    job["actual_model"] = smart_data["actual_model"]
                except Exception as exc:
                    job["status"] = "pdf_failed"
                    job["headline"] = "تم حفظ التفريغ بالكامل — اضغط لإكمال بناء الـ PDF فقط"
                    job["subtext"] = str(exc)
                    job["elapsed_seconds"] = round(time.perf_counter() - job["started_at"], 1)
                    _append_log(job, f"⚠️ PDF stage failed (transcript preserved): {exc}")
                    return

            CACHE.set(
                cache_key=job["cache_key"],
                title=job["title"],
                mode=job["mode"],
                primary_markdown=job["primary_markdown"],
                smart_data=job["smart_data"],
                full_transcript=job["full_transcript"],
                actual_model=job["actual_model"],
                total_chunks=job["total_chunks"],
                slides_count=job["slides_count"],
                warnings=job["warnings"],
            )

            job["elapsed_seconds"] = round(time.perf_counter() - job["started_at"], 1)
            job["progress"] = 100
            job["status"] = "completed"
            _append_log(job, f"✅ Completed & cached in {job['elapsed_seconds']}s!")

        shutil.rmtree(job_dir, ignore_errors=True)

    except Exception as exc:
        job["status"] = "error"
        job["headline"] = "حدث خطأ أثناء المعالجة"
        job["subtext"] = str(exc)
        job["elapsed_seconds"] = round(time.perf_counter() - job["started_at"], 1)
        _append_log(job, f"❌ Fatal error: {exc}")


@app.get("/")
async def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "version": "15.0",
        "audio_only_mode": True,
        "server_keys_configured": bool(ENV_GEMINI_API_KEY or ENV_BACKUP_GEMINI_API_KEY or ENV_OPENROUTER_API_KEY),
    }


@app.post("/api/jobs")
async def create_job(
    media: UploadFile = File(...),
    slides: Optional[UploadFile] = File(None),
    title: str = Form("شرح المحاضرة — MIA Study"),
    mode: str = Form("strict_doctor"),
    api_key: str = Form(""),
    backup_api_key: str = Form(""),
    openrouter_key: str = Form(""),
    model: str = Form(DEFAULT_MODEL),
    fallback_model: str = Form(FALLBACK_MODEL),
    chunk_seconds: int = Form(300),
    concurrency: int = Form(4),
    optimize_cost: bool = Form(False),
    bypass_cache: bool = Form(False),
    start_seconds: int = Form(0),
    end_seconds: int = Form(0),
    filter_offtopic: bool = Form(False),
    custom_notes: str = Form(""),
):
    is_audio, ext = _is_valid_audio_upload(media)
    if not is_audio:
        await media.close()
        raise HTTPException(
            status_code=400,
            detail="هذه النسخة مخصصة لملفات الصوت فقط (MP3, M4A, WAV, OGG, AAC). حوّل الفيديو إلى ملف صوتي أولاً ثم ارفعه.",
        )

    eff_key = api_key.strip() or ENV_GEMINI_API_KEY
    eff_backup = backup_api_key.strip() or ENV_BACKUP_GEMINI_API_KEY
    eff_or = openrouter_key.strip() or ENV_OPENROUTER_API_KEY

    job_id = f"job_{uuid.uuid4().hex[:10]}"
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    media_path = job_dir / f"input_audio{ext}"
    media_bytes, media_sha256 = await _stream_upload_and_hash(media, media_path)

    if media_bytes < 1024:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="ملف الصوت فارغ أو تالف.")

    pdf_path_str = ""
    pdf_sha256 = ""
    if slides and slides.filename:
        pdf_path = job_dir / "slides.pdf"
        _, pdf_sha256 = await _stream_upload_and_hash(slides, pdf_path)
        pdf_path_str = str(pdf_path)

    cache_key = LectureCacheManager.build_cache_key(
        media_sha256, pdf_sha256, mode, start_seconds, end_seconds, filter_offtopic, custom_notes
    )

    if not bypass_cache:
        cached = CACHE.get(cache_key)
        if cached:
            shutil.rmtree(job_dir, ignore_errors=True)
            elapsed = round(time.perf_counter() - t0, 2)
            JOBS[job_id] = {
                "job_id": job_id,
                "title": title or cached["title"],
                "mode": cached["mode"],
                "status": "completed",
                "cached": True,
                "headline": "تم الاسترجاع الفوري من الكاش (0 تكلفة) ⚡",
                "subtext": f"عدد مرات الاستفادة من الكاش: {cached['hit_count']}",
                "progress": 100,
                "total_chunks": cached["total_chunks"],
                "done_chunks": cached["total_chunks"],
                "slides_count": cached["slides_count"],
                "active_keys_label": "CACHE",
                "actual_model": f"CACHE HIT ({cached['actual_model']})",
                "started_at": t0,
                "elapsed_seconds": elapsed,
                "warnings": cached["warnings"],
                "logs": [f"[{time.strftime('%H:%M:%S')}] ⚡ SHA-256 Cache Hit! Served in {elapsed}s at $0 cost."],
                "primary_markdown": cached["primary_markdown"],
                "smart_data": cached["smart_data"],
                "full_transcript": cached["full_transcript"],
                "chunk_texts": [p for p in (cached["full_transcript"] or "").split("\n\n") if p.strip()],
            }
            return JSONResponse({"job_id": job_id, "cached": True})

    if not eff_key and not eff_backup and not eff_or:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(
            status_code=400,
            detail="يرجى إدخال مفتاح Google أو OpenRouter من زر (المفاتيح) أو ضبطه في متغيرات البيئة.",
        )

    JOBS[job_id] = {
        "job_id": job_id,
        "cache_key": cache_key,
        "cached": False,
        "job_dir": str(job_dir),
        "media_path": str(media_path),
        "pdf_path": pdf_path_str,
        "title": title,
        "mode": mode,
        "api_key": eff_key,
        "backup_api_key": eff_backup,
        "openrouter_key": eff_or,
        "active_keys_label": "جاري التحقق...",
        "model": model,
        "fallback_model": fallback_model,
        "chunk_seconds": max(60, min(600, chunk_seconds)),
        "concurrency": max(1, min(12, concurrency)),
        "optimize_cost": optimize_cost,
        "start_seconds": max(0, start_seconds),
        "end_seconds": max(0, end_seconds),
        "filter_offtopic": bool(filter_offtopic),
        "custom_notes": custom_notes,
        "status": "queued",
        "headline": "جاري بدء معالجة الصوت...",
        "subtext": f"تم استلام ملف الصوت ({media_bytes / (1024 * 1024):.1f} MB)",
        "progress": 8,
        "total_chunks": 0,
        "done_chunks": 0,
        "slides_count": 0,
        "slides_pages": [],
        "actual_model": model,
        "started_at": t0,
        "elapsed_seconds": 0.0,
        "chunks": [],
        "chunk_texts": [],
        "full_transcript": "",
        "primary_markdown": "",
        "smart_data": None,
        "warnings": [],
        "logs": [f"[{time.strftime('%H:%M:%S')}] Uploaded audio {media.filename} ({media_bytes / (1024 * 1024):.1f} MB)"],
    }

    asyncio.create_task(_run_job_pipeline(job_id, stage="full"))
    return JSONResponse({"job_id": job_id, "cached": False})


@app.post("/api/jobs/{job_id}/retry")
async def retry_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    for c in job["chunks"]:
        if c["status"] == "failed":
            c["status"] = "pending"
    job["status"] = "transcribing"
    asyncio.create_task(_run_job_pipeline(job_id, stage="retry_chunks"))
    return JSONResponse({"status": "retrying"})


@app.post("/api/jobs/{job_id}/resume-pdf")
async def resume_pdf_only(job_id: str):
    job = JOBS.get(job_id)
    if not job or not job.get("chunk_texts"):
        raise HTTPException(status_code=404, detail="لا يوجد تفريغ محفوظ لهذه المهمة")
    job["mode"] = "smart_pdf"
    job["status"] = "formatting"
    job["progress"] = 84
    job["headline"] = "جاري تحويل التفريغ إلى PDF المذاكرة الذكي..."
    job["subtext"] = "بناء الكروت + ببساطة + MCQ + خريطة Key Points بدون إعادة تفريغ الصوت"
    asyncio.create_task(_run_job_pipeline(job_id, stage="resume_pdf"))
    return JSONResponse({"status": "resuming_pdf"})


@app.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    elapsed = (
        job["elapsed_seconds"]
        if job["status"] in ("completed", "error", "partial_failed", "pdf_failed")
        else round(time.perf_counter() - job["started_at"], 1)
    )

    return JSONResponse(
        {
            "job_id": job["job_id"],
            "title": job["title"],
            "mode": job["mode"],
            "status": job["status"],
            "cached": job.get("cached", False),
            "headline": job["headline"],
            "subtext": job["subtext"],
            "progress": job["progress"],
            "total_chunks": job["total_chunks"],
            "done_chunks": job["done_chunks"],
            "slides_count": job["slides_count"],
            "active_keys_label": job.get("active_keys_label", "0"),
            "actual_model": job["actual_model"],
            "elapsed_seconds": elapsed,
            "warnings": job["warnings"],
            "logs": job["logs"],
            "primary_markdown": job["primary_markdown"] if job["status"] == "completed" else "",
            "smart_data": job["smart_data"] if job["status"] == "completed" else None,
            "full_transcript": job["full_transcript"] if job["status"] == "completed" else "",
        }
    )


if __name__ == "__main__":
    import uvicorn
    print(f"\n🚀 MIA Study Pro v15 running at: http://localhost:{PORT}\n")
    uvicorn.run("backend.app:app", host="0.0.0.0", port=PORT, reload=False)
