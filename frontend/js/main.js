/* frontend/js/main.js — điểm khởi động, phải nạp SAU mọi file js khác. */
let registering = false;
let accessReady = false;
const missingStudioApi = 'Địa chỉ này không có API tài khoản của bản VSub hiện tại. Hãy mở địa chỉ do máy chủ VSub mới hiển thị, rồi tải lại trang.';
$('#studioToggle').onclick = e => {
  const open = $('#studioTools').classList.toggle('expanded');
  e.currentTarget.setAttribute('aria-expanded', String(open));
};
const accessForm = $('#accessForm'), accessMsg = $('#accessMessage');
function accessMode(on) {
  registering = on;
  $('#accessTitle').textContent = on ? 'Đăng ký thành viên' : 'Đăng nhập';
  $('#accessSubmit').textContent = on ? 'Tạo tài khoản' : 'Vào studio';
  $('#accessMode').textContent = on ? 'Đã có tài khoản? Đăng nhập' : 'Có mã mời? Đăng ký';
  $('#inviteField').classList.toggle('hide', !on);
  $('#inviteCode').required = on;
  $('#accountPass').autocomplete = on ? 'new-password' : 'current-password';
  accessMsg.textContent = '';
}
function setStudioMember(user) {
  S.member = user;
  $('#adminOperator').innerHTML = `${typeof admAvatar === 'function' ? admAvatar(user.display_name || user.username, user.username) : ''}<span>${esc(user.display_name || user.username)}<br><small class="muted">@${esc(user.username)} · Hồ sơ</small></span>`;
  $('#signOut').title = `${user.username} · Đăng xuất khỏi thiết bị này`;
  $$('[data-admin-link]').forEach(el => el.classList.toggle('hide', user.role !== 'admin'));
}
async function refreshStudioMember() {
  const previous = S.member;
  if (!previous) return;
  try {
    const user = await api('/api/auth/me');
    if (S.member !== previous) return;
    if (user?.username !== previous.username || (previous.role === 'admin' && user.role !== 'admin')) {
      location.reload();
      return;
    }
    setStudioMember(user);
    if (location.hash === '#profile') paintProfile(user);
  } catch (err) {
    if (location.hash === '#profile') profileFeedback('#profileMessage', err.message, true);
  }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStudioMember(); });
async function enterStudio(user) {
  if (!user?.username || !['member', 'admin'].includes(user.role)) {
    throw Object.assign(new Error(missingStudioApi), {status: 404});
  }
  await refreshTeamChoices();
  setStudioMember(user);
  accessForm.reset();
  $('#accessGate').classList.add('hide');
  if (user.role === 'admin' && !location.hash) history.replaceState(null, '', '#admin');
  if (user.role !== 'admin' && location.hash === '#admin') history.replaceState(null, '', '#studio');
  syncProfileView();
  await pullSettings();   // cài đặt của tài khoản (máy khác vừa đổi) trước khi đổ vào form
  await boot();
  refreshMemoryInfo();
}
$('#accessMode').addEventListener('click', () => accessMode(!registering));
accessForm.addEventListener('submit', async e => {
  e.preventDefault();
  const b = $('#accessSubmit');
  if (!accessReady || b.disabled) return;
  b.disabled = true;
  try {
    await api(`/api/auth/${registering ? 'register' : 'login'}`, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({username: $('#accountName').value, password: $('#accountPass').value,
        ...(registering ? {invite: $('#inviteCode').value.trim()} : {})})
    });
    await enterStudio(await api('/api/auth/me'));
  } catch (err) {
    if ([404, 405].includes(err.status)) {
      accessReady = false;
      $('#accessMode').disabled = true;
    }
    accessMsg.textContent = accessReady ? err.message : missingStudioApi;
  } finally { b.disabled = !accessReady; }
});
$$('[data-sign-out]').forEach(b => b.addEventListener('click', async () => {
  try {
    await api('/api/auth/logout', {method:'POST'});
    // Đăng xuất một máy chỉ dọn máy đó — việc đang chạy và tuỳ chọn trên tài khoản vẫn giữ
    clearJobRecovery(); localStorage.removeItem(accountKey(PREF_KEY)); dropPendingSettings();
    history.replaceState(null, '', location.pathname + location.search);
    location.reload();
  } catch (err) { toast(err.message, 'err'); }
}));
window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
api('/api/auth/me').then(enterStudio).catch(err => {
  const dest = new URL(apiUrl('/api/auth/me'), location.href);
  const safe = dest.protocol === 'https:' || (dest.protocol === 'http:' && ['localhost','127.0.0.1','[::1]'].includes(dest.hostname));
  accessReady = safe && err.status === 401;
  $('#accessSubmit').disabled = $('#accessMode').disabled = !accessReady;
  if (!accessReady) accessMsg.textContent = [404, 405].includes(err.status) ? missingStudioApi
    : !safe ? 'Hãy kết nối qua HTTPS hoặc localhost.' : `${err.message} Hãy kiểm tra máy chủ rồi tải lại trang.`;
});

// Nút hiện / ẩn mật khẩu (màn hình đăng nhập & đổi mật khẩu)
(() => {
  const EYE_OPEN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
  const EYE_OFF = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 19c-6.5 0-10-7-10-7a21.8 21.8 0 0 1 5.06-5.94"/><path d="M9.9 4.24A10.94 10.94 0 0 1 12 5c6.5 0 10 7 10 7a21.8 21.8 0 0 1-3.16 4.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="2" y1="2" x2="22" y2="22"/></svg>';
  const paint = (btn, shown) => {
    btn.innerHTML = shown ? EYE_OFF : EYE_OPEN;
    btn.setAttribute('aria-pressed', String(shown));
    const vi = shown ? 'Ẩn mật khẩu' : 'Hiện mật khẩu';
    const label = window.VSubI18n ? window.VSubI18n.t(vi) : vi;
    btn.setAttribute('aria-label', label);
    btn.title = label;
  };
  $$('[data-pw-toggle]').forEach(btn => {
    paint(btn, false);
    btn.addEventListener('click', () => {
      const inp = btn.closest('.pw-wrap')?.querySelector('input');
      if (!inp) return;
      const shown = inp.type === 'password';
      inp.type = shown ? 'text' : 'password';
      paint(btn, shown);
    });
  });
})();
