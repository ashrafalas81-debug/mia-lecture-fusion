function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, m => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[m]));
}

/**
 * Wraps English terms, medical acronyms, and numeric ranges in <bdi dir="ltr">
 * so RTL Arabic paragraphs and PDF printouts NEVER flip parentheses or scramble word order.
 */
function isolateBidiText(escapedStr) {
  // Match English words/phrases (with optional hyphens, slashes, numbers, units, or parenthesized acronyms)
  return escapedStr.replace(
    /(\b[A-Za-z][A-Za-z0-9\-/+.,:%]*(?:\s+[A-Za-z0-9][A-Za-z0-9\-/+.,:%]*)*\b|\b\d+(?:\.\d+)?(?:\s*(?:to|-|–|\/)\s*\d+(?:\.\d+)?)?\s*(?:%|ml|mg|cm|mm|Fr|Hz|kHz|s|min|hr|hrs)\b)/g,
    '<bdi dir="ltr" class="en-term">$1</bdi>'
  );
}

function formatArRich(str) {
  return isolateBidiText(escapeHtml(str));
}

function applyBidiToHtmlTree(rootEl) {
  const walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, null);
  const textNodes = [];
  let node;
  while ((node = walker.nextNode())) {
    if (!node.nodeValue || !/[A-Za-z0-9]/.test(node.nodeValue)) continue;
    const parent = node.parentElement;
    if (!parent || parent.closest('bdi, code, pre, .slide-en-box, .mcq-q, .mcq-options')) continue;
    textNodes.push(node);
  }
  for (const tn of textNodes) {
    const html = isolateBidiText(escapeHtml(tn.nodeValue));
    if (html !== escapeHtml(tn.nodeValue)) {
      const span = document.createElement('span');
      span.innerHTML = html;
      tn.parentNode.replaceChild(span, tn);
    }
  }
}

export function renderSmartPdfDocument(container, jobData) {
  const smart = jobData.smart_data;
  if (!smart || !Array.isArray(smart.cards)) {
    renderStrictMarkdown(container, jobData);
    return;
  }

  const cardsHtml = smart.cards.map((card, idx) => {
    const enPoints = (card.slide_points_en || [])
      .map(p => `<li>${escapeHtml(p)}</li>`).join('');
    const docBullets = (card.doctor_bullets_ar || [])
      .map(b => `<li>${formatArRich(b)}</li>`).join('');
    const mcq = card.mcq || {};
    const optsHtml = (mcq.options_en || [])
      .map(o => `<div class="mcq-opt">${escapeHtml(o)}</div>`).join('');

    return `
      <article class="slide-card">
        <div class="slide-header">
          <span class="slide-num" dir="ltr">${escapeHtml(card.slide_label || `Part ${idx + 1}`)}</span>
          <h2 class="slide-title">${formatArRich(card.title_ar || '')}</h2>
        </div>

        ${enPoints ? `
          <div class="slide-en-box" dir="ltr">
            <span class="slide-en-label">Slide Core Points</span>
            <ul>${enPoints}</ul>
          </div>
        ` : ''}

        <div class="section-mini-title">🎙️ كلام الدكتور:</div>
        <ul class="doctor-list">${docBullets}</ul>

        ${card.simply_ar ? `
          <div class="simple-box">
            <div class="simple-title">💡 ببساطة</div>
            <p>${formatArRich(card.simply_ar)}</p>
          </div>
        ` : ''}

        ${mcq.question_en ? `
          <div class="mcq-box">
            <div class="mcq-head">
              <span class="mcq-badge" dir="ltr">Quick Check • MCQ ${idx + 1}</span>
              <button type="button" class="mcq-toggle-btn">إظهار الإجابة</button>
            </div>
            <p class="mcq-q" dir="ltr">${escapeHtml(mcq.question_en)}</p>
            <div class="mcq-options" dir="ltr">${optsHtml}</div>
            <div class="mcq-answer">
              <strong>الإجابة الصحيحة: <bdi dir="ltr">${escapeHtml(mcq.correct_letter || '')}</bdi></strong>
              ${mcq.rationale_ar ? ` — ${formatArRich(mcq.rationale_ar)}` : ''}
            </div>
          </div>
        ` : ''}
      </article>
    `;
  }).join('');

  const kpHtml = (smart.key_points || []).map((kp, idx) => `
    <div class="kp-step">
      <div class="kp-num">${idx + 1}</div>
      <div><strong>${formatArRich(kp.title_ar || '')}:</strong> ${formatArRich(kp.detail_ar || '')}</div>
    </div>
  `).join('');

  container.innerHTML = `
    <header class="lecture-hero">
      <span class="hero-badge" dir="ltr">MIA Study • Smart Lecture PDF</span>
      <h1 class="hero-title">${formatArRich(jobData.title)}</h1>
      <div class="hero-meta">
        <span class="hero-chip">📑 ${smart.cards.length} أجزاء منظمة</span>
        <span class="hero-chip" dir="ltr">⏱️ ${jobData.elapsed_seconds}s</span>
        ${smart.windows_count ? `<span class="hero-chip">⚡ ${smart.windows_count} نوافذ معالجة</span>` : ''}
      </div>
    </header>

    ${cardsHtml}

    ${kpHtml ? `
      <section class="keypoints-card">
        <div class="kp-header">
          <span style="font-size:1.4rem;">🎯</span>
          <div>
            <h2>أهم معلومات الدكتور (<bdi dir="ltr">Key Points</bdi>)</h2>
            <span style="font-size:0.84rem; color:var(--text-muted);">مرتبة بتسلسل منطقي للمراجعة السريعة</span>
          </div>
        </div>
        <div class="kp-timeline">${kpHtml}</div>
      </section>
    ` : ''}
  `;

  container.querySelectorAll('.mcq-toggle-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const ans = btn.closest('.mcq-box').querySelector('.mcq-answer');
      const shown = ans.classList.toggle('visible');
      btn.textContent = shown ? 'إخفاء الإجابة' : 'إظهار الإجابة';
    });
  });
}

export function renderStrictMarkdown(container, jobData) {
  const html = window.marked
    ? window.marked.parse(jobData.primary_markdown || '')
    : `<pre style="white-space:pre-wrap;">${escapeHtml(jobData.primary_markdown || '')}</pre>`;
  container.innerHTML = `
    <header class="lecture-hero">
      <span class="hero-badge" dir="ltr">MIA Study • Verbatim Doctor Speech</span>
      <h1 class="hero-title">${formatArRich(jobData.title)}</h1>
      <div class="hero-meta">
        <span class="hero-chip">🎙️ كلامك على لسانك (طبق الأصل)</span>
        <span class="hero-chip" dir="ltr">⏱️ ${jobData.elapsed_seconds}s</span>
      </div>
    </header>
    <div class="strict-reader" id="strictReaderBody">${html}</div>
  `;
  const readerBody = container.querySelector('#strictReaderBody');
  if (readerBody) {
    readerBody.querySelectorAll('h2, h3').forEach(h => {
      h.innerHTML = h.innerHTML.replace(
        /\[(\d{2}:\d{2}\s*[–-]\s*\d{2}:\d{2})\]/g,
        '<span class="time-badge" dir="ltr">⏱ $1</span>'
      );
    });
    applyBidiToHtmlTree(readerBody);
  }
}
