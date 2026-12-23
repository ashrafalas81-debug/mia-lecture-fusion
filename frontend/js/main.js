import { submitLectureJob, fetchJobStatus, retryJobChunks, resumePdfOnly } from './api.js';
import { renderSmartPdfDocument, renderStrictMarkdown } from './renderer.js';

const AUDIO_EXT_RE = /\.(mp3|m4a|wav|ogg|opus|aac|wma|flac|webm|amr|3gp)$/i;

let activeJobId = null;
let lastJobData = null;
let pollHandle = null;
let allMcqShown = false;
let currentDisplayView = 'strict_doctor';

function isAudioFile(file) {
  if (!file) return false;
  if (file.type && file.type.startsWith('audio/')) return true;
  return AUDIO_EXT_RE.test(file.name || '');
}

function loadSavedKeys() {
  try {
    const k1 = localStorage.getItem('mia_gemini_key');
    if (k1) document.getElementById('apiKey').value = k1;
    const k2 = localStorage.getItem('mia_gemini_backup_key');
    if (k2) document.getElementById('backupApiKey').value = k2;
    const k3 = localStorage.getItem('mia_openrouter_key');
    if (k3) document.getElementById('openRouterKey').value = k3;
  } catch (_) {}
}

function saveKeys() {
  try {
    const k1 = document.getElementById('apiKey').value.trim();
    const k2 = document.getElementById('backupApiKey').value.trim();
    const k3 = document.getElementById('openRouterKey').value.trim();
    if (k1) localStorage.setItem('mia_gemini_key', k1); else localStorage.removeItem('mia_gemini_key');
    if (k2) localStorage.setItem('mia_gemini_backup_key', k2); else localStorage.removeItem('mia_gemini_backup_key');
    if (k3) localStorage.setItem('mia_openrouter_key', k3); else localStorage.removeItem('mia_openrouter_key');
  } catch (_) {}
}

function openModal(id) { document.getElementById(id)?.classList.add('open'); }
function closeModal(id) { document.getElementById(id)?.classList.remove('open'); }

function goToStep(stepNum) {
  if (stepNum === 3 && !lastJobData) return;
  document.querySelectorAll('.view-section').forEach((el, idx) => el.classList.toggle('active', idx + 1 === stepNum));
  for (let i = 1; i <= 3; i++) {
    const nav = document.getElementById(`stepNav${i}`);
    nav.classList.remove('active', 'done');
    if (i < stepNum) nav.classList.add('done');
    else if (i === stepNum) nav.classList.add('active');
  }
}

function handleFileSelect(type) {
  const input = document.getElementById(type === 'audio' ? 'audioFile' : 'pdfFile');
  const file = input.files[0];
  if (!file) return;

  if (type === 'audio' && !isAudioFile(file)) {
    input.value = '';
    alert('الرجاء اختيار ملف صوتي فقط (MP3, M4A, WAV, OGG, AAC). لو الملف فيديو، حوّله لصوت أولاً.');
    return;
  }

  const badge = document.getElementById(type === 'audio' ? 'audioFileName' : 'pdfFileName');
  const dz = document.getElementById(type === 'audio' ? 'audioDropzone' : 'pdfDropzone');
  badge.textContent = `${file.name} (${(file.size / 1048576).toFixed(1)} MB)`;
  badge.style.display = 'inline-block';
  dz.classList.add('has-file');

  if (type === 'audio') {
    const titleInput = document.getElementById('lectureTitle');
    if (!titleInput.value.trim() || titleInput.value === 'شرح المحاضرة — MIA Study') {
      titleInput.value = file.name.replace(/\.[^/.]+$/, '').replace(/[_-]+/g, ' ');
    }
  }
}

function renderActiveResultView() {
  if (!lastJobData) return;
  const container = document.getElementById('resultContainer');
  const hasSmart = Boolean(lastJobData.smart_data && Array.isArray(lastJobData.smart_data.cards));
  const upgradeBanner = document.getElementById('upgradeBanner');
  const switchBtn = document.getElementById('switchViewBtn');
  const toggleMcqBtn = document.getElementById('toggleAllMcqBtn');

  if (currentDisplayView === 'smart_pdf' && hasSmart) {
    renderSmartPdfDocument(container, lastJobData);
    upgradeBanner.style.display = 'none';
    toggleMcqBtn.style.display = 'inline-flex';
    switchBtn.style.display = 'inline-flex';
    switchBtn.textContent = '📄 عرض التفريغ الأصلي بالتوقيت';
  } else {
    renderStrictMarkdown(container, lastJobData);
    toggleMcqBtn.style.display = 'none';
    upgradeBanner.style.display = hasSmart ? 'none' : 'flex';
    if (hasSmart) {
      switchBtn.style.display = 'inline-flex';
      switchBtn.textContent = '✨ عرض الـ Smart PDF';
    } else {
      switchBtn.style.display = 'none';
    }
  }
}

async function startWorkflow() {
  const audioInput = document.getElementById('audioFile').files[0];
  const pdfInput = document.getElementById('pdfFile').files[0];
  if (!audioInput) { alert('اختر ملف الصوت (ريكورد / MP3 / M4A) أولاً.'); return; }
  if (!isAudioFile(audioInput)) { alert('الملف المختار ليس ملف صوتي. حوّله لصوت أولاً.'); return; }

  saveKeys();
  goToStep(2);
  document.getElementById('spinnerRing').style.display = 'block';
  document.getElementById('retryFailedBtn').style.display = 'none';
  document.getElementById('resumePdfBtn').style.display = 'none';
  document.getElementById('progressBar').style.width = '6%';
  document.getElementById('statChunks').textContent = '0 / 0';
  document.getElementById('statKeys').textContent = '...';
  document.getElementById('statTime').textContent = '0.0s';
  document.getElementById('logBox').innerHTML = '';

  const sizeMB = audioInput.size / (1024 * 1024);
  document.getElementById('procHeadline').textContent = 'جاري رفع ملف الصوت بسرعة...';
  document.getElementById('procSubtext').textContent = `${audioInput.name} (${sizeMB.toFixed(1)} MB)`;

  const form = new FormData();
  form.append('media', audioInput);
  if (pdfInput) form.append('slides', pdfInput);
  form.append('title', document.getElementById('lectureTitle').value.trim() || 'شرح المحاضرة');
  form.append('mode', 'strict_doctor'); // Always fast verbatim first!
  form.append('api_key', document.getElementById('apiKey').value.trim());
  form.append('backup_api_key', document.getElementById('backupApiKey').value.trim());
  form.append('openrouter_key', document.getElementById('openRouterKey').value.trim());
  form.append('model', document.getElementById('modelName').value);
  form.append('fallback_model', document.getElementById('fallbackModelName').value);
  form.append('chunk_seconds', document.getElementById('chunkSec').value || '300');
  form.append('optimize_cost', 'false');
  form.append('concurrency', document.getElementById('concurrency').value || '4');
  form.append('start_seconds', document.getElementById('startSec').value || '0');
  form.append('end_seconds', document.getElementById('endSec').value || '0');
  form.append('filter_offtopic', document.getElementById('filterOfftopic').checked ? 'true' : 'false');
  form.append('custom_notes', document.getElementById('customNotes').value.trim());

  try {
    const res = await submitLectureJob(form, ({ pct, loadedMB, totalMB }) => {
      document.getElementById('procSubtext').textContent =
        `جاري رفع الصوت: ${loadedMB.toFixed(1)} / ${totalMB.toFixed(1)} MB (${pct}%)`;
      document.getElementById('progressBar').style.width = `${Math.max(8, Math.round(pct * 0.25))}%`;
    });
    activeJobId = res.job_id;
    startPolling();
  } catch (err) {
    document.getElementById('spinnerRing').style.display = 'none';
    document.getElementById('procHeadline').textContent = 'تعذّر بدء المعالجة';
    document.getElementById('procSubtext').textContent = err.message;
  }
}

async function triggerSmartPdfUpgrade() {
  if (!activeJobId) return;
  goToStep(2);
  document.getElementById('spinnerRing').style.display = 'block';
  document.getElementById('retryFailedBtn').style.display = 'none';
  document.getElementById('resumePdfBtn').style.display = 'none';
  document.getElementById('procHeadline').textContent = 'جاري تحويل التفريغ إلى PDF المذاكرة الذكي...';
  document.getElementById('procSubtext').textContent = 'بناء الكروت + ببساطة + MCQ + خريطة Key Points';
  document.getElementById('progressBar').style.width = '84%';
  try {
    await resumePdfOnly(activeJobId);
    startPolling();
  } catch (err) {
    document.getElementById('spinnerRing').style.display = 'none';
    document.getElementById('procHeadline').textContent = 'تعذّر بدء التحويل';
    document.getElementById('procSubtext').textContent = err.message;
  }
}

function startPolling() {
  clearInterval(pollHandle);
  pollHandle = setInterval(async () => {
    if (!activeJobId) return;
    try {
      const data = await fetchJobStatus(activeJobId);
      lastJobData = data;

      document.getElementById('procHeadline').textContent = data.headline;
      document.getElementById('procSubtext').textContent = data.subtext;
      document.getElementById('progressBar').style.width = `${data.progress}%`;
      document.getElementById('statChunks').textContent = `${data.done_chunks} / ${data.total_chunks}`;
      document.getElementById('statActualModel').textContent = data.actual_model;
      document.getElementById('statKeys').textContent = data.active_keys_label || '0';
      document.getElementById('statTime').textContent = `${data.elapsed_seconds}s`;

      const logBox = document.getElementById('logBox');
      logBox.innerHTML = (data.logs || []).map(l => `<div>${l}</div>`).join('');
      logBox.scrollTop = logBox.scrollHeight;

      if (data.status === 'completed') {
        clearInterval(pollHandle);
        currentDisplayView = (data.mode === 'smart_pdf' && data.smart_data) ? 'smart_pdf' : 'strict_doctor';
        renderActiveResultView();
        goToStep(3);
      } else if (data.status === 'partial_failed' || data.status === 'pdf_failed' || data.status === 'error') {
        clearInterval(pollHandle);
        document.getElementById('spinnerRing').style.display = 'none';
        document.getElementById('logBox').style.display = 'block';
        if (data.status === 'partial_failed') {
          document.getElementById('retryFailedBtn').style.display = 'inline-flex';
        }
        if (data.status === 'pdf_failed') {
          document.getElementById('resumePdfBtn').style.display = 'inline-flex';
        }
      }
    } catch (_) {}
  }, 600);
}

function bindUI() {
  loadSavedKeys();
  document.documentElement.style.setProperty('--base-size', '18px');

  document.getElementById('keysBtn').addEventListener('click', () => openModal('keysModal'));
  document.getElementById('settingsBtn').addEventListener('click', () => openModal('settingsModal'));
  document.getElementById('saveKeysCloseBtn').addEventListener('click', () => { saveKeys(); closeModal('keysModal'); });
  document.getElementById('saveSettingsCloseBtn').addEventListener('click', () => closeModal('settingsModal'));

  document.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => closeModal(b.getAttribute('data-close'))));
  document.querySelectorAll('.modal-backdrop').forEach(b => b.addEventListener('click', e => { if (e.target === b) closeModal(b.id); }));
  document.querySelectorAll('.step-item[data-step]').forEach(s => s.addEventListener('click', () => goToStep(parseInt(s.getAttribute('data-step'), 10))));

  document.getElementById('audioFile').addEventListener('change', () => handleFileSelect('audio'));
  document.getElementById('pdfFile').addEventListener('change', () => handleFileSelect('pdf'));
  document.getElementById('startBtn').addEventListener('click', startWorkflow);
  document.getElementById('upgradeToSmartBtn').addEventListener('click', triggerSmartPdfUpgrade);
  document.getElementById('resumePdfBtn').addEventListener('click', triggerSmartPdfUpgrade);

  document.getElementById('switchViewBtn').addEventListener('click', () => {
    currentDisplayView = currentDisplayView === 'smart_pdf' ? 'strict_doctor' : 'smart_pdf';
    renderActiveResultView();
  });

  document.getElementById('retryFailedBtn').addEventListener('click', async () => {
    if (!activeJobId) return;
    document.getElementById('retryFailedBtn').style.display = 'none';
    document.getElementById('spinnerRing').style.display = 'block';
    await retryJobChunks(activeJobId);
    startPolling();
  });
  document.getElementById('toggleLogBtn').addEventListener('click', () => {
    const box = document.getElementById('logBox');
    box.style.display = box.style.display === 'block' ? 'none' : 'block';
  });

  document.getElementById('themeSelect').addEventListener('change', e => document.body.setAttribute('data-theme', e.target.value));
  document.getElementById('fontSelect').addEventListener('change', e => document.documentElement.style.setProperty('--font-ar', e.target.value));
  document.getElementById('sizeSelect').addEventListener('change', e => document.documentElement.style.setProperty('--base-size', e.target.value));
  document.getElementById('toggleAllMcqBtn').addEventListener('click', () => {
    allMcqShown = !allMcqShown;
    document.querySelectorAll('.mcq-answer').forEach(el => el.classList.toggle('visible', allMcqShown));
    document.querySelectorAll('.mcq-toggle-btn').forEach(b => b.textContent = allMcqShown ? 'إخفاء الإجابة' : 'إظهار الإجابة');
    document.getElementById('toggleAllMcqBtn').textContent = allMcqShown ? '🙈 إخفاء الإجابات' : '👁️ إظهار كل الإجابات';
  });
  document.getElementById('printPdfBtn').addEventListener('click', () => window.print());
  document.getElementById('newLectureBtn').addEventListener('click', () => goToStep(1));
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindUI);
else bindUI();
