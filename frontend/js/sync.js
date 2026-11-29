/* frontend/js/sync.js — cài đặt đi theo tài khoản, không theo trình duyệt.
   Bảng màu, tuỳ chọn dịch và việc đang chạy dở được lưu trên máy chủ: đổi trên máy tính thì
   mở điện thoại thấy y hệt, và ngược lại. localStorage chỉ còn là bản nháp để trang mở nhanh
   (màn đăng nhập cần đúng màu trước khi biết là ai). Bí mật (API key) không bao giờ gửi đi.
   Các file js dùng chung một phạm vi toàn cục; thứ tự nạp ghi trong index.html. */
let syncedAt = 0;                 // mốc "updated" của bản máy chủ lần đọc gần nhất
const syncQueue = {};             // các phần chờ gửi
let syncTimer = null;

function pushSettings(patch) {
  if (!S.member) return;
  Object.assign(syncQueue, patch);
  clearTimeout(syncTimer);
  syncTimer = setTimeout(flushSettings, 700);
}

function dropPendingSettings() {
  clearTimeout(syncTimer);
  Object.keys(syncQueue).forEach(k => delete syncQueue[k]);
  S.member = null;
}

async function flushSettings(keepalive = false) {
  clearTimeout(syncTimer);
  if (!S.member || !Object.keys(syncQueue).length) return;
  const body = JSON.stringify(syncQueue);
  Object.keys(syncQueue).forEach(k => delete syncQueue[k]);
  try {
    const r = await api('/api/auth/settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body, keepalive,
    });
    syncedAt = r.updated || syncedAt;
  } catch { /* mất mạng: lần đổi sau sẽ gửi lại cả phần đó */ }
}
// Đóng tab / chuyển app ngay sau khi đổi: vẫn kịp gửi
window.addEventListener('pagehide', () => flushSettings(true));
document.addEventListener('visibilitychange', () => { if (document.hidden) flushSettings(true); });

function readLocal(key) {
  try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch { return null; }
}
function writeLocal(key, value) {
  try {
    if (value == null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch { }
}

/* Đọc bản máy chủ, chép vào bộ nhớ trình duyệt để các hàm cũ (restorePrefs, readTheme,
   restoreJobRecovery) dùng như trước. Trả về các phần đã đổi so với lần đọc trước. */
async function pullSettings() {
  let r;
  try { r = await api('/api/auth/settings'); } catch { return null; }
  const srv = r.settings || {};
  const changed = new Set();
  if (!r.updated) {
    // Tài khoản chưa từng lưu trên máy chủ: đưa cài đặt sẵn có của trình duyệt này lên
    const local = {
      appearance: readLocal(THEME_KEY),
      prefs: readLocal(accountKey(PREF_KEY)),
      active_job: readLocal(accountKey(RECOVERY_KEY)),
    };
    const up = Object.fromEntries(Object.entries(local).filter(([, v]) => v));
    if (Object.keys(up).length) { pushSettings(up); await flushSettings(); }
    return changed;
  }
  if (r.updated === syncedAt) return changed;
  syncedAt = r.updated;
  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  if (srv.appearance && !same(srv.appearance, readLocal(THEME_KEY))) {
    writeLocal(THEME_KEY, srv.appearance);
    appearance = readTheme();
    applyAppearance();
    if (typeof syncAppearanceUi === 'function') syncAppearanceUi();
    changed.add('appearance');
  }
  if (srv.prefs && !same(srv.prefs, readLocal(accountKey(PREF_KEY)))) {
    writeLocal(accountKey(PREF_KEY), srv.prefs);
    changed.add('prefs');
  }
  if (!same(srv.active_job, readLocal(accountKey(RECOVERY_KEY)))) {
    writeLocal(accountKey(RECOVERY_KEY), srv.active_job);
    changed.add('active_job');
  }
  return changed;
}

/* Quay lại tab (vd. vừa sửa trên máy tính rồi cầm điện thoại lên): lấy bản mới nhất. */
document.addEventListener('visibilitychange', async () => {
  if (document.hidden || !S.member || !S.sys) return;
  const changed = await pullSettings();
  if (!changed) return;
  // Đang gõ dở ở ô nào đó thì không ghi đè tuỳ chọn dưới tay người dùng
  if (changed.has('prefs') && !document.activeElement?.closest('input, textarea, select')) restorePrefs();
  if (changed.has('active_job') && !S.jobId && !S.projectId) restoreJobRecovery();
});
