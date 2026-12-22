# MIA Study — Pro Audio Lecture Studio (v13 GitHub-Ready)

نسخة احترافية مفصولة بالكامل (**Backend + Frontend**) ومُحصّنة ضد توقف السيرفرات أو ضغط الـ API.

## أبرز التحسينات في v13
- **مقاومة ضغط السيرفرات (`backend/llm_engine.py`):** 3 دورات إعادة محاولة مع `Exponential Backoff + Jitter` وتوزيع تلقائي بين `Google-1`, `Google-2`, و`OpenRouter`، مع استبدال الموديل الملغي بـ `gemini-3.5-flash-lite` وضبط التوازي الافتراضي على `4`.
- **حماية كاملة من ضياع الشغل (`backend/app.py` + `frontend/js/main.js`):**
  - زر **إعادة المقاطع الفاشلة فقط** (`/api/jobs/{id}/retry`).
  - زر **إكمال بناء الـ PDF فقط بدون إعادة التفريغ** (`/api/jobs/{id}/resume-pdf`).
- **جودة صوت مثالية `16kHz Mono MP3 32k` + قص صمت + تسريع `1.25x`** (`backend/media_processor.py`).
- **مفاتيح مخفية 100%** للرفع الآمن على GitHub + عدّاد حي للمفاتيح النشطة في الواجهة.
