/* frontend/js/films.js — dashboard bộ phim & tập, tạo bộ, thêm tập, đưa video vào tập.
   Các file js dùng chung một phạm vi toàn cục; thứ tự nạp ghi trong index.html. */
/* --------------------------- dự án đã làm ------------------------------- */
const LANG_VI = code => {
  const l = (S.sys?.languages || []).find(x => x.code === code);
  return l ? `${l.flag} ${l.vi}` : esc(code);
};

let projOnlyPinned = false;
function pinStoreKey() { return `vsub_pinned_films_${S.member?.username || 'local'}`; }
function getPinnedFilms() {
  try {
    const arr = JSON.parse(localStorage.getItem(pinStoreKey()) || '[]');
    return new Set(Array.isArray(arr) ? arr.map(String) : []);
  } catch { return new Set(); }
}
function togglePinFilm(filmId) {
  const pins = getPinnedFilms();
  const id = String(filmId);
  if (pins.has(id)) pins.delete(id);
  else pins.add(id);
  try { localStorage.setItem(pinStoreKey(), JSON.stringify([...pins])); } catch {}
  renderProjects();
}

function renderProjects() {
  const box = $('#projList');
  const data = S.dash;
  if (!data) return;
  libraryCovers.clear();

  const pins = getPinnedFilms();
  const q = ($('#projSearch')?.value || '').trim().toLocaleLowerCase('vi');
  const allFilms = data.films || [];
  const loose = data.loose || [];

  const filtered = allFilms.filter(f => {
    if (projOnlyPinned && !pins.has(String(f.id))) return false;
    if (!q) return true;
    const hay = [
      f.name, f.description || '', f.url || '',
      ...(f.episodes || []).flatMap(e => [e.title || '', e.description || '']),
    ].join(' ').toLocaleLowerCase('vi');
    return hay.includes(q);
  });

  // Ghim lên đầu danh sách, giữ thứ tự ban đầu trong mỗi nhóm
  const films = [
    ...filtered.filter(f => pins.has(String(f.id))),
    ...filtered.filter(f => !pins.has(String(f.id))),
  ];

  const pinBtn = $('#projPinFilter');
  if (pinBtn) {
    const pinCount = allFilms.filter(f => pins.has(String(f.id))).length;
    pinBtn.setAttribute('aria-pressed', String(projOnlyPinned));
    pinBtn.classList.toggle('is-active', projOnlyPinned);
    pinBtn.textContent = pinCount ? `Đã ghim (${pinCount})` : 'Đã ghim';
  }

  if (!allFilms.length && !loose.length) {
    box.innerHTML = `<p class="muted">Chưa có bộ phim nào.
      Bấm <b>Tạo dự án phim</b> ở trên để bắt đầu.</p>`;
    return;
  }

  if (!films.length && (q || projOnlyPinned)) {
    box.innerHTML = `<p class="muted">${projOnlyPinned && !q ? 'Chưa ghim dự án nào. Bấm nút <b>Ghim</b> trên thẻ phim để đưa lên đầu.' : 'Không có dự án phù hợp.'}</p>`;
    return;
  }

  box.innerHTML =
    `<div class="serieslist">${films.map(f => filmCard(f, pins.has(String(f.id)))).join('')}</div>`
    + (!q && !projOnlyPinned && loose.length ? looseSection(loose) : '');

  libraryCovers.paintAll(box);
  films.forEach(f => bindFilm(f, box));
  if (!q && !projOnlyPinned) bindLoose(loose, box);
}

$('#projSearch')?.addEventListener('input', renderProjects);
$('#projPinFilter')?.addEventListener('click', () => {
  projOnlyPinned = !projOnlyPinned;
  renderProjects();
});

async function loadProjects() {
  const box = $('#projList');
  box.innerHTML = '<p class="muted">Đang đọc…</p>';
  let data;
  try {
    data = await api('/api/films');
  } catch (e) {
    box.innerHTML = `<p class="muted">Không đọc được danh sách: ${esc(e.message)}</p>`;
    return;
  }
  S.dash = data;

  const films = data.films || [];
  const loose = data.loose || [];
  $('#projCount').textContent = films.length;

  const bits = [];
  if (films.length) {
    const eps = films.reduce((n, f) => n + f.total, 0);
    bits.push(`<b>${films.length}</b> bộ phim · <b>${data.total_episodes}</b>/<b>${eps}</b> tập đã làm`);
  }
  if (loose.length) bits.push(`<b>${loose.length}</b> video chưa thuộc bộ nào`);
  $('#projSum').innerHTML = bits.length
    ? bits.join(' · ') + ` · chiếm ${fmtBytes(data.total_size)} trên đĩa`
    : '';

  renderProjects();
}

function filmCard(f, pinned = false) {
  const pct = f.total ? Math.round(f.done / f.total * 100) : 0;
  const open = f.episodes.length <= 8;
  const doneEps = f.episodes.filter(e => e.project);
  const todoEps = f.episodes.filter(e => !e.project);

  return `
  <div class="sr${open ? ' open' : ''}${pinned ? ' is-pinned' : ''}" data-film="${f.id}">
    <div class="sr-top">
      ${libraryCovers.film(f)}
      <div class="sr-main">
        <span class="edition-label">Bộ phim${pinned ? ' <span class="pin-badge">Đã ghim</span>' : ''}</span>
        <span class="sr-name">${esc(f.name)}</span>
        <span class="sr-prog">
          ${f.total
            ? `<span class="txt">Đã làm <b>${f.done}</b> trong <b>${f.total}</b> tập</span>
               <span class="pbar${pct >= 100 ? ' full' : ''}"><i style="width:${pct}%"></i></span>`
            : '<span class="txt">Chưa có tập nào</span>'}
        </span>
        <span class="sr-when">
          ${f.done ? `Làm gần nhất ${fmtWhen(f.updated)} · ${fmtBytes(f.size)}`
                   : `Tạo ${fmtWhen(f.created)}`}
          ${f.url ? ' · có link cả bộ' : ''}
          · ${esc(crewRoles[f.role])}${f.team_id ? ' · Dự án nhóm' : f.legacy ? ' · Chưa phân công' : ''}
        </span>
        ${f.description ? `<span class="sr-desc">${esc(f.description)}</span>` : ''}
      </div>
      <div class="sr-ops">
        <button class="btn sm ghost f-pin${pinned ? ' is-active' : ''}" aria-pressed="${pinned}" title="${pinned ? 'Bỏ ghim dự án' : 'Ghim dự án lên đầu'}">${pinned ? 'Bỏ ghim' : 'Ghim'}</button>
        <button class="btn sm ghost f-crew">${icon('users')} Cộng tác</button>
        ${f.role !== 'viewer' ? `<button class="btn sm f-addep">${icon('plus')} Thêm tập</button>` : ''}
        ${f.role !== 'viewer' ? `<button class="btn sm ghost f-desc" title="Mô tả bộ phim">${icon('pencil')} Mô tả</button>` : ''}
        ${f.role === 'owner' ? `<button class="btn sm ghost f-rename">${icon('pencil')} Đổi tên</button>
        <button class="btn sm danger f-del">${icon('trash')} Xoá bộ</button>` : ''}
      </div>
      <span class="sr-caret">${icon('chevron-down')}</span>
    </div>

    <div class="sr-body">
      ${doneEps.length ? `
        <div class="sr-sec">Đã làm — ${doneEps.length} tập</div>
        <div class="eplist">${doneEps.map(e => epDone(f, e)).join('')}</div>` : ''}

      ${todoEps.length ? `
        <div class="sr-sec">Chưa có video — ${todoEps.length} tập</div>
        <div class="eplist">${todoEps.map(e => epTodo(f, e)).join('')}</div>` : ''}

      ${!f.episodes.length ? `
        <div class="sr-sec">Bộ này chưa có tập nào</div>
        <p class="muted">${f.role === 'viewer' ? 'Tập sẽ hiện tại đây khi được thêm.' : 'Bấm <b>Thêm tập</b> ở trên để tạo tập đầu tiên.'}</p>` : ''}
    </div>
  </div>`;
}

/** Nút xem ngay video đã xuất của một tập (ưu tiên bản lồng tiếng) — không phải tải về. */
function epWatch(p) {
  const vids = (p.files || []).filter(x => /\.mp4$/i.test(x.name));
  const v = vids.filter(x => /\.longtieng\./i.test(x.name)).pop() || vids[vids.length - 1];
  if (!v) return '';
  const what = /\.longtieng\./i.test(v.name) ? 'bản lồng tiếng' : 'video đã xuất';
  return `<button class="btn sm primary ep-watch" data-name="${esc(v.name)}" data-what="${what}"
    title="Xem ${what} ngay trong trang, không cần tải về">${icon('film')} Xem ${what}</button>`;
}

/** Tập đã có phụ đề. */
function epDone(f, e) {
  const p = e.project;
  const langs = p.target_lang
    ? `${LANG_VI(p.source_lang || '?')} → ${LANG_VI(p.target_lang)}`
    : `${LANG_VI(p.source_lang || '?')} (chưa dịch)`;
  const files = p.files || [];
  const out = files.length
    ? `Đã xuất: <span class="ep-files">${files.map(x =>
        `<a href="${API_BASE}/api/projects/${p.id}/files/${encodeURIComponent(x.name)}" download
            title="${esc(x.name)} · ${fmtBytes(x.size)}">${esc(x.kind.toUpperCase())}</a>`).join('')}</span>`
    : '<span style="color:var(--dim)">Chưa xuất file nào</span>';

  return `
  <div class="ep${p.video_ok ? '' : ' gone'}" data-no="${e.no}" data-id="${p.id}">
    ${libraryCovers.episode(f, e)}
    <div class="ep-info">
      <div class="line1" title="${esc(p.video_name)}">
        ${e.title ? esc(e.title) + ' · ' : ''}${langs} · ${p.cue_count} dòng · ${fmtLength(p.duration)}
      </div>
      <div class="line2">
        ${out}
        ${p.video_ok ? '' : ' · <span class="warn">video gốc đã mất — chỉ xuất được file chữ</span>'}
      </div>
      ${e.description ? `<div class="ep-desc">${esc(e.description)}</div>` : ''}
    </div>
    <div class="ep-ops">
      ${epWatch(p)}
      <button class="btn sm ep-open">${f.role === 'viewer' ? 'Xem kịch bản' : 'Mở ra sửa'}</button>
      ${f.role !== 'viewer' ? `<button class="btn sm ghost ep-edit" title="Tên và mô tả tập" aria-label="Tên và mô tả tập ${e.no}">${icon('pencil')}</button>` : ''}
      ${f.role === 'owner' ? `<button class="btn sm danger ep-del">${icon('trash')} Xoá tập</button>` : ''}
    </div>
  </div>`;
}

/** Tập đã tạo nhưng chưa có video. */
function epTodo(f, e) {
  return `
  <div class="ep todo-ep" data-no="${e.no}">
    ${libraryCovers.episode(f, e)}
    <div class="ep-info">
      <div class="line1">${e.title ? esc(e.title) : 'Chưa đặt tên tập'}
        ${e.duration ? `<span class="muted"> · ${fmtLength(e.duration)}</span>` : ''}</div>
      <div class="line2">
        ${e.stale
          ? '<span class="warn">Phụ đề của tập này đã bị xoá</span>'
          : '<span style="color:var(--dim)">Chưa có video — cần dán link hoặc upload</span>'}
      </div>
      ${e.description ? `<div class="ep-desc">${esc(e.description)}</div>` : ''}
    </div>
    <div class="ep-ops">
      ${f.role !== 'viewer' ? `<button class="btn sm primary ep-src">${icon('import')} Đưa video vào</button>
      <button class="btn sm ghost ep-edit" title="Tên và mô tả tập" aria-label="Tên và mô tả tập ${e.no}">${icon('pencil')}</button>` : ''}
      ${f.role === 'owner' ? `<button class="btn sm danger ep-rm" title="Bỏ tập này khỏi bộ" aria-label="Bỏ tập ${e.no} khỏi bộ">${icon('trash')}</button>` : ''}
    </div>
  </div>`;
}

function looseSection(loose) {
  return `
  <div class="sr open loosebox" data-film="">
    <div class="sr-top" style="cursor:default">
      ${libraryCovers.shelf(loose)}
      <div class="sr-main">
        <span class="edition-label">Phim lẻ</span>
        <span class="sr-name">Chưa thuộc bộ nào — ${loose.length} video</span>
        <span class="sr-when">Làm trước khi tạo bộ, hoặc upload lẻ. Gán vào bộ để gom lại.</span>
      </div>
    </div>
    <div class="sr-body">
      <div class="eplist">${loose.map(p => `
        <div class="ep${p.video_ok ? '' : ' gone'}" data-id="${p.id}">
          ${libraryCovers.loose(p)}
          <div class="ep-info">
            <div class="line1" title="${esc(p.video_name)}">${esc(p.video_name)}</div>
            <div class="line2">${p.cue_count} dòng · ${fmtLength(p.duration)} ·
              ${p.target_lang ? `${LANG_VI(p.source_lang || '?')} → ${LANG_VI(p.target_lang)}`
                              : LANG_VI(p.source_lang || '?')}${p.video_ok ? '' : ' · <span class="warn">Mất video gốc</span>'}</div>
          </div>
          <div class="ep-ops">
            ${epWatch(p)}
            ${p.role === 'owner' ? '<button class="btn sm lo-assign">Gán vào bộ</button>' : ''}
            <button class="btn sm lo-open">${p.role === 'viewer' ? 'Xem kịch bản' : 'Mở ra sửa'}</button>
            ${p.role === 'owner' ? `<button class="btn sm danger lo-del" title="Xoá video này" aria-label="Xoá video này">${icon('trash')}</button>` : ''}
          </div>
        </div>`).join('')}</div>
    </div>
  </div>`;
}

function bindFilm(f, box) {
  const card = $(`.sr[data-film="${f.id}"]`, box);
  if (!card) return;

  $('.sr-top', card).addEventListener('click', e => {
    if (e.target.closest('button')) return;
    card.classList.toggle('open');
  });
  $('.f-pin', card)?.addEventListener('click', () => togglePinFilm(f.id));
  $('.f-crew', card).addEventListener('click', () => openRoster('films', f.id));
  $('.f-addep', card)?.addEventListener('click', () => addEpisode(f));
  $('.f-rename', card)?.addEventListener('click', () => renameFilm(f));
  $('.f-desc', card)?.addEventListener('click', () => describeFilm(f));
  $('.f-del', card)?.addEventListener('click', () => deleteFilm(f));

  $$('.ep', card).forEach(row => {
    const no = +row.dataset.no;
    const ep = f.episodes.find(x => x.no === no);
    $('.ep-open', row)?.addEventListener('click', () => openProject(row.dataset.id));
    $('.ep-watch', row)?.addEventListener('click', e => {
      const b = e.currentTarget;
      showVideo(`${API_BASE}/api/projects/${row.dataset.id}/files/${encodeURIComponent(b.dataset.name)}?download=0`,
        `Tập ${row.dataset.no} — ${b.dataset.what}`);
    });
    $('.ep-edit', row)?.addEventListener('click', () => editEpisode(f, ep));
    $('.ep-del', row)?.addEventListener('click', () => removeEpisode(f, ep, true));
    $('.ep-rm', row)?.addEventListener('click', () => removeEpisode(f, ep, false));
    if (!$('.ep-open', row)) $('.ep-edit', row)?.addEventListener('click', () => editEpisode(f, ep));
    $('.ep-src', row)?.addEventListener('click', () => giveSource(f, ep));
  });
}

function bindLoose(loose, box) {
  const card = $('.loosebox', box);
  if (!card) return;
  $$('.ep', card).forEach(row => {
    const p = loose.find(x => x.id === row.dataset.id);
    $('.lo-open', row)?.addEventListener('click', () => openProject(row.dataset.id));
    $('.ep-watch', row)?.addEventListener('click', e => {
      const b = e.currentTarget;
      showVideo(`${API_BASE}/api/projects/${row.dataset.id}/files/${encodeURIComponent(b.dataset.name)}?download=0`,
        `${p.video_name} — ${b.dataset.what}`);
    });
    $('.lo-del', row)?.addEventListener('click', () => deleteProject(p, null));
    $('.lo-assign', row)?.addEventListener('click', () => assignLoose(p));
  });
}

/** "hôm nay 13:09" dễ đọc hơn "13:09:59 12/8/2026". */
function fmtWhen(ts) {
  const d = new Date(ts * 1000);
  const hm = d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
  const day = new Date(d).setHours(0, 0, 0, 0);
  const today = new Date().setHours(0, 0, 0, 0);
  const diff = Math.round((today - day) / 86400000);
  if (diff === 0) return `hôm nay ${hm}`;
  if (diff === 1) return `hôm qua ${hm}`;
  if (diff < 7) return `${diff} ngày trước, ${hm}`;
  return d.toLocaleDateString('vi-VN') + ' ' + hm;
}

/* ---------------------- tạo bộ phim / thêm tập -------------------------- */
$('#filmNew').addEventListener('click', () => {
  refreshTeamChoices().catch(e => toast(e.message, 'err'));
  $('#filmForm').classList.remove('hide');
  $('#filmName').focus();
});
$('#filmCancel').addEventListener('click', () => {
  $('#filmForm').classList.add('hide');
  $('#filmName').value = ''; $('#filmUrl').value = '';
});
$('#filmSave').addEventListener('click', createFilm);

async function createFilm() {
  const name = $('#filmName').value.trim();
  const input = $('#filmUrl');
  let url = input.value.trim();
  if (url) {
    try { url = input.value = videoLink(url); }
    catch (e) { input.focus(); return toast(e.message, 'warn'); }
  }
  if (!name && !url) return toast('Đặt tên bộ phim, hoặc dán link để tool tự lấy tên.', 'warn');

  const btn = $('#filmSave');
  btn.disabled = true;
  btn.textContent = url ? 'Đang đọc link…' : 'Đang tạo…';
  try {
    const r = await api('/api/films', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, url, team_id: $('#filmTeam').value || null, description: $('#filmDesc').value.trim() }),
    });
    const n = (r.film.episodes || []).length;
    toast(`Đã tạo bộ "${r.film.name}"${n ? ` với ${n} tập` : ''}.`, 'ok', 4000);
    if (r.adopted) toast(`Tự gắn ${r.adopted} tập bạn đã làm trước đó vào bộ này.`, 'ok', 7000);
    $('#filmCancel').click();
    await loadProjects();
  } catch (e) {
    toast('Không tạo được: ' + e.message, 'err', 10000);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Tạo bộ phim';
  }
}

async function renameFilm(f) {
  const name = await askInput('Tên bộ phim:', f.name);
  if (name === null) return;
  try {
    await api(`/api/films/${f.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
  } catch (e) {
    return toast('Không đổi được tên: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function describeFilm(f) {
  const description = await askInput('Mô tả bộ phim (nội dung, thể loại, nguồn, ghi chú):', f.description || '', { multiline: true, ok: 'Lưu' });
  if (description === null) return;
  try {
    await api(`/api/films/${f.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ description }),
    });
  } catch (e) {
    return toast('Không lưu được mô tả: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function editEpisode(f, ep) {
  const title = await askInput(`Tên tập ${ep.no}:`, ep.title || '');
  if (title === null) return;
  const description = await askInput(`Mô tả tập ${ep.no} (nội dung, nhân vật, ghi chú):`, ep.description || '', { multiline: true, ok: 'Lưu' });
  if (description === null) return;
  try {
    await api(`/api/films/${f.id}/episodes/${ep.no}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, description }),
    });
  } catch (e) {
    return toast('Không lưu được: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function deleteFilm(f) {
  const ok = await askConfirm(
    `Xoá bộ "${f.name}"?\n\n`
    + `Bộ này có ${f.total} tập, trong đó ${f.done} tập đã có phụ đề.\n`
    + 'Xoá bộ là mất luôn phụ đề và file đã xuất của những tập đó.\n'
    + 'File video gốc trên máy bạn không bị đụng tới.'
  );
  if (!ok) return;
  try {
    const r = await api(`/api/films/${f.id}?with_jobs=1&with_source=1`, { method: 'DELETE' });
    toast(`Đã xoá bộ, dọn ${r.removed} tập, giải phóng ${fmtBytes(r.freed)}.`, 'ok', 4500);
  } catch (e) {
    return toast('Xoá không được: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function addEpisode(f) {
  const used = f.episodes.map(e => e.no);
  const next = used.length ? Math.max(...used) + 1 : 1;
  const raw = await askInput(`Thêm tập số mấy?\n\n(bộ đang có: ${used.join(', ') || 'chưa có tập nào'})`, next);
  if (raw === null) return;
  const no = parseInt(raw, 10);
  if (!Number.isFinite(no) || no < 1) return toast('Số tập phải là số từ 1 trở lên.', 'warn');
  try {
    await api(`/api/films/${f.id}/episodes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ no }),
    });
    toast(`Đã thêm tập ${no}. Giờ bấm "Đưa video vào" để làm nó.`, 'ok', 5000);
  } catch (e) {
    return toast('Không thêm được tập: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function removeEpisode(f, ep, hasJob) {
  if (!ep) return;
  const ok = await askConfirm(hasJob
    ? `Xoá tập ${ep.no} của "${f.name}"?\n\nMất phụ đề và file đã xuất của tập này.\nCác tập khác vẫn còn.`
    : `Bỏ tập ${ep.no} khỏi bộ "${f.name}"?\n\nTập này chưa có video nên không mất gì cả.`);
  if (!ok) return;
  try {
    const r = await api(`/api/films/${f.id}/episodes/${ep.no}?with_job=1&with_source=1`,
      { method: 'DELETE' });
    toast(r.freed ? `Đã xoá tập ${ep.no}, giải phóng ${fmtBytes(r.freed)}.`
                  : `Đã bỏ tập ${ep.no}.`, 'ok', 3500);
  } catch (e) {
    return toast('Xoá không được: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

/* -------- bước 3 của luồng: đưa video vào một tập cụ thể --------------- */

/** Đặt tập đang làm, về bước 1, và dán sẵn link/phần nếu bộ có link. */
async function giveSource(f, ep) {
  S.target = { filmId: f.id, filmName: f.name, no: ep.no };
  renderTargetBar();
  goStep(1);
  // Ô nguồn nằm dưới thư viện phim; goStep(1) cuộn lên đầu trang nên người
  // dùng không thấy gì đổi. Cuộn tới thanh "Đang làm tập…" ngay trên ô nguồn.
  $('#targetBar').scrollIntoView({ behavior: uiScrollBehavior(), block: 'start' });

  if (!f.url) {
    setSource('file');
    toast(`Đang làm tập ${ep.no} của "${f.name}" — chọn video từ máy hoặc dán link.`, 'ok', 7000);
    return;
  }
  setSource('url');
  $('#urlInput').value = f.url;
  $('#urlInput').dispatchEvent(new Event('input', { bubbles: true }));
  const info = await inspectLink();
  if (!info) {
    toast(`Không đọc được link của bộ "${f.name}" — xem lỗi ngay dưới ô link, sửa link hoặc chọn file từ máy.`,
      'err', 9000);
    return;
  }
  if (!info.multi) {
    toast(`Đã dán link cho tập ${ep.no} — bấm "Tiếp tục →".`, 'ok', 6000);
    return;
  }
  const el = $(`.part[data-part="${ep.no}"]`);
  if (el) {
    el.click();
    el.scrollIntoView({ behavior: uiScrollBehavior(), block: 'center' });
    toast(`Đã chọn phần ${ep.no} — bấm "Tiếp tục →".`, 'ok', 6000);
    return;
  }
  toast(`Link không có phần ${ep.no} — chọn phần khác trong danh sách.`, 'warn', 8000);
}

function renderTargetBar() {
  const bar = $('#targetBar');
  if (!S.target) {
    bar.classList.add('hide');
    bar.innerHTML = '';
    return;
  }
  bar.innerHTML = `${icon('target')} Đang làm <b>tập ${S.target.no}</b> của bộ <b>${esc(S.target.filmName)}</b>
    — xong sẽ tự gắn vào đúng tập này.
    <button class="btn ghost" id="targetClear">Bỏ, làm video lẻ</button>`;
  bar.classList.remove('hide');
  $('#targetClear').addEventListener('click', () => {
    S.target = null;
    renderTargetBar();
    toast('Đã bỏ — video này sẽ không gắn vào bộ nào.', 'ok', 3500);
  });
}

/** Gán một video lẻ (đã làm rồi) vào một tập của bộ nào đó. */
async function assignLoose(p) {
  const films = (S.dash?.films || []).filter(f => f.role !== 'viewer');
  if (!films.length) return toast('Chưa có bộ phim nào. Tạo bộ trước đã.', 'warn', 6000);

  const menu = films.map((f, i) => `${i + 1}. ${f.name} (${f.done}/${f.total} tập)`).join('\n');
  const pick = await askInput(`Gán "${p.video_name}" vào bộ nào?\n\n${menu}\n\nNhập số:`, '1');
  if (pick === null) return;
  const film = films[parseInt(pick, 10) - 1];
  if (!film) return toast('Số không hợp lệ.', 'warn');

  const free = film.episodes.filter(e => !e.project).map(e => e.no);
  if (!free.length) return toast(`Bộ "${film.name}" không còn tập nào trống.`, 'warn', 7000);
  const rawNo = await askInput(`Gán vào tập số mấy của "${film.name}"?\n\nCác tập còn trống: ${free.join(', ')}`,
    free[0]);
  if (rawNo === null) return;

  try {
    await api(`/api/films/${film.id}/episodes/${parseInt(rawNo, 10)}/bind`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job: p.id }),
    });
    toast(`Đã gán vào tập ${rawNo} của "${film.name}".`, 'ok', 4000);
  } catch (e) {
    return toast('Không gán được: ' + e.message, 'err', 9000);
  }
  loadProjects();
}

async function openProject(id) {
  let p;
  try {
    p = await api(`/api/projects/${id}`);
  } catch (e) {
    return toast('Không mở được dự án: ' + e.message, 'err', 9000);
  }
  if (!Array.isArray(p.cues)) return toast('Không đọc được kịch bản của dự án.', 'warn');
  if (p.role === 'viewer') return showScriptProof(p);

  S.jobId = id;                       // xuất file vẫn dùng state.json của job này
  S.projectId = id;
  S.projectName = p.video_name || 'Dự án đã lưu';
  S.videoSrc = p.video_ok ? `${API_BASE}/api/projects/${id}/video` : '';
  S.cues = p.cues.map(c => ({ ...c }));
  S.dubScript = null;
  $('#dubShorten').checked = !!p.dub_review?.shorten;
  applyCharacters(p.characters || []);   // tên vai & giọng đã chọn lần trước
  useDetectedProfiles(p.speakers);
  S.analyzed = {
    dub_review: p.dub_review,
    role: p.role,
    revision: p.revision, source_lang: p.source_lang, target_lang: p.target_lang,
    duration: p.duration, width: p.width, height: p.height,
    cue_count: p.cue_count, speakers: p.speakers || [], speech_gaps: p.speech_gaps || [],
    hardsub: p.hardsub || null,
  };
  S.display = p.target_lang ? 'second' : 'main';
  restoreReadingMix(p.dub_review?.playback);
  if (p.source_lang) $('#srcLang').value = p.source_lang;
  if (p.target_lang) $('#tgtLang').value = p.target_lang;

  unlock(2);   // quay lại bước 2 để dịch lại được, không phải tải video lên lại
  unlock(4);
  goStep(4);
  setupEditor();
  // Dự án đã từng xuất bản lồng tiếng -> cho nghe lại ngay ở màn hình xem
  const dubbed = (p.files || []).filter(f => /\.longtieng\.mp4$/i.test(f.name)).pop();
  setMonitorOutput(dubbed && p.video_ok ? {
    url: `${API_BASE}/api/projects/${id}/files/${encodeURIComponent(dubbed.name)}?download=0`,
    label: 'Bản lồng tiếng',
    burned: (p.files || []).some(f => /\.hardsub\.mp4$/i.test(f.name)),
  } : null);
  // Thanh bước phía trên phải ghi dự án vừa mở, không phải video làm trước đó trong phiên
  updateStepSummary();
  const nm = p.video_name || 'Dự án đã lưu';
  $('#step1Sub').textContent = nm.length > 28 ? nm.slice(0, 27) + '…' : nm;
  toast(`Đã mở "${p.video_name}" — ${p.cue_count} dòng.`, 'ok', 3500);
  if (!p.video_ok) {
    toast('Video gốc không còn trên máy: vẫn sửa & xuất được phụ đề, nhưng không xem trước '
      + 'và không nung vào video.', 'warn', 11000);
  }
}

async function deleteProject(ep, group) {
  const what = group && !group.standalone && ep.part
    ? `tập ${ep.part} của bộ "${group.name}"`
    : `"${ep.video_name}"`;
  const ok = await askConfirm(
    `Xoá ${what}?\n\n`
    + 'CHỈ xoá tập này, các tập khác trong bộ vẫn còn.\n\n'
    + 'Mất: phụ đề đã làm, các file đã xuất, và bản video mà tool đang giữ.\n'
    + 'File video gốc trên máy bạn thì không bị đụng tới.'
  );
  if (!ok) return;
  try {
    // with_source: dọn luôn bản video tool đang giữ, nếu không dự án nào khác dùng
    const r = await api(`/api/projects/${ep.id}?with_source=1`, { method: 'DELETE' });
    toast(`Đã xoá, giải phóng ${fmtBytes(r.freed)}.`, 'ok', 3500);
  } catch (e) {
    return toast('Xoá không được: ' + e.message, 'err', 9000);
  }
  if (S.projectId === ep.id) { S.projectId = null; S.videoSrc = ''; }
  loadProjects();
}

$('#projReload').addEventListener('click', loadProjects);
