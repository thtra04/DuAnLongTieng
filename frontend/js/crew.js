/* Team membership is not a project grant. Both screens use the API's effective role. */
const crewRoles = {owner: 'Chủ dự án', editor: 'Biên tập', viewer: 'Chỉ xem', member: 'Thành viên', admin: 'Quản trị viên'};
const crewJson = (method, data) => ({method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
const crewDialog = $('#crewDialog');
let crewSeq = 0, rosterSeq = 0, crewMembers = [];

function teamChoices(teams) {
  const field = $('#filmTeam'), last = field.value;
  field.replaceChildren(new Option('Cá nhân', ''), ...teams.filter(t => t.joined).map(t => new Option(t.name, t.id)));
  if ([...field.options].some(o => o.value === last)) field.value = last;
}
async function refreshTeamChoices() {
  teamChoices((await api('/api/teams')).teams);
}
function crewRow(name, detail, ops) {
  return `<div class="crew-row"><div><b>${esc(name)}</b><small>${esc(detail)}</small></div><div class="crew-ops">${ops}</div></div>`;
}
// Trang quản trị (30/11/2026): hàng có avatar chữ cái, nhãn quyền / nhóm / trạng thái
function admHue(seed) { let h = 0; for (const ch of String(seed)) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; }
function admAvatar(name, seed, icon) {
  const words = String(name || '?').trim().split(/\s+/);
  const ini = icon ? `<svg class="i" aria-hidden="true"><use href="#${icon}"/></svg>` : esc((words.length > 1 ? words[0][0] + words[words.length - 1][0] : words[0].slice(0, 2)).toLocaleUpperCase('vi'));
  return `<span class="adm-avatar${icon ? ' film' : ''}" style="--h:${admHue(seed)}" aria-hidden="true">${ini}</span>`;
}
function admRow(avatar, name, sub, chips, ops, extra = '') {
  return `<div class="crew-row adm-row${extra}">${avatar}<div class="adm-cell"><b>${esc(name)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}`
    + (chips.length ? `<div class="adm-chips">${chips.join('')}</div>` : '') + `</div><div class="crew-ops">${ops}</div></div>`;
}
const admChip = (text, kind = '', dot = false) => `<span class="adm-chip ${kind}">${dot ? '<i></i>' : ''}${esc(text)}</span>`;
function admStats(members, teams, films) {
  const admins = members.filter(u => u.role === 'admin').length, locked = members.filter(u => !u.active).length;
  const done = films.reduce((n, f) => n + (f.done || 0), 0), total = films.reduce((n, f) => n + (f.total || 0), 0);
  const teamFilms = films.filter(f => f.team_id).length;
  $('#adminStatMembers').textContent = members.length;
  $('#adminStatMembersSub').textContent = locked ? `${members.length - locked} đang hoạt động · ${locked} đã khóa` : 'tất cả đang hoạt động';
  $('#adminStatAdmins').textContent = admins;
  $('#adminStatAdminsSub').textContent = `${members.length - admins} thành viên thường`;
  $('#adminStatTeams').textContent = teams.length;
  $('#adminStatTeamsSub').textContent = teamFilms ? `${teamFilms} dự án thuộc nhóm` : 'chưa có dự án nhóm';
  $('#adminStatFilms').textContent = films.length;
  $('#adminStatFilmsSub').textContent = total ? `${done}/${total} tập đã làm` : '';
}
function roleOptions(selected, roles) {
  return roles.map(r => `<option value="${r}"${selected === r ? ' selected' : ''}>${crewRoles[r]}</option>`).join('');
}
function paintDirectory() {
  const term = $('#crewSearch').value.trim().toLocaleLowerCase('vi');
  const state = $('#adminMemberState').value;
  $('#memberDirectory').innerHTML = crewMembers.filter(u => (!state || u.active === (state === 'active')) &&
    [u.username, u.display_name, u.crew_role || '', ...u.teams].join(' ').toLocaleLowerCase('vi').includes(term)).map(u => {
    const filmCount = (u.films || []).length;
    return admRow(admAvatar(u.display_name || u.username, u.username), u.display_name || u.username,
      `@${u.username}${u.crew_role ? ' · ' + u.crew_role : ''}${filmCount ? ` · ${filmCount} dự án` : ''}`,
      [admChip(crewRoles[u.role], u.role), ...u.teams.map(t => admChip(t, 'team')), admChip(u.active ? 'Đang hoạt động' : 'Đã khóa', u.active ? 'ok' : 'off', true)],
      `<button class="btn sm ghost" data-member-detail="${u.id}">Chi tiết</button> ` +
      (u.self ? '<span class="adm-self">Tài khoản của bạn</span>' : `<select aria-label="Quyền của ${esc(u.username)}">${roleOptions(u.role, ['member','admin'])}</select>
      <button class="btn sm" data-role-user="${u.id}">Lưu quyền</button>
      <button class="btn sm ${u.active ? 'danger' : 'ghost'}" data-toggle-user="${u.id}">${u.active ? 'Khóa' : 'Mở khóa'}</button>`),
      (u.active ? '' : ' is-locked') + ` adm-clickable" data-member-row="${u.id}`);
  }).join('') || '<p class="adm-empty">Không có tài khoản phù hợp.</p>';
}

function openMemberDetail(uid) {
  const u = crewMembers.find(m => m.id === Number(uid));
  if (!u) return;
  const seq = dialogStart('Hồ sơ nhân viên', u.display_name || u.username);
  const body = $('#crewDialogBody');
  const joined = u.created ? new Date(u.created * 1000).toLocaleDateString('vi-VN') : 'Chưa có dữ liệu';
  const teams = u.team_items || [];
  const films = u.films || [];
  body.innerHTML = `
    <div class="adm-detail-head">
      ${admAvatar(u.display_name || u.username, u.username)}
      <div>
        <b>${esc(u.display_name || u.username)}</b>
        <small>@${esc(u.username)} · ${esc(crewRoles[u.role] || u.role)}</small>
        <div class="adm-chips" style="margin-top:6px">
          ${admChip(crewRoles[u.role] || u.role, u.role)}
          ${admChip(u.active ? 'Đang hoạt động' : 'Đã khóa', u.active ? 'ok' : 'off', true)}
        </div>
      </div>
    </div>
    <div class="adm-detail-grid">
      <div><small>Công việc trong ê-kíp</small><b>${esc(u.crew_role || 'Chưa bổ sung')}</b></div>
      <div><small>Email liên hệ</small><b>${esc(u.contact_email || 'Chưa bổ sung')}</b></div>
      <div><small>Ngày tham gia</small><b>${esc(joined)}</b></div>
      <div><small>Số nhóm / dự án</small><b>${teams.length} nhóm · ${films.length} dự án</b></div>
    </div>
    ${u.bio ? `<p class="adm-detail-bio"><b>Giới thiệu:</b> ${esc(u.bio)}</p>` : ''}
    <div class="adm-detail-sec">
      <h4>Nhóm sản xuất (${teams.length})</h4>
      ${teams.length ? teams.map(t => crewRow(t.name, t.role === 'owner' ? 'Trưởng nhóm' : 'Thành viên',
        `<button class="btn sm ghost" data-open-team="${esc(t.id)}">Xem nhóm</button>`)).join('') : '<p class="muted">Chưa tham gia nhóm nào.</p>'}
    </div>
    <div class="adm-detail-sec">
      <h4>Dự án phim (${films.length})</h4>
      ${films.length ? films.map(f => crewRow(f.name, crewRoles[f.role] || f.role,
        `<button class="btn sm ghost" data-open-film="${esc(f.id)}">Xem cộng tác</button>`)).join('') : '<p class="muted">Chưa tham gia dự án phim nào.</p>'}
    </div>`;
  body.onclick = e => {
    const b = e.target.closest('button');
    if (!b || seq !== rosterSeq) return;
    if (b.dataset.openTeam) return openRoster('teams', b.dataset.openTeam);
    if (b.dataset.openFilm) return openRoster('films', b.dataset.openFilm);
  };
}
function selectAdminSection(name) {
  $$('[data-admin-tab]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.adminTab === name)));
  $$('[data-admin-section]').forEach(s => s.classList.toggle('hide', s.dataset.adminSection !== name));
}
function clearAdminDirectory() {
  ++crewSeq;
  crewMembers = [];
  for (const id of ['#memberDirectory', '#adminTeams', '#adminFilms', '#adminInvites']) $(id)?.replaceChildren();
  for (const id of ['#adminMembersCount', '#adminTeamsCount', '#adminFilmsCount', '#adminInvitesCount', '#adminStatMembers', '#adminStatAdmins', '#adminStatTeams', '#adminStatFilms']) {
    if ($(id)) $(id).textContent = '—';
  }
  for (const id of ['#adminStatMembersSub', '#adminStatAdminsSub', '#adminStatTeamsSub', '#adminStatFilmsSub']) $(id).textContent = '';
  $('#crewSearch').value = $('#adminMemberState').value = '';
  selectAdminSection('members');
  if (crewDialog.open) crewDialog.close();
}
async function loadCrew(adminView, message = '') {
  const page = $(adminView ? '#adminPage' : '#crewPage');
  if (page.classList.contains('hide') || (adminView && S.member?.role !== 'admin')) return;
  const note = adminView ? '#adminNotice' : '#crewNotice';
  const teamList = $(adminView ? '#adminTeams' : '#crewTeams'), filmList = $(adminView ? '#adminFilms' : '#crewFilms');
  const seq = ++crewSeq;
  const title = adminView ? 'Quản trị studio' : 'Nhóm & cộng tác';
  document.title = `${title} · VSub Studio`;
  profileFeedback(note, 'Đang tải…');
  teamList.replaceChildren();
  filmList.replaceChildren();
  if (adminView) {
    crewMembers = [];
    $('#memberDirectory').replaceChildren();
  }
  try {
    const [teams, dash, members, invites] = await Promise.all([api('/api/teams'), api('/api/films'),
      adminView ? api('/api/admin/members') : Promise.resolve(null),
      adminView ? api('/api/admin/invites').catch(() => ({studio: [], collab: []})) : Promise.resolve(null)]);
    if (seq !== crewSeq || page.classList.contains('hide')) return;
    S.dash = dash;
    teamChoices(teams.teams);
    if (adminView) {
      crewMembers = members.members;
      $('#adminMembersCount').textContent = crewMembers.length;
      $('#adminTeamsCount').textContent = teams.teams.length;
      $('#adminFilmsCount').textContent = dash.films.length;
      paintAdminInvites(invites || {studio: [], collab: []});
      admStats(crewMembers, teams.teams, dash.films);
      paintDirectory();
    }
    const teamSize = {};
    if (adminView) for (const u of crewMembers) for (const name of u.teams) teamSize[name] = (teamSize[name] || 0) + 1;
    const teamFilmCount = {};
    for (const f of dash.films) if (f.team_id) teamFilmCount[f.team_id] = (teamFilmCount[f.team_id] || 0) + 1;
    const teamOps = t => `<button class="btn sm" data-team="${esc(t.id)}">${t.manage ? 'Quản lý nhóm' : 'Xem thành viên'}</button>` +
      (t.manage ? ` <button class="btn sm ghost" data-rename="${esc(t.id)}">Đổi tên</button>
        <button class="btn sm ${adminView ? 'danger' : 'ghost'}" data-dissolve="${esc(t.id)}">Giải tán</button>` : '');
    teamList.innerHTML = teams.teams.filter(t => adminView || t.joined).map(t => adminView
      ? admRow(admAvatar(t.name, t.id, 'i-users'), t.name, `${teamSize[t.name] || 0} thành viên · ${teamFilmCount[t.id] || 0} dự án`,
          [admChip(t.manage ? 'Bạn quản lý' : 'Thành viên', t.manage ? 'admin' : 'viewer')], teamOps(t))
      : crewRow(t.name, t.manage ? 'Quản lý nhóm' : 'Thành viên', teamOps(t))).join('') ||
      (adminView ? '<p class="adm-empty">Studio chưa có nhóm sản xuất.</p>' : 'Chưa có nhóm. Tạo nhóm mới hoặc nhập mã TM của trưởng nhóm.');
    const options = teams.teams.map(t => `<option value="${esc(t.id)}">${esc(t.name)}</option>`).join('');
    const filmOps = f => `<button class="btn sm" data-film-roster="${esc(f.id)}">Cộng tác</button>` +
      (adminView && f.legacy && options ? `<select aria-label="Nhóm nhận dự án">${options}</select>
        <button class="btn sm ghost" data-assign="${esc(f.id)}">Giao cho trưởng nhóm</button>` : '');
    filmList.innerHTML = dash.films.map(f => {
      const space = teams.teams.find(t => t.id === f.team_id)?.name || (f.legacy ? 'Kho cũ chưa phân công' : 'Cá nhân');
      return adminView
        ? admRow(admAvatar(f.name, f.id, 'i-film'), f.name, `${f.done || 0}/${f.total || 0} tập đã làm${f.url ? ' · có link nguồn' : ''}`,
            [admChip(crewRoles[f.role], f.role), admChip(space, f.legacy ? 'legacy' : f.team_id ? 'team' : '')], filmOps(f))
        : crewRow(f.name, `${space} · ${crewRoles[f.role]}`, filmOps(f));
    }).join('') ||
      (adminView ? '<p class="adm-empty">Studio chưa có dự án phim.</p>' : 'Chưa có dự án. Tạo bộ phim ở thư viện hoặc dùng mã PJ do chủ dự án gửi.');
    profileFeedback(note, message);
  } catch (e) {
    if (seq === crewSeq && !page.classList.contains('hide')) {
      profileFeedback(note, e.message, true);
      if (adminView && e.status === 403) refreshStudioMember();
    }
  }
}
$$('[data-admin-tab]').forEach(b => b.onclick = () => selectAdminSection(b.dataset.adminTab));
// Bấm vào 4 thẻ số liệu trên đầu để mở nhanh đúng mục
for (const [id, tab] of [['#adminStatMembers', 'members'], ['#adminStatAdmins', 'members'], ['#adminStatTeams', 'teams'], ['#adminStatFilms', 'films']]) {
  const card = $(id)?.closest('.adm-stat');
  if (card) { card.style.cursor = 'pointer'; card.onclick = () => selectAdminSection(tab); }
}
$('#adminReload').onclick = () => loadCrew(true);
$('#adminMemberState').addEventListener('change', paintDirectory);
$('#crewSearch').addEventListener('input', paintDirectory);
for (const list of $$('#crewTeams, #adminTeams')) list.addEventListener('click', async e => {
  const adminView = list.id === 'adminTeams';
  const b = e.target.closest('button');
  if (!b) {
    const row = e.target.closest('.crew-row');
    const teamBtn = row && $('button[data-team]', row);
    if (teamBtn && !e.target.closest('select, input')) return openRoster('teams', teamBtn.dataset.team);
    return;
  }
  if (b.dataset.team) return openRoster('teams', b.dataset.team);
  const name = $('b', b.closest('.crew-row')).textContent;
  try {
    if (b.dataset.rename) {
      const value = await askInput('Tên mới của nhóm:', name);
      if (!value || value === name) return;
      await api(`/api/teams/${b.dataset.rename}`, crewJson('PATCH', {name:value}));
    } else if (b.dataset.dissolve) {
      if (!(await askConfirm(`Giải tán nhóm "${name}"? Mọi mã nhóm sẽ mất hiệu lực. Nhóm còn phim sẽ không bị xóa.`, {ok:'Giải tán'}))) return;
      await api(`/api/teams/${b.dataset.dissolve}`, {method:'DELETE'});
    }
    await loadCrew(adminView, 'Đã cập nhật nhóm.');
  } catch (err) { profileFeedback(adminView ? '#adminNotice' : '#crewNotice', err.message, true); }
});
for (const list of $$('#crewFilms, #adminFilms')) list.addEventListener('click', async e => {
  const b = e.target.closest('button');
  if (!b) {
    const row = e.target.closest('.crew-row');
    const filmBtn = row && $('button[data-film-roster]', row);
    if (filmBtn && !e.target.closest('select, input')) return openRoster('films', filmBtn.dataset.filmRoster);
    return;
  }
  if (b.dataset.filmRoster) return openRoster('films', b.dataset.filmRoster);
  if (!b.dataset.assign) return;
  const field = $('select', b.parentElement);
  if (!(await askConfirm(`Giao dự án này cho trưởng nhóm ${field.selectedOptions[0].text}?`, {ok: 'Giao dự án', danger: false}))) return;
  try {
    await api(`/api/admin/legacy/${b.dataset.assign}`, crewJson('POST', {team_id: field.value}));
    await loadCrew(true, 'Đã giao dự án. Thành viên khác vẫn cần mã dự án.');
    loadProjects();
  } catch (err) { profileFeedback('#adminNotice', err.message, true); }
});
$('#memberDirectory').addEventListener('click', async e => {
  const b = e.target.closest('button');
  if (b?.dataset.memberDetail) return openMemberDetail(b.dataset.memberDetail);
  if (!b) {
    if (e.target.closest('select, input')) return;
    const row = e.target.closest('[data-member-row]');
    if (row) openMemberDetail(row.dataset.memberRow);
    return;
  }
  const u = crewMembers.find(m => m.id === Number(b.dataset.roleUser || b.dataset.toggleUser));
  if (!u) return;
  const role = b.dataset.roleUser ? $('select', b.parentElement).value : null;
  if (role === u.role) return;
  const action = role ? `Đổi quyền của ${u.username} thành ${crewRoles[role]}` : `${u.active ? 'Khóa' : 'Mở khóa'} tài khoản ${u.username}`;
  if (!(await askConfirm(action + '?', {ok: 'Xác nhận', danger: !!u.active && !role}))) return;
  try {
    await api(`/api/admin/members/${u.id}`, crewJson('PATCH', role ? {role} : {active: !u.active}));
    await loadCrew(true, 'Đã cập nhật tài khoản.');
  } catch (err) { profileFeedback('#adminNotice', err.message, true); }
});
for (const id of ['crewJoin', 'crewCreate']) {
  $('#' + id).addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.currentTarget, btn = $('button', form);
    btn.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(form));
      const result = id === 'crewJoin' ? await api('/api/collab/join', crewJson('POST', data)) : await api('/api/teams', crewJson('POST', data));
      form.reset();
      await loadCrew(false, `${id === 'crewJoin' ? 'Đã tham gia' : 'Đã tạo nhóm'}: ${result.name}.`);
      loadProjects();
    } catch (err) { profileFeedback('#crewNotice', err.message, true); }
    finally { btn.disabled = false; }
  });
}

function dialogStart(label, name) {
  const seq = ++rosterSeq;
  $('#crewDialogLabel').textContent = label;
  $('#crewDialogTitle').textContent = name;
  $('#crewDialogBody').replaceChildren();
  profileFeedback('#crewDialogNotice', '');
  if (!crewDialog.open) crewDialog.showModal();
  return seq;
}
$('#crewClose').onclick = () => crewDialog.close();
crewDialog.addEventListener('close', () => {
  rosterSeq++;
  $('#crewDialogBody').replaceChildren();
  profileFeedback('#crewDialogNotice', '');
});
function rememberIssuedInvite(code, kind, target, expiresSec) {
  if (!code || !S.member?.username) return;
  const key = `vsub_issued_invites_${S.member.username}`;
  const now = Date.now();
  let items = [];
  try { items = JSON.parse(localStorage.getItem(key) || '[]'); } catch {}
  if (!Array.isArray(items)) items = [];
  items = items.filter(x => x && x.code && x.code !== code && (!x.expires || x.expires > now));
  items.unshift({ code, kind, target: target || '', created: now, expires: expiresSec ? expiresSec * 1000 : now + 24 * 3600 * 1000 });
  try { localStorage.setItem(key, JSON.stringify(items.slice(0, 30))); } catch {}
  if (typeof paintIssuedInvites === 'function') paintIssuedInvites();
}
function drawCode(code, meta) {
  if (meta) rememberIssuedInvite(code, meta.kind, meta.target, meta.expires);
  const box = document.createElement('div');
  box.innerHTML = '<p>Gửi riêng cho một người; mã dùng một lần và hết hạn sau 24 giờ. Bạn có thể xem lại trong Trang cá nhân.</p>'+
    '<label class="field"><span>Mã mời</span><input class="crew-code" type="text" readonly autocomplete="off"></label>'+
    '<button type="button" class="btn sm">Sao chép mã</button>';
  const field = $('input', box);
  field.value = code;
  $('button', box).onclick = async () => {
    try { await navigator.clipboard.writeText(field.value); profileFeedback('#crewDialogNotice', 'Đã sao chép mã.'); }
    catch { field.focus(); field.select(); profileFeedback('#crewDialogNotice', 'Đã chọn mã. Dùng lệnh Sao chép của thiết bị.'); }
  };
  $('#crewDialogBody').append(box);
}
function paintAdminInvites(data) {
  const box = $('#adminInvites');
  if (!box) return;
  const studio = data.studio || [];
  const collab = data.collab || [];
  const activeCount = studio.filter(x => !x.expired).length + collab.filter(x => !x.expired).length;
  if ($('#adminInvitesCount')) $('#adminInvitesCount').textContent = activeCount;

  // Mã vừa tạo trên trình duyệt này (có mã thô để copy nhanh)
  let localCodes = [];
  if (S.member?.username) {
    try { localCodes = JSON.parse(localStorage.getItem(`vsub_issued_invites_${S.member.username}`) || '[]'); } catch {}
    if (!Array.isArray(localCodes)) localCodes = [];
    localCodes = localCodes.filter(x => x && x.code && (!x.expires || x.expires > Date.now()));
  }

  const fmtExp = ts => new Date(ts * 1000).toLocaleString('vi-VN');
  const sections = [];

  if (localCodes.length) {
    sections.push(`<div class="adm-detail-sec"><h4>Mã đã tạo trên trình duyệt này (${localCodes.length})</h4>` +
      localCodes.map((x, i) => admRow(
        admAvatar(x.kind || 'M', x.code, 'i-link'),
        `${x.kind || 'Mã mời'}${x.target ? ' · ' + x.target : ''}`,
        `Mã: ${x.code} · Hết hạn: ${new Date(x.expires).toLocaleString('vi-VN')}`,
        [admChip('Sẵn sao chép', 'ok', true)],
        `<button class="btn sm" data-copy-local="${i}">Sao chép mã</button>`
      )).join('') + `</div>`);
  }

  sections.push(`<div class="adm-detail-sec"><h4>Mã đăng ký studio trên máy chủ (${studio.length})</h4>` +
    (studio.length ? studio.map(x => admRow(
      admAvatar('DK', x.id, 'i-user'),
      `Mã đăng ký #${x.id}`,
      `Hết hạn: ${fmtExp(x.expires)}`,
      [admChip(x.expired ? 'Đã hết hạn' : 'Đang chờ dùng', x.expired ? 'off' : 'ok', true)],
      `<button class="btn sm danger" data-revoke-kind="studio" data-revoke-id="${esc(x.id)}">Thu hồi</button>`,
      x.expired ? ' is-locked' : ''
    )).join('') : '<p class="adm-empty">Chưa có mã đăng ký nào đang chờ.</p>') + `</div>`);

  sections.push(`<div class="adm-detail-sec"><h4>Mã nhóm &amp; dự án trên máy chủ (${collab.length})</h4>` +
    (collab.length ? collab.map(x => admRow(
      admAvatar(x.kind === 'team' ? 'TM' : 'PJ', x.id, x.kind === 'team' ? 'i-users' : 'i-film'),
      `${x.kind === 'team' ? 'Nhóm' : 'Dự án'}: ${x.target_name}`,
      `Quyền: ${crewRoles[x.role] || x.role}${x.issuer ? ' · Tạo bởi @' + x.issuer : ''} · Hết hạn: ${fmtExp(x.expires)}`,
      [admChip(x.kind === 'team' ? 'Mã nhóm' : 'Mã dự án', 'team'),
       admChip(x.expired ? 'Đã hết hạn' : 'Đang chờ dùng', x.expired ? 'off' : 'ok', true)],
      `<button class="btn sm danger" data-revoke-kind="collab" data-revoke-id="${esc(x.id)}">Thu hồi</button>`,
      x.expired ? ' is-locked' : ''
    )).join('') : '<p class="adm-empty">Chưa có mã nhóm hay dự án nào đang chờ.</p>') + `</div>`);

  box.innerHTML = sections.join('');
  box.onclick = async e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.copyLocal !== undefined) {
      const item = localCodes[Number(b.dataset.copyLocal)];
      if (!item) return;
      try { await navigator.clipboard.writeText(item.code); profileFeedback('#adminNotice', 'Đã sao chép mã mời.'); }
      catch { profileFeedback('#adminNotice', 'Không sao chép tự động được.', true); }
      return;
    }
    if (b.dataset.revokeKind && b.dataset.revokeId) {
      if (!(await askConfirm('Thu hồi mã mời này? Người có mã sẽ không dùng được nữa.', {ok: 'Thu hồi'}))) return;
      b.disabled = true;
      try {
        await api(`/api/admin/invites/${b.dataset.revokeKind}/${encodeURIComponent(b.dataset.revokeId)}`, {method: 'DELETE'});
        await loadCrew(true, 'Đã thu hồi mã mời.');
      } catch (err) { profileFeedback('#adminNotice', err.message, true); b.disabled = false; }
    }
  };
}

$('#adminPurgeInvites')?.addEventListener('click', async e => {
  const b = e.currentTarget;
  b.disabled = true;
  try {
    const r = await api('/api/admin/invites/expired', {method: 'DELETE'});
    await loadCrew(true, r.removed ? `Đã dọn ${r.removed} mã hết hạn.` : 'Không có mã hết hạn nào.');
  } catch (err) { profileFeedback('#adminNotice', err.message, true); }
  finally { b.disabled = false; }
});

$('#registrationCode').onclick = async () => {
  const seq = dialogStart('Đăng ký tài khoản', 'Mã vào studio');
  try {
    const r = await api('/api/admin/invites', {method:'POST'});
    if (seq === rosterSeq) {
      drawCode(r.code, { kind: 'Đăng ký studio', target: 'Tài khoản mới' });
      if (!$('#adminPage').classList.contains('hide')) {
        api('/api/admin/invites').then(paintAdminInvites).catch(() => {});
      }
    }
  } catch (e) { if (seq === rosterSeq) profileFeedback('#crewDialogNotice', e.message, true); }
};
async function openRoster(kind, id) {
  const team = kind === 'teams';
  const seq = dialogStart(team ? 'Ê-kíp / Thành viên' : 'Dự án / Cộng tác', 'Đang tải…'), body = $('#crewDialogBody');
  try {
    const r = await api(`/api/collab/${kind}/${id}`);
    if (seq !== rosterSeq) return;
    $('#crewDialogTitle').textContent = r.name;
    body.innerHTML = `<p>${team ? 'Vào nhóm không tự mở quyền xem phim.' : 'Quyền áp dụng cho mọi tập, kịch bản và bản xuất của bộ phim này.'}</p>` +
      r.members.map(u => crewRow(u.name, `@${u.username} · ${team && u.role === 'owner' ? 'Trưởng nhóm' : crewRoles[u.role]}`,
        !r.manage || u.role === 'owner' ? '' :
        (!team ? `<select aria-label="Vai trò của ${esc(u.username)}">${roleOptions(u.role, ['viewer','editor'])}</select>
        <button class="btn sm" data-change="${u.id}">Lưu quyền</button>` : '') + ` <button class="btn sm ghost" data-remove="${u.id}">Gỡ</button>`)).join('') +
      (r.manage ? `<div class="crew-row"><div><b>Mời cộng tác</b><small>Mỗi mã chỉ dùng một lần.</small></div><div class="crew-ops">
        ${team ? '' : `<select aria-label="Quyền khi dùng mã" id="inviteRole">${roleOptions('viewer', ['viewer','editor'])}</select>`}
        <button class="btn primary sm" data-issue>Tạo mã ${team ? 'nhóm' : 'dự án'}</button></div></div>` +
        r.invites.map(i => crewRow(`Mã đang chờ · ${crewRoles[i.role]}`, `Hết hạn: ${new Date(i.expires * 1000).toLocaleString('vi-VN')}`,
          `<button class="btn sm ghost" data-revoke="${esc(i.id)}">Thu hồi mã</button>`)).join('') : '');
    body.onclick = async e => {
      const b = e.target.closest('button');
      if (!b || !Object.keys(b.dataset).length || seq !== rosterSeq) return;
      const {change, remove, revoke} = b.dataset;
      if ((remove || revoke) && !b.dataset.armed) { b.dataset.armed = '1'; b.textContent = remove ? 'Xác nhận gỡ' : 'Xác nhận thu hồi'; return; }
      b.disabled = true;
      try {
        if (b.hasAttribute('data-issue')) {
          const role = $('#inviteRole')?.value;
          const issued = await api(`/api/collab/${kind}/${id}/invites`, crewJson('POST', {role}));
          if (seq !== rosterSeq) return;
          body.replaceChildren();
          drawCode(issued.code, {
            kind: team ? 'Mã nhóm' : `Mã dự án (${crewRoles[role] || role || 'Chỉ xem'})`,
            target: r.name,
            expires: issued.expires,
          });
          return;
        }
        if (change) await api(`/api/collab/films/${id}/members/${change}`, crewJson('PATCH', {role: $('select', b.parentElement).value}));
        if (remove) await api(`/api/collab/${kind}/${id}/members/${remove}`, {method:'DELETE'});
        if (revoke) await api(`/api/collab/${kind}/${id}/invites/${revoke}`, {method:'DELETE'});
        if (seq === rosterSeq) await openRoster(kind, id);
      } catch (err) { if (seq === rosterSeq) profileFeedback('#crewDialogNotice', err.message, true); }
      finally { b.disabled = false; }
    };
  } catch (e) { if (seq === rosterSeq) profileFeedback('#crewDialogNotice', e.message, true); }
}
function showScriptProof(p) {
  dialogStart('Phòng duyệt / Chỉ xem', p.video_name);
  $('#crewDialogBody').innerHTML = (p.video_ok ? `<video controls preload="metadata" src="${esc(apiUrl(`/api/projects/${encodeURIComponent(p.id)}/video`))}"></video>` : '') +
    '<ol class="crew-proof">' + p.cues.map(c => `<li><small>${fmtTime(c.start)} – ${fmtTime(c.end)} · ${esc(c.speaker || '')}</small>
      <b>${esc(c.text2 || c.text)}</b>${c.text2 ? esc(c.text) : ''}</li>`).join('') + '</ol>';
}
