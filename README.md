# MIA Study — Pro Audio Lecture Studio (v15 Stable GitHub-Ready)

نسخة مستقرة ومُختبرة فعلياً على **Render Free (0.1 CPU / 512MB RAM)** بدون فقدان أي كلمة من كلام الدكتور.

## أبرز التحسينات في v15
- **حماية 100% من ضياع الكلام (`backend/media_processor.py`):** إزالة فلاتر `silenceremove` و `atempo` بالكامل والاعتماد على صوت نظيف `16kHz Mono MP3 32k` لضمان استرجاع ~100% من الكلمات، ووضوح المصطلحات الإنجليزية، ودقة التوقيتات الحقيقية `[MM:SS – MM:SS]`.
- **إعدادات التوازن المثالي (`backend/app.py` + `llm_engine.py`):** `chunk_seconds=300`، `concurrency=4`، `timeout=90.0`، `max_tokens=8192`، مع `gemini-3.5-flash-lite` كأساسي و `gemini-3.8-flash` كاحتياطي.
- **عزل تلقائي للمصطلحات الإنجليزية (`frontend/js/renderer.js`):** `<bdi dir="ltr">` لمنع انقلاب الأقواس وتداخل العربي مع الإنجليزي في الطباعة كـ PDF.
- **تحويل اختياري إلى Smart PDF:** يبدأ بالتفريغ السريع أولاً، وبعدها يظهر خيار التحويل إلى Smart PDF بدون إعادة تفريغ الصوت.
