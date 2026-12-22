import asyncio
import base64
import json
import random
import re
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable
import httpx

from backend.prompts import (
    SINGLE_PASS_STRICT_PROMPT,
    SINGLE_PASS_FILTERED_PROMPT,
    SMART_WINDOW_JSON_PROMPT,
    KEYPOINTS_JSON_PROMPT,
)


def sanitize_clean_text(raw: str) -> str:
    txt = str(raw or "")
    txt = re.sub(r"\$\$([\s\S]*?)\$\$", lambda m: m.group(1).strip(), txt)
    txt = re.sub(r"\$([^$\n]+?)\$", lambda m: m.group(1).strip(), txt)
    txt = re.sub(r"\\rightarrow|\\to", "→", txt)
    txt = re.sub(r"\\leftarrow", "←", txt)
    txt = re.sub(r"\\geq", "≥", txt)
    txt = re.sub(r"\\leq", "≤", txt)
    txt = re.sub(r"\\[a-zA-Z]+", " ", txt)
    return re.sub(r"\n{3,}", "\n\n", txt).strip()


def _parse_json_safe(raw: str) -> Dict[str, Any]:
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end != -1 and end > start:
        txt = txt[start : end + 1]
    return json.loads(txt)


class MultiProviderTurboClient:
    """
    محرك مقاوم للضغط (Resilient Multi-Provider Engine):
    - يوزع الطلبات بالتوازي (Round-Robin + Failover) بين Google-1 و Google-2 و OpenRouter.
    - يتعامل مع ضغط السيرفرات اللحظي (503 / 429) بـ Exponential Backoff + Jitter بدل ما يقع.
    - يقسّم المحاضرات الطويلة إلى نوافذ (~30 دقيقة بالتوازي) لمنع التهييس أو التكرار.
    """

    def __init__(
        self,
        api_key: str = "",
        backup_api_key: str = "",
        openrouter_key: str = "",
        model: str = "gemini-2.5-flash",
        fallback_model: str = "gemini-3.5-flash-lite",
        concurrency: int = 4,
    ):
        self.providers = []
        if api_key.strip():
            self.providers.append({"type": "google", "key": api_key.strip(), "label": "Google-1"})
        if backup_api_key.strip() and backup_api_key.strip() != api_key.strip():
            self.providers.append({"type": "google", "key": backup_api_key.strip(), "label": "Google-2"})
        if openrouter_key.strip():
            self.providers.append({"type": "openrouter", "key": openrouter_key.strip(), "label": "OpenRouter"})
        if not self.providers:
            raise ValueError("يرجى إدخال مفتاح Google أو OpenRouter واحد على الأقل.")

        self.models = [model]
        if fallback_model and fallback_model not in self.models:
            self.models.append(fallback_model)

        self.semaphore = asyncio.Semaphore(max(1, min(12, concurrency)))

    def active_labels(self) -> List[str]:
        return [p["label"] for p in self.providers]

    def _routes_for_slot(self, slot: int) -> List[Dict[str, str]]:
        n = len(self.providers)
        rotated = [self.providers[(i + slot) % n] for i in range(n)]
        routes = []
        for m in self.models:
            for p in rotated:
                routes.append({**p, "model": m})
        return routes

    async def _call_unified(
        self,
        client: httpx.AsyncClient,
        system_prompt: str,
        user_text: str,
        audio_b64: Optional[str] = None,
        audio_format: str = "mp3",
        max_tokens: int = 4096,
        temperature: float = 0.05,
        json_mode: bool = False,
        slot: int = 0,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        routes = self._routes_for_slot(slot)
        last_err: Optional[Exception] = None

        # Up to 3 resilient passes with exponential backoff for 503/429 high-demand spikes
        for pass_idx in range(3):
            for route in routes:
                try:
                    if route["type"] == "google":
                        parts = []
                        if audio_b64:
                            parts.append({"inlineData": {"mimeType": f"audio/{audio_format}", "data": audio_b64}})
                        parts.append({"text": user_text})
                        url = (
                            f"https://generativelanguage.googleapis.com/v1beta/models/"
                            f"{route['model']}:generateContent?key={route['key']}"
                        )
                        gen_cfg: Dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
                        if json_mode:
                            gen_cfg["responseMimeType"] = "application/json"

                        resp = await client.post(
                            url,
                            json={
                                "systemInstruction": {"parts": [{"text": system_prompt}]},
                                "contents": [{"role": "user", "parts": parts}],
                                "generationConfig": gen_cfg,
                            },
                            timeout=90.0,
                        )
                        data = resp.json() if resp.content else {}
                        if resp.status_code >= 400:
                            raise RuntimeError(data.get("error", {}).get("message") or f"HTTP {resp.status_code}")
                        cand = (data.get("candidates") or [{}])[0]
                        text = "".join(p.get("text", "") for p in (cand.get("content", {}).get("parts") or [])).strip()
                        actual_model = data.get("modelVersion") or route["model"]
                        finish_reason = cand.get("finishReason", "STOP")
                    else:
                        or_model = route["model"] if "/" in route["model"] else f"google/{route['model']}"
                        content: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
                        if audio_b64:
                            content.insert(0, {"type": "input_audio", "input_audio": {"data": audio_b64, "format": audio_format}})
                        body: Dict[str, Any] = {
                            "model": or_model,
                            "temperature": temperature,
                            "max_tokens": max_tokens,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": content},
                            ],
                        }
                        if json_mode:
                            body["response_format"] = {"type": "json_object"}
                        resp = await client.post(
                            "https://openrouter.ai/api/v1/chat/completions",
                            headers={
                                "Authorization": f"Bearer {route['key']}",
                                "HTTP-Referer": "https://mia-study.local",
                                "X-Title": "MIA Study Pro",
                            },
                            json=body,
                            timeout=90.0,
                        )
                        data = resp.json() if resp.content else {}
                        if resp.status_code >= 400:
                            raise RuntimeError(data.get("error", {}).get("message") or f"HTTP {resp.status_code}")
                        choice = (data.get("choices") or [{}])[0]
                        text = (choice.get("message", {}).get("content") or "").strip()
                        actual_model = data.get("model") or or_model
                        finish_reason = choice.get("finish_reason", "stop")

                    if not text:
                        raise RuntimeError(f"Empty response ({finish_reason})")
                    return {
                        "text": text if json_mode else sanitize_clean_text(text),
                        "finish_reason": finish_reason,
                        "actual_model": actual_model,
                        "label": route["label"],
                    }
                except Exception as exc:
                    last_err = exc
                    if log_cb:
                        log_cb(f"Retry pass {pass_idx + 1} ({route['label']}/{route['model']}): {exc}")
                    delay = (1.2 * (pass_idx + 1)) + random.uniform(0.2, 0.8)
                    await asyncio.sleep(delay)

        raise RuntimeError(str(last_err or "فشل الاتصال بجميع المزودين"))

    @staticmethod
    def _fmt_mmss(total_sec: int) -> str:
        m, s = divmod(max(0, int(total_sec)), 60)
        return f"{m:02d}:{s:02d}"

    async def transcribe_chunk_single_pass(
        self,
        client: httpx.AsyncClient,
        chunk_path: Path,
        index: int,
        total: int,
        chunk_seconds: int = 180,
        start_offset_sec: int = 0,
        filter_offtopic: bool = False,
        custom_notes: str = "",
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        async with self.semaphore:
            raw_bytes = await asyncio.to_thread(chunk_path.read_bytes)
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            chosen_prompt = SINGLE_PASS_FILTERED_PROMPT if filter_offtopic else SINGLE_PASS_STRICT_PROMPT
            notes_line = f"\nUSER NOTE FOR THIS LECTURE: {custom_notes.strip()}" if custom_notes.strip() else ""
            t_start = start_offset_sec + (index * chunk_seconds)
            t_end = t_start + chunk_seconds
            time_badge = f"[{self._fmt_mmss(t_start)} – {self._fmt_mmss(t_end)}]"
            res = await self._call_unified(
                client,
                system_prompt=chosen_prompt,
                user_text=(
                    f"Transcribe EVERY SINGLE WORD of part {index + 1}/{total} (Time Window: {time_badge}) "
                    'verbatim on the speaker\'s tongue ("على لساني") without omitting a single word. '
                    f"Organize into clear headings (`## Title {time_badge}`), short paragraphs, and bullet points (`-`). "
                    f"NEVER transliterate English medical terms into Arabic.{notes_line}"
                ),
                audio_b64=b64,
                audio_format="mp3",
                max_tokens=8192,
                temperature=0.05,
                slot=index,
                log_cb=log_cb,
            )
            if log_cb:
                log_cb(f"✅ Chunk {index + 1}/{total} done ({round(len(raw_bytes)/1024)} KB) via {res['label']}")
            return res

    async def build_smart_pdf_windowed(
        self,
        client: httpx.AsyncClient,
        title: str,
        chunk_transcripts: List[str],
        slides_pages: List[str],
        chunk_seconds: int = 180,
        custom_notes: str = "",
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        chunks_per_window = max(1, int(round(1800 / max(30, chunk_seconds))))
        windows = [
            chunk_transcripts[i : i + chunks_per_window]
            for i in range(0, len(chunk_transcripts), chunks_per_window)
        ]
        total_windows = len(windows)
        if log_cb:
            log_cb(f"🧠 Building Smart PDF across {total_windows} parallel window(s) (~30 min each)...")

        slides_per_win = max(1, (len(slides_pages) + total_windows - 1) // total_windows) if slides_pages else 0

        async def process_window(w_idx: int, w_chunks: List[str]) -> List[Dict[str, Any]]:
            w_transcript = "\n\n".join(w_chunks)
            if slides_pages:
                s_start = w_idx * slides_per_win
                s_end = min(len(slides_pages), (w_idx + 1) * slides_per_win + 2)
                w_slides = "\n".join(slides_pages[s_start:s_end])
            else:
                w_slides = "No slides provided. Organize based strictly on the doctor's spoken topics."

            notes_block = f"\nUSER CUSTOM INSTRUCTIONS:\n{custom_notes.strip()}\n" if custom_notes.strip() else ""
            user_prompt = (
                f"LECTURE TITLE: {title}\n"
                f"WINDOW: {w_idx + 1} of {total_windows}\n"
                f"{notes_block}\n"
                f"RELEVANT SLIDES:\n{w_slides}\n\n"
                f"DOCTOR TRANSCRIPT FOR THIS WINDOW:\n{w_transcript[:36000]}"
            )
            async with self.semaphore:
                res = await self._call_unified(
                    client,
                    system_prompt=SMART_WINDOW_JSON_PROMPT,
                    user_text=user_prompt,
                    max_tokens=6144,
                    temperature=0.15,
                    json_mode=True,
                    slot=w_idx,
                    log_cb=log_cb,
                )
            parsed = _parse_json_safe(res["text"])
            cards = parsed.get("cards") or []
            if log_cb:
                log_cb(f"📘 Window {w_idx + 1}/{total_windows} generated {len(cards)} clean cards via {res['label']}")
            return cards

        window_results = await asyncio.gather(
            *(process_window(idx, w) for idx, w in enumerate(windows))
        )

        merged_cards: List[Dict[str, Any]] = []
        seen_titles = set()
        for card_list in window_results:
            for card in card_list:
                norm_t = re.sub(r"\s+", " ", str(card.get("title_ar", "")).strip().lower())
                if norm_t and norm_t in seen_titles:
                    continue
                if norm_t:
                    seen_titles.add(norm_t)
                card["slide_label"] = f"Part {len(merged_cards) + 1:02d}"
                merged_cards.append(card)

        compact_summary = "\n".join(
            f"- {c.get('title_ar', '')}: " + " | ".join((c.get("doctor_bullets_ar") or [])[:3])
            for c in merged_cards
        )
        kp_res = await self._call_unified(
            client,
            system_prompt=KEYPOINTS_JSON_PROMPT,
            user_text=f"LECTURE TITLE: {title}\n\nCOVERED TOPICS:\n{compact_summary[:24000]}",
            max_tokens=2048,
            temperature=0.1,
            json_mode=True,
            slot=0,
            log_cb=log_cb,
        )
        kp_parsed = _parse_json_safe(kp_res["text"])
        key_points = kp_parsed.get("key_points") or []

        return {
            "title": title,
            "cards": merged_cards,
            "key_points": key_points,
            "windows_count": total_windows,
            "actual_model": kp_res["actual_model"],
        }
