export function submitLectureJob(formData, onUploadProgress = null) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/jobs', true);
    xhr.timeout = 300000;

    xhr.upload.onprogress = (evt) => {
      if (evt.lengthComputable && typeof onUploadProgress === 'function') {
        const pct = Math.min(100, Math.round((evt.loaded / evt.total) * 100));
        onUploadProgress({
          pct,
          loadedMB: evt.loaded / (1024 * 1024),
          totalMB: evt.total / (1024 * 1024),
        });
      }
    };

    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data);
      } else {
        reject(new Error(data.detail || `HTTP ${xhr.status}`));
      }
    };

    xhr.onerror = () => reject(new Error('تعذّر إرسال ملف الصوت للسيرفر. تحقق من الاتصال بالإنترنت.'));
    xhr.ontimeout = () => reject(new Error('انتهت مهلة رفع ملف الصوت. جرّب ملفاً أصغر أو قسّمه.'));
    xhr.send(formData);
  });
}

export async function fetchJobStatus(jobId) {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export async function retryJobChunks(jobId) {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: 'POST' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function resumePdfOnly(jobId) {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/resume-pdf`, { method: 'POST' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}
