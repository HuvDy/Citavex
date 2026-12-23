/* Citavex Frontend Logic */
const state = {
  config: null,
  papers: [],
  collections: [],
  stats: null,
  selectedId: null,
  selectedPaper: null,
  inspTab: 'details',
  filter: { mode: 'all', collection: '', tag: '', q: '', sort: 'date_added', dir: 'desc' },
  citeStyle: 'apa',
};

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $('toasts').appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) throw new Error(data?.error || `HTTP ${res.status}`);
  return data;
}

function openModal(id) { $(id).classList.add('open'); }
function closeModal(id) {
  $(id).classList.remove('open');
  if (id === 'pdfModal') $('pdfFrame').src = 'about:blank';
}

function filterQuery(all = false) {
  const p = new URLSearchParams();
  if (!all) {
    if (state.filter.collection) p.set('collection', state.filter.collection);
    if (state.filter.tag) p.set('tag', state.filter.tag);
    if (['unread', 'reading', 'read'].includes(state.filter.mode)) p.set('status', state.filter.mode);
    if (state.filter.mode === 'starred') p.set('starred', '1');
    if (state.filter.q) p.set('q', state.filter.q);
  }
  p.set('sort', state.filter.sort);
  p.set('dir', state.filter.dir);
  return p.toString();
}

async function loadAll() {
  try {
    const [cfg, stats, cols] = await Promise.all([
      api('/api/config'),
      api('/api/stats'),
      api('/api/collections'),
    ]);
    state.config = cfg;
    state.stats = stats;
    state.collections = cols.collections;
    state.citeStyle = cfg.default_citation_style || 'apa';
    renderSidebar();
    renderStoragePill();
    await loadPapers();
  } catch (e) {
    toast(`Load failed: ${e.message}`, 'err');
  }
}

function renderStoragePill() {
  if (!state.config) return;
  const offline = state.config.offline_mode !== false;
  const pill = $('btnToggleOffline');
  if (pill) {
    pill.className = 'offline-pill' + (offline ? '' : ' online');
    $('offlineLabel').textContent = offline ? 'Offline' : 'Online OK';
    $('offlineDot').className = 'dot' + (offline ? '' : ' drive');
  }
}

function renderSidebar() {
  if (state.stats) {
    $('cnt-all').textContent = state.stats.total;
    $('cnt-unread').textContent = state.stats.unread;
    $('cnt-reading').textContent = state.stats.reading;
    $('cnt-read').textContent = state.stats.read;
    $('cnt-starred').textContent = state.stats.starred;
    $('inboxBadgeTop').textContent = state.stats.inbox_pending;
    const nb = $('alertNavBadge');
    if (nb) {
      const uc = state.stats.unread_notifications || 0;
      nb.textContent = uc;
      nb.style.display = uc > 0 ? 'inline-block' : 'none';
    }
    const tc = $('tagCloud');
    if (!state.stats.tags.length) {
      tc.innerHTML = '<span class="muted">No tags yet</span>';
    } else {
      tc.innerHTML = state.stats.tags.slice(0, 28).map((t) =>
        `<button class="tag-chip ${state.filter.tag === t.name ? 'active' : ''}" data-tag="${esc(t.name)}">${esc(t.name)} (${t.count})</button>`
      ).join('');
      tc.querySelectorAll('.tag-chip').forEach((btn) => {
        btn.onclick = () => {
          state.filter.tag = state.filter.tag === btn.dataset.tag ? '' : btn.dataset.tag;
          renderSidebar();
          loadPapers();
        };
      });
    }
  }

  document.querySelectorAll('.side-item[data-filter]').forEach((el) => {
    el.classList.toggle('active', !state.filter.collection && state.filter.mode === el.dataset.filter);
  });

  const cl = $('collectionsList');
  cl.innerHTML = state.collections.map((c) => `
    <button class="side-item ${state.filter.collection === c.id ? 'active' : ''}" data-col="${esc(c.id)}">
      <span class="side-label"><span class="col-dot" style="background:${esc(c.color || '#1f4e79')}"></span>${esc(c.name)}</span>
      <span class="badge">${c.paper_count || 0}</span>
    </button>
  `).join('');
  cl.querySelectorAll('.side-item').forEach((btn) => {
    btn.onclick = () => {
      state.filter.collection = state.filter.collection === btn.dataset.col ? '' : btn.dataset.col;
      if (state.filter.collection) state.filter.mode = 'all';
      renderSidebar();
      loadPapers();
    };
  });

  // Matrix collection selector
  const mc = $('matrixCollection');
  const prev = mc.value;
  mc.innerHTML = '<option value="">All Collections</option>' +
    state.collections.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
  mc.value = prev;
}

async function loadPapers() {
  const data = await api('/api/papers?' + filterQuery());
  state.papers = data.papers;
  renderTable();
  if (state.selectedId && !state.papers.some((p) => p.id === state.selectedId)) {
    state.selectedId = null;
    state.selectedPaper = null;
    renderInspector();
  }
}

function renderTable() {
  const body = $('papersBody');
  const empty = $('emptyState');
  if (!state.papers.length) {
    body.innerHTML = '';
    empty.style.display = 'block';
    return;
  }
  empty.style.display = 'none';
  body.innerHTML = state.papers.map((p) => {
    const authors = (p.authors || []).slice(0, 3).join(', ') + ((p.authors || []).length > 3 ? ' et al.' : '');
    const sel = p.id === state.selectedId ? 'selected' : '';
    return `
      <tr class="paper-row ${sel}" data-id="${esc(p.id)}">
        <td><button class="star-btn ${p.starred ? 'on' : ''}" data-star="${esc(p.id)}" title="Favorite">${p.starred ? '★' : '☆'}</button></td>
        <td>
          <div class="paper-title-cell">${esc(p.title)}${p.pdf_exists ? '<span class="pdf-tag">PDF</span>' : ''}</div>
          <div class="paper-sub">${esc(authors || 'Unknown authors')}${p.cite_key ? ` · <code>${esc(p.cite_key)}</code>` : ''}</div>
        </td>
        <td>${esc(p.year || '—')}</td>
        <td title="${esc(p.venue)}">${esc(p.venue || '—')}</td>
        <td><span class="status-pill ${esc(p.status)}">${esc(p.status)}</span></td>
        <td>${p.annotation_count || 0}</td>
      </tr>
    `;
  }).join('');

  body.querySelectorAll('.paper-row').forEach((tr) => {
    tr.onclick = (e) => {
      if (e.target.dataset.star) return;
      selectPaper(tr.dataset.id);
    };
  });
  body.querySelectorAll('.star-btn').forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const id = btn.dataset.star;
      const p = state.papers.find((x) => x.id === id);
      if (!p) return;
      await api(`/api/papers/${id}`, { method: 'PUT', body: JSON.stringify({ starred: !p.starred }) });
      await loadAll();
    };
  });
}

async function selectPaper(id) {
  state.selectedId = id;
  document.querySelectorAll('.paper-row').forEach((tr) => tr.classList.toggle('selected', tr.dataset.id === id));
  const paper = await api(`/api/papers/${id}`);
  state.selectedPaper = paper;
  renderInspector();
}

function renderInspector() {
  const p = state.selectedPaper;
  if (!p) {
    $('inspEmpty').style.display = 'block';
    $('inspContent').style.display = 'none';
    return;
  }
  $('inspEmpty').style.display = 'none';
  $('inspContent').style.display = 'flex';
  $('inspTitle').textContent = p.title;
  $('btnOpenPdf').style.display = p.pdf_exists ? 'inline-flex' : 'none';
  document.querySelectorAll('.insp-tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === state.inspTab));

  const body = $('inspBody');
  if (state.inspTab === 'details') {
    const colIds = new Set((p.collections || []).map((c) => c.id));
    body.innerHTML = `
      <div class="field"><label>Title</label><input id="fTitle" value="${esc(p.title)}" /></div>
      <div class="field"><label>Authors (semicolon separated)</label><input id="fAuthors" value="${esc((p.authors || []).join('; '))}" /></div>
      <div class="field-row-3">
        <div class="field"><label>Year</label><input id="fYear" value="${esc(p.year)}" /></div>
        <div class="field"><label>Status</label>
          <select id="fStatus">
            <option value="unread" ${p.status === 'unread' ? 'selected' : ''}>Unread</option>
            <option value="reading" ${p.status === 'reading' ? 'selected' : ''}>Reading</option>
            <option value="read" ${p.status === 'read' ? 'selected' : ''}>Read</option>
          </select>
        </div>
        <div class="field"><label>Rating</label>
          <select id="fRating">
            ${[0,1,2,3,4,5].map((r) => `<option value="${r}" ${Number(p.rating) === r ? 'selected' : ''}>${r ? '★'.repeat(r) : 'None'}</option>`).join('')}
          </select>
        </div>
      </div>
      <div class="field"><label>Journal / Venue</label><input id="fVenue" value="${esc(p.venue)}" /></div>
      <div class="field-row-3">
        <div class="field"><label>Vol</label><input id="fVol" value="${esc(p.volume)}" /></div>
        <div class="field"><label>Issue</label><input id="fIssue" value="${esc(p.issue)}" /></div>
        <div class="field"><label>Pages</label><input id="fPages" value="${esc(p.pages)}" /></div>
      </div>
      <div class="field-row">
        <div class="field"><label>DOI</label><input id="fDoi" value="${esc(p.doi)}" /></div>
        <div class="field"><label>arXiv ID</label><input id="fArxiv" value="${esc(p.arxiv_id)}" /></div>
      </div>
      <div class="field-row">
        <div class="field"><label>Cite Key</label><input id="fCiteKey" value="${esc(p.cite_key)}" /></div>
        <div class="field"><label>Tags (comma separated)</label><input id="fTags" value="${esc((p.tags || []).join(', '))}" /></div>
      </div>
      <div class="field">
        <label>Collections</label>
        <div class="col-check-list">
          ${state.collections.map((c) => `
            <label class="col-check"><input type="checkbox" class="fColChk" value="${esc(c.id)}" ${colIds.has(c.id) ? 'checked' : ''} style="width:auto;" /> ${esc(c.name)}</label>
          `).join('')}
        </div>
      </div>
      <div class="field"><label>Abstract</label><textarea id="fAbstract" style="min-height:95px;">${esc(p.abstract)}</textarea></div>
      <button class="btn btn-primary" style="width:100%;" id="btnSaveDetails">Save Details</button>
    `;
    $('btnSaveDetails').onclick = async () => {
      const checkedCols = [...body.querySelectorAll('.fColChk:checked')].map((el) => el.value);
      await api(`/api/papers/${p.id}`, {
        method: 'PUT',
        body: JSON.stringify({
          title: $('fTitle').value,
          authors: $('fAuthors').value,
          year: $('fYear').value,
          status: $('fStatus').value,
          rating: Number($('fRating').value),
          venue: $('fVenue').value,
          volume: $('fVol').value,
          issue: $('fIssue').value,
          pages: $('fPages').value,
          doi: $('fDoi').value,
          arxiv_id: $('fArxiv').value,
          cite_key: $('fCiteKey').value,
          tags: $('fTags').value,
          abstract: $('fAbstract').value,
          collection_ids: checkedCols,
        }),
      });
      toast('Saved & synced to Markdown note', 'ok');
      await loadAll();
      await selectPaper(p.id);
    };
  } else if (state.inspTab === 'citations') {
    const cites = p.citations || {};
    body.innerHTML = `
      <div class="field">
        <label>Citation Style</label>
        <select id="citeStyleSel">
          ${['apa','ieee','mla','chicago','harvard'].map((s) => `<option value="${s}" ${state.citeStyle === s ? 'selected' : ''}>${s.toUpperCase()}</option>`).join('')}
        </select>
      </div>
      <div class="citation-box" id="citePreview">${esc(cites[state.citeStyle] || '')}</div>
      <button class="btn btn-primary btn-sm" id="btnCopyFormatted">Copy Formatted Citation</button>
      <div class="field" style="margin-top:16px;">
        <label>BibTeX Entry</label>
        <div class="code-box">${esc(p.bibtex || '')}</div>
        <button class="btn btn-sm" style="margin-top:6px;" onclick="copyText(state.selectedPaper.bibtex, 'BibTeX copied')">Copy BibTeX</button>
      </div>
      <div class="field" style="margin-top:14px;">
        <label>RIS Entry (EndNote / Zotero / Mendeley)</label>
        <div class="code-box">${esc(p.ris || '')}</div>
        <button class="btn btn-sm" style="margin-top:6px;" onclick="copyText(state.selectedPaper.ris, 'RIS copied')">Copy RIS</button>
      </div>
    `;
    $('citeStyleSel').onchange = (e) => {
      state.citeStyle = e.target.value;
      $('citePreview').textContent = cites[state.citeStyle] || '';
    };
    $('btnCopyFormatted').onclick = () => copyText(cites[state.citeStyle] || '', `${state.citeStyle.toUpperCase()} citation copied`);
  } else if (state.inspTab === 'notes') {
    const anns = p.annotations || [];
    body.innerHTML = `
      <div class="field">
        <label>Reading Notes (Markdown — auto-saved to library\\notes\\)</label>
        <textarea id="fNotesMd" style="min-height:110px;">${esc(p.notes_md || '')}</textarea>
        <button class="btn btn-primary btn-sm" style="margin-top:6px;" id="btnSaveNotesMd">Save Notes</button>
      </div>
      <hr style="border:0; border-top:1px solid var(--border); margin:14px 0;" />
      <div style="font-weight:700; margin-bottom:8px;">Add Highlight / Page Note</div>
      <div class="field-row">
        <div class="field"><label>Page</label><input id="nPage" type="number" min="1" value="1" /></div>
        <div class="field"><label>Kind</label>
          <select id="nKind">
            <option value="highlight">Highlight</option>
            <option value="finding">Key Finding</option>
            <option value="note">Note</option>
          </select>
        </div>
      </div>
      <div class="field"><label>Quote</label><textarea id="nQuote" placeholder="Quoted passage..."></textarea></div>
      <div class="field"><label>Comment</label><textarea id="nNote" placeholder="Your insight or critique..."></textarea></div>
      <button class="btn btn-accent btn-sm" id="btnAddAnn">Add Annotation</button>
      <div style="margin-top:14px;">
        ${anns.map((a) => renderAnnCard(a)).join('') || '<div class="muted">No highlights yet.</div>'}
      </div>
    `;
    $('btnSaveNotesMd').onclick = async () => {
      await api(`/api/papers/${p.id}`, { method: 'PUT', body: JSON.stringify({ notes_md: $('fNotesMd').value }) });
      toast('Notes saved', 'ok');
    };
    $('btnAddAnn').onclick = async () => {
      await api(`/api/papers/${p.id}/annotations`, {
        method: 'POST',
        body: JSON.stringify({ page_num: Number($('nPage').value || 1), kind: $('nKind').value, quote: $('nQuote').value, note: $('nNote').value }),
      });
      toast('Annotation saved', 'ok');
      await selectPaper(p.id);
      await loadAll();
    };
    wireAnnDeletes(body);
  } else if (state.inspTab === 'extract') {
    const ext = p.extraction || {};
    const fields = [
      ['research_question', 'Research Question / Objective'],
      ['methodology', 'Methodology / Experimental Design'],
      ['dataset_sample', 'Dataset / Sample Size'],
      ['key_findings', 'Key Findings & Claims'],
      ['metrics_results', 'Quantitative Metrics / Results'],
      ['limitations', 'Limitations / Research Gaps'],
      ['relevance', 'Relevance to My Literature Review'],
    ];
    body.innerHTML = `
      <p class="muted" style="margin-top:0;">Structured data extracted here populates your <strong>Literature Matrix</strong> and exports to CSV / Markdown.</p>
      ${fields.map(([k, lbl]) => `
        <div class="field"><label>${lbl}</label><textarea data-ext="${k}">${esc(ext[k] || '')}</textarea></div>
      `).join('')}
      <button class="btn btn-primary" style="width:100%;" id="btnSaveExtract">Save Extracted Data</button>
    `;
    $('btnSaveExtract').onclick = async () => {
      const payload = {};
      body.querySelectorAll('[data-ext]').forEach((el) => { payload[el.dataset.ext] = el.value; });
      await api(`/api/papers/${p.id}`, { method: 'PUT', body: JSON.stringify({ extraction: payload }) });
      toast('Extraction data saved', 'ok');
      await selectPaper(p.id);
    };
  }
}

function renderAnnCard(a) {
  return `
    <div class="ann-card ${esc(a.kind)}">
      <div class="ann-meta">
        <span><strong>p.${esc(a.page_num || 1)}</strong> · ${esc(a.kind)}</span>
        <button class="btn btn-ghost btn-sm" data-del-ann="${esc(a.id)}" style="padding:0 4px;">✕</button>
      </div>
      ${a.quote ? `<div class="ann-quote">${esc(a.quote)}</div>` : ''}
      ${a.note ? `<div>${esc(a.note)}</div>` : ''}
    </div>
  `;
}

function wireAnnDeletes(container) {
  container.querySelectorAll('[data-del-ann]').forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/annotations/${btn.dataset.delAnn}`, { method: 'DELETE' });
      toast('Annotation deleted');
      if (state.selectedId) {
        await selectPaper(state.selectedId);
        renderPdfAnnList();
        await loadAll();
      }
    };
  });
}

function copyText(txt, okMsg = 'Copied!') {
  navigator.clipboard.writeText(txt).then(() => toast(okMsg, 'ok')).catch(() => toast('Copy failed', 'err'));
}

// Matrix View
async function loadMatrix() {
  const col = $('matrixCollection').value;
  const qs = col ? `?collection=${encodeURIComponent(col)}` : '';
  const data = await api('/api/papers' + qs);
  const cols = ['research_question', 'methodology', 'dataset_sample', 'key_findings', 'metrics_results', 'limitations', 'relevance'];
  $('matrixBody').innerHTML = data.papers.map((p) => {
    const ext = p.extraction || {};
    const firstA = p.authors?.[0]?.split(',')[0] || 'Anon';
    return `
      <tr data-pid="${esc(p.id)}">
        <td><strong>${esc(firstA)} (${esc(p.year || 'n.d.')})</strong><br/><span class="muted">${esc(p.title)}</span></td>
        ${cols.map((k) => `<td><textarea data-pid="${esc(p.id)}" data-key="${k}">${esc(ext[k] || '')}</textarea></td>`).join('')}
      </tr>
    `;
  }).join('') || '<tr><td colspan="8" style="text-align:center; padding:32px;" class="muted">No papers yet. Import PDFs in the Library tab first.</td></tr>';

  $('matrixBody').querySelectorAll('textarea').forEach((ta) => {
    ta.onchange = async () => {
      const pid = ta.dataset.pid;
      const key = ta.dataset.key;
      await api(`/api/papers/${pid}`, { method: 'PUT', body: JSON.stringify({ extraction: { [key]: ta.value } }) });
      toast('Matrix cell saved', 'ok');
    };
  });
}

function exportFiltered(kind, all = false) {
  window.location.href = `/api/export/${kind}?${filterQuery(all)}`;
  toast(`Exported ${kind} (also saved in library\\exports\\)`, 'ok');
}

function exportMatrix(kind) {
  const col = $('matrixCollection').value;
  const qs = col ? `?collection=${encodeURIComponent(col)}` : '';
  window.location.href = `/api/export/${kind}${qs}`;
  toast(`Exported ${kind}`, 'ok');
}

// Reviews & Skills View
async function loadReviewsAndSkills() {
  const [revs, sks] = await Promise.all([api('/api/reviews'), api('/api/skills')]);
  const rl = $('reviewsList');
  if (!revs.reviews.length) {
    rl.innerHTML = '<div class="muted">No saved reviews yet. Click <strong>+ New Draft</strong> or ask Antigravity to run a literature review into <code>D:\\Antigravity\\library\\reviews\\</code>.</div>';
  } else {
    rl.innerHTML = revs.reviews.map((r, i) => `
      <div class="skill-item">
        <div class="skill-item-top">
          <strong>${esc(r.name)}</strong>
          <button class="btn btn-sm" data-open-rev="${i}">Open / Edit</button>
        </div>
        <div class="muted">${new Date(r.modified).toLocaleString()} · ${(r.size / 1024).toFixed(1)} KB</div>
      </div>
    `).join('');
    rl.querySelectorAll('[data-open-rev]').forEach((b) => {
      b.onclick = () => {
        const r = revs.reviews[Number(b.dataset.openRev)];
        $('reviewFileName').value = r.name;
        $('reviewFileContent').value = r.content;
        openModal('reviewModal');
      };
    });
  }
  $('skillsCount').textContent = sks.skills.length;
  $('skillsList').innerHTML = sks.skills.map((s) => `
    <div class="skill-item">
      <div class="skill-item-top">
        <span class="skill-name">${esc(s.name)}</span>
        <div style="display:flex; gap:6px; align-items:center;">
          <span class="source-pill">${esc(s.source || 'installed')}</span>
          <button class="btn btn-sm" onclick="copyText('Use the ${esc(s.name)} skill on my library in D:\\\\Antigravity', 'Prompt copied!')">Copy Prompt</button>
        </div>
      </div>
      <div class="skill-desc">${esc(s.description)}</div>
    </div>
  `).join('') || '<div class="muted">No skills found in D:\\Antigravity\\.agents\\skills\\</div>';
}

// Settings View
async function loadSettings() {
  const [cfg, drives] = await Promise.all([api('/api/config'), api('/api/detect-drive-folders')]);
  state.config = cfg;
  $('cfgLibraryRoot').value = cfg.library_root;
  $('cfgStorageMode').value = cfg.storage_mode;
  $('cfgCitationStyle').value = cfg.default_citation_style || 'apa';
  $('cfgOfflineMode').checked = cfg.offline_mode !== false;
  $('cfgAutoWatch').checked = !!cfg.auto_watch_inbox;
  $('cfgAutoFetch').checked = !!cfg.auto_fetch_metadata;
  $('cfgDesktopNotifs').checked = cfg.desktop_notifications !== false;
  $('cfgOllamaUrl').value = cfg.ollama_url || 'http://127.0.0.1:11434';
  $('pdfEngineInfo').textContent = `PDF Engine: ${cfg.pdf_engine}`;
  const dd = $('detectedDrives');
  if (!drives.folders.length) {
    dd.innerHTML = '<div class="muted">No cloud drive desktop folders detected automatically. You can still type any Google Drive / OneDrive / local path above.</div>';
  } else {
    dd.innerHTML = drives.folders.map((f) => `
      <div class="drive-option">
        <div><strong>${esc(f.label)}</strong><div class="muted">${esc(f.path)}</div></div>
        <button class="btn btn-sm" data-use-drive="${esc(f.path)}">Use This Drive</button>
      </div>
    `).join('');
    dd.querySelectorAll('[data-use-drive]').forEach((b) => {
      b.onclick = () => {
        $('cfgLibraryRoot').value = b.dataset.useDrive;
        $('cfgStorageMode').value = 'drive';
        toast('Click Save Settings to switch library location');
      };
    });
  }
}

// Upload PDFs
async function uploadPdfFiles(fileList) {
  const files = [...fileList].filter((f) => f.name.toLowerCase().endsWith('.pdf'));
  if (!files.length) return toast('Please choose PDF files', 'err');
  toast(`Importing ${files.length} PDF(s)...`);
  let ok = 0, dup = 0;
  for (const file of files) {
    try {
      const b64 = await new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(r.result);
        r.onerror = reject;
        r.readAsDataURL(file);
      });
      const res = await api('/api/papers/upload', {
        method: 'POST',
        body: JSON.stringify({
          filename: file.name,
          content_base64: b64,
          collection_ids: state.filter.collection ? [state.filter.collection] : [],
        }),
      });
      if (res.status === 'imported') ok++;
      else dup++;
    } catch (e) {
      toast(`Failed ${file.name}: ${e.message}`, 'err');
    }
  }
  toast(`Imported ${ok} PDF(s)${dup ? `, ${dup} duplicate(s) skipped` : ''}`, 'ok');
  await loadAll();
}

function openAddModal() {
  ['lookupInput','addTitle','addAuthors','addYear','addDoi','addArxiv','addVenue','addTags','addAbstract'].forEach((id) => $(id).value = '');
  openModal('addModal');
}

function openBibImportModal() {
  $('bibTextArea').value = '';
  $('bibFileInput').value = '';
  openModal('bibModal');
}

function renderPdfAnnList() {
  const p = state.selectedPaper;
  if (!p) return;
  $('pdfAnnList').innerHTML = (p.annotations || []).map((a) => renderAnnCard(a)).join('') || '<div class="muted">No annotations yet.</div>';
  wireAnnDeletes($('pdfAnnList'));
}

// --- Local AI Copilot ---
async function loadCopilot() {
  try {
    const [st, hist, mem] = await Promise.all([
      api('/api/agent/status'),
      api('/api/agent/history'),
      api('/api/agent/memory'),
    ]);
    $('agentEngineBadge').textContent = `· ${st.active_engine}${st.ollama.available ? ' (Ollama detected)' : ' (built-in offline)'}`;
    const sel = $('agentModelSelect');
    const ollamaOpts = (st.ollama.models || []).map((m) => `<option value="${esc(m)}">Ollama: ${esc(m)}</option>`).join('');
    sel.innerHTML = `<option value="auto">Auto (Smoothest Local)</option><option value="citavex-offline-smart">Built-in Offline Smart Engine</option>${ollamaOpts}`;
    sel.value = [...sel.options].some((o) => o.value === st.selected_model) ? st.selected_model : 'auto';

    const L = st.learning || {};
    $('learnStats').innerHTML = `
      <div class="stat-box"><div class="stat-num">${L.total_commands || 0}</div><div class="stat-lbl">Commands</div></div>
      <div class="stat-box"><div class="stat-num">${L.helpful_rate || 0}%</div><div class="stat-lbl">Helpful</div></div>
      <div class="stat-box"><div class="stat-num">${L.memory_entries || 0}</div><div class="stat-lbl">Learned Rules</div></div>
    `;

    const ch = $('chatHistory');
    if (!hist.history.length) {
      ch.innerHTML = '<div class="empty-state" style="padding:28px 16px;"><h3>Ask or command Citavex</h3><p>Try <code>status</code>, <code>help</code>, <code>summarize &lt;paper&gt;</code>, <code>extract all unread</code>, <code>tag &lt;paper&gt; as core</code>, or <code>draft literature review</code>. Everything runs offline on your machine.</p></div>';
    } else {
      ch.innerHTML = hist.history.map((h) => `
        <div class="chat-turn">
          <div class="chat-user">&gt; ${esc(h.command)}</div>
          <div class="chat-resp">${esc(h.response)}</div>
          <div class="chat-meta">
            <span class="muted">${esc(h.engine)}${(h.actions || []).length ? ' · ' + esc(h.actions.join('; ')) : ''}</span>
            <div class="chat-actions">
              <button class="btn btn-sm" onclick="sendFeedback('${esc(h.id)}', 1)">👍 Helpful</button>
              <button class="btn btn-sm" onclick="sendFeedback('${esc(h.id)}', -1)">👎 Needs fix</button>
              <button class="btn btn-sm" onclick="teachCorrection('${esc(h.id)}')">Teach Correction</button>
            </div>
          </div>
        </div>
      `).join('');
      ch.scrollTop = ch.scrollHeight;
    }

    const ml = $('memoryList');
    ml.innerHTML = mem.memory.length
      ? mem.memory.map((m) => `
          <div class="mem-item">
            <div><strong>${esc(m.key)}</strong> <span class="source-pill">${esc(m.kind)} · w=${Number(m.weight).toFixed(2)}</span><div class="muted">${esc(m.value)}</div></div>
            <button class="btn btn-ghost btn-sm" onclick="deleteMemory('${esc(m.id)}')">✕</button>
          </div>
        `).join('')
      : '<div class="muted">No learned rules yet. Give feedback on AI responses or add a rule above!</div>';
  } catch (e) {
    toast(`Copilot error: ${e.message}`, 'err');
  }
}

async function runQuickCmd(cmd) {
  const input = (cmd || '').trim();
  if (!input) return;
  try {
    toast('Running local AI command...');
    const res = await api('/api/agent/command', { method: 'POST', body: JSON.stringify({ command: input }) });
    if (res.actions?.length) toast(res.actions.join('; '), 'ok');
    await loadAll();
    await loadCopilot();
  } catch (e) {
    toast(e.message, 'err');
  }
}

async function sendFeedback(convId, rating) {
  await api('/api/agent/feedback', { method: 'POST', body: JSON.stringify({ conversation_id: convId, rating }) });
  toast(rating > 0 ? 'Feedback saved — keyword weights reinforced!' : 'Feedback saved — weights adjusted!', 'ok');
  loadCopilot();
}

async function teachCorrection(convId) {
  const correction = prompt('Enter the corrected answer, extraction rule, or preferred phrasing (Citavex will remember and learn from it locally):');
  if (!correction?.trim()) return;
  await api('/api/agent/feedback', { method: 'POST', body: JSON.stringify({ conversation_id: convId, rating: 1, correction: correction.trim() }) });
  toast('Learned your correction locally!', 'ok');
  loadCopilot();
}

async function deleteMemory(id) {
  await api(`/api/agent/memory/${id}`, { method: 'DELETE' });
  loadCopilot();
}

// --- Domain Alerts & Notifications ---
async function loadAlerts() {
  try {
    const [al, no] = await Promise.all([api('/api/alerts'), api('/api/notifications?status=unread')]);
    const list = $('alertsList');
    list.innerHTML = al.alerts.length
      ? al.alerts.map((a) => `
          <div class="skill-item">
            <div class="skill-item-top">
              <strong>${esc(a.name)}</strong>
              <div style="display:flex; gap:5px; align-items:center;">
                <span class="badge">${a.unread_count || 0} new</span>
                <button class="btn btn-sm" onclick="checkSingleAlert('${esc(a.id)}')">Check</button>
                <button class="btn btn-danger btn-sm" onclick="deleteAlert('${esc(a.id)}')">✕</button>
              </div>
            </div>
            <div class="skill-desc">Keywords: <code>${esc(a.keywords)}</code> · Sources: <code>${esc(a.sources)}</code>${a.venue_filter ? ` · Venue: ${esc(a.venue_filter)}` : ''}</div>
            <div class="muted" style="margin-top:3px;">Last checked: ${a.last_checked ? new Date(a.last_checked).toLocaleString() : 'Never (offline)'}</div>
          </div>
        `).join('')
      : '<div class="muted">No watched domains yet. Click <strong>+ Add Domain</strong> to monitor arXiv, OpenAlex, Crossref, or a journal RSS feed.</div>';

    $('notifCount').textContent = no.notifications.length;
    const nl = $('notificationsList');
    nl.innerHTML = no.notifications.length
      ? no.notifications.map((n) => `
          <div class="notif-card">
            <div style="display:flex; justify-content:space-between; gap:8px; align-items:flex-start;">
              <strong>${esc(n.title)}</strong>
              <span class="source-pill">${esc(n.source)}</span>
            </div>
            <div class="muted" style="margin:3px 0;">${esc((n.authors || []).slice(0, 3).join(', '))} · ${esc(n.published_date || n.year || '')} · ${esc(n.venue || '')}</div>
            ${n.abstract ? `<div style="font-size:12px; color:var(--text-muted); margin:5px 0; line-height:1.4;">${esc(n.abstract.slice(0, 220))}…</div>` : ''}
            <div style="display:flex; gap:6px; margin-top:6px;">
              <button class="btn btn-primary btn-sm" onclick="saveNotif('${esc(n.id)}')">Save to Library</button>
              ${n.url ? `<a class="btn btn-sm" href="${esc(n.url)}" target="_blank" rel="noopener">Open Link</a>` : ''}
              <button class="btn btn-ghost btn-sm" onclick="dismissNotif('${esc(n.id)}')">Dismiss</button>
            </div>
          </div>
        `).join('')
      : '<div class="muted">No unread notifications. Click <strong>Check Now (Uses Internet)</strong> to fetch newly published papers on demand.</div>';
  } catch (e) {
    toast(`Alerts error: ${e.message}`, 'err');
  }
}

async function checkSingleAlert(id) {
  try {
    toast('Checking this domain online...');
    const res = await api('/api/alerts/check', { method: 'POST', body: JSON.stringify({ alert_id: id }) });
    toast(`Found ${res.new_count} new paper(s)!`, 'ok');
    await loadAll();
    await loadAlerts();
  } catch (e) { toast(e.message, 'err'); }
}

async function deleteAlert(id) {
  await api(`/api/alerts/${id}`, { method: 'DELETE' });
  loadAlerts();
}

async function saveNotif(id) {
  await api(`/api/notifications/${id}/save`, { method: 'POST', body: '{}' });
  toast('Saved paper to your Library!', 'ok');
  await loadAll();
  await loadAlerts();
}

async function dismissNotif(id) {
  await api(`/api/notifications/${id}/dismiss`, { method: 'POST', body: '{}' });
  await loadAll();
  await loadAlerts();
}

// Event Wiring
document.addEventListener('DOMContentLoaded', () => {
  // Top nav
  document.querySelectorAll('.nav-tab').forEach((tab) => {
    tab.onclick = () => {
      document.querySelectorAll('.nav-tab').forEach((t) => t.classList.remove('active'));
      document.querySelectorAll('.view').forEach((v) => v.classList.remove('active'));
      tab.classList.add('active');
      $(`view-${tab.dataset.view}`).classList.add('active');
      if (tab.dataset.view === 'matrix') loadMatrix();
      if (tab.dataset.view === 'copilot') loadCopilot();
      if (tab.dataset.view === 'alerts') loadAlerts();
      if (tab.dataset.view === 'reviews') loadReviewsAndSkills();
      if (tab.dataset.view === 'settings') loadSettings();
    };
  });

  // Sidebar filters
  document.querySelectorAll('.side-item[data-filter]').forEach((el) => {
    el.onclick = () => {
      state.filter.mode = el.dataset.filter;
      state.filter.collection = '';
      renderSidebar();
      loadPapers();
    };
  });

  $('btnNewCollection').onclick = async () => {
    const name = prompt('New collection name:');
    if (!name?.trim()) return;
    const colors = ['#1f4e79', '#9c1f2e', '#1e7a4f', '#6d28d9', '#b45309'];
    const color = colors[state.collections.length % colors.length];
    await api('/api/collections', { method: 'POST', body: JSON.stringify({ name: name.trim(), color }) });
    toast('Collection created', 'ok');
    await loadAll();
  };

  // Search & sort
  let stTimer = null;
  $('searchInput').oninput = (e) => {
    clearTimeout(stTimer);
    stTimer = setTimeout(() => { state.filter.q = e.target.value; loadPapers(); }, 180);
  };
  $('sortSelect').onchange = (e) => {
    const [sort, dir] = e.target.value.split(':');
    state.filter.sort = sort;
    state.filter.dir = dir;
    loadPapers();
  };

  // Upload & Drag-Drop
  $('btnUploadPdf').onclick = () => $('pdfFileInput').click();
  $('pdfFileInput').onchange = (e) => { uploadPdfFiles(e.target.files); e.target.value = ''; };
  const dz = $('dropZone');
  ['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); $('dropOverlay').classList.add('show'); }));
  ['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); if (ev === 'drop' || e.target === $('dropOverlay')) $('dropOverlay').classList.remove('show'); }));
  dz.addEventListener('drop', (e) => uploadPdfFiles(e.dataTransfer.files));

  // Buttons
  $('btnAddMenu').onclick = openAddModal;
  $('btnImportBib').onclick = openBibImportModal;
  $('btnScanInbox').onclick = async () => {
    const res = await api('/api/inbox/scan', { method: 'POST', body: '{}' });
    toast(`Inbox scanned: ${res.imported.length} imported, ${res.duplicates.length} duplicate(s)`, 'ok');
    await loadAll();
  };

  // Inspector tabs & actions
  document.querySelectorAll('.insp-tab').forEach((t) => {
    t.onclick = () => { state.inspTab = t.dataset.tab; renderInspector(); };
  });
  $('btnCopyCite').onclick = () => {
    const p = state.selectedPaper;
    if (p?.citations) copyText(p.citations[state.citeStyle] || p.citations.apa, `${state.citeStyle.toUpperCase()} citation copied`);
  };
  $('btnFetchMeta').onclick = async () => {
    if (!state.selectedPaper) return;
    try {
      toast('Fetching metadata from Crossref / arXiv / OpenAlex...');
      const res = await api(`/api/papers/${state.selectedPaper.id}/fetch-metadata`, { method: 'POST', body: '{}' });
      toast(`Updated from ${res.source}!`, 'ok');
      await loadAll();
      await selectPaper(state.selectedPaper.id);
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnDeletePaper').onclick = async () => {
    if (!state.selectedPaper) return;
    if (!confirm(`Delete "${state.selectedPaper.title}" from your library?`)) return;
    const delPdf = state.selectedPaper.pdf_exists && confirm('Also delete the PDF file from disk?');
    await api(`/api/papers/${state.selectedPaper.id}?delete_pdf=${delPdf ? '1' : '0'}`, { method: 'DELETE' });
    state.selectedId = null;
    state.selectedPaper = null;
    toast('Paper removed');
    await loadAll();
    renderInspector();
  };
  $('btnOpenPdf').onclick = () => {
    if (!state.selectedPaper) return;
    $('pdfModalTitle').textContent = state.selectedPaper.title;
    $('pdfFrame').src = `/api/papers/${state.selectedPaper.id}/pdf`;
    $('btnOpenPdfTab').onclick = () => window.open(`/api/papers/${state.selectedPaper.id}/pdf`, '_blank');
    renderPdfAnnList();
    openModal('pdfModal');
  };
  $('btnPdfAddAnn').onclick = async () => {
    if (!state.selectedPaper) return;
    await api(`/api/papers/${state.selectedPaper.id}/annotations`, {
      method: 'POST',
      body: JSON.stringify({
        page_num: Number($('pdfAnnPage').value || 1),
        kind: $('pdfAnnKind').value,
        quote: $('pdfAnnQuote').value,
        note: $('pdfAnnNote').value,
      }),
    });
    $('pdfAnnQuote').value = '';
    $('pdfAnnNote').value = '';
    toast('Saved highlight to notebook', 'ok');
    await selectPaper(state.selectedPaper.id);
    renderPdfAnnList();
    await loadAll();
  };

  // Add Paper Modal
  $('btnLookupMeta').onclick = async () => {
    const q = $('lookupInput').value.trim();
    if (!q) return;
    const body = /^10\./.test(q) || q.includes('doi.org/') ? { doi: q }
      : (/^\d{4}\.\d{4,5}/.test(q) || q.toLowerCase().startsWith('arxiv:') ? { arxiv_id: q } : { title: q });
    try {
      toast('Looking up metadata...');
      const m = await api('/api/papers/lookup', { method: 'POST', body: JSON.stringify(body) });
      $('addTitle').value = m.title || '';
      $('addAuthors').value = (m.authors || []).join('; ');
      $('addYear').value = m.year || '';
      $('addDoi').value = m.doi || '';
      $('addArxiv').value = m.arxiv_id || '';
      $('addVenue').value = m.venue || '';
      $('addAbstract').value = m.abstract || '';
      toast(`Found via ${m.source}`, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnSubmitAdd').onclick = async () => {
    try {
      const p = await api('/api/papers', {
        method: 'POST',
        body: JSON.stringify({
          title: $('addTitle').value,
          authors: $('addAuthors').value,
          year: $('addYear').value,
          doi: $('addDoi').value,
          arxiv_id: $('addArxiv').value,
          venue: $('addVenue').value,
          tags: $('addTags').value,
          abstract: $('addAbstract').value,
          collection_ids: state.filter.collection ? [state.filter.collection] : [],
        }),
      });
      closeModal('addModal');
      toast('Paper added!', 'ok');
      await loadAll();
      selectPaper(p.id);
    } catch (e) { toast(e.message, 'err'); }
  };

  // BibTeX / RIS Import Modal
  $('bibFileInput').onchange = async (e) => {
    const f = e.target.files[0];
    if (f) $('bibTextArea').value = await f.text();
  };
  $('btnSubmitBib').onclick = async () => {
    const txt = $('bibTextArea').value.trim();
    if (!txt) return;
    const res = await api('/api/papers/import-bib', {
      method: 'POST',
      body: JSON.stringify({ content: txt, collection_ids: state.filter.collection ? [state.filter.collection] : [] }),
    });
    closeModal('bibModal');
    toast(`Imported ${res.added} of ${res.parsed} (${res.format.toUpperCase()})`, 'ok');
    await loadAll();
  };

  // Matrix & Reviews & Settings
  $('matrixCollection').onchange = loadMatrix;
  $('btnRefreshReviews').onclick = loadReviewsAndSkills;
  $('btnNewReview').onclick = () => {
    $('reviewFileName').value = 'literature_review_draft.md';
    $('reviewFileContent').value = '# Literature Review\n\n## 1. Scope & Research Question\n\n## 2. Thematic Synthesis\n\n## 3. Gaps & Future Directions\n\n## 4. References\n';
    openModal('reviewModal');
  };
  $('btnSaveReview').onclick = async () => {
    await api('/api/reviews', {
      method: 'POST',
      body: JSON.stringify({ name: $('reviewFileName').value, content: $('reviewFileContent').value }),
    });
    closeModal('reviewModal');
    toast('Saved to library\\reviews\\', 'ok');
    loadReviewsAndSkills();
  };
  $('btnSaveSettings').onclick = async () => {
    const cfg = await api('/api/config', {
      method: 'POST',
      body: JSON.stringify({
        library_root: $('cfgLibraryRoot').value.trim(),
        storage_mode: $('cfgStorageMode').value,
        offline_mode: $('cfgOfflineMode').checked,
        default_citation_style: $('cfgCitationStyle').value,
        auto_watch_inbox: $('cfgAutoWatch').checked,
        auto_fetch_metadata: $('cfgAutoFetch').checked,
        desktop_notifications: $('cfgDesktopNotifs').checked,
        ollama_url: $('cfgOllamaUrl').value.trim() || 'http://127.0.0.1:11434',
      }),
    });
    state.config = cfg;
    renderStoragePill();
    toast('Settings saved & library indexed', 'ok');
    loadAll();
  };

  // Offline toggle pill
  $('btnToggleOffline').onclick = async () => {
    const next = !(state.config?.offline_mode !== false);
    state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ offline_mode: next }) });
    renderStoragePill();
    toast(next ? 'Offline Mode ON — zero internet requests' : 'Manual Online enabled (only fetches when you click)', 'ok');
  };

  // AI Copilot wiring
  $('btnSendAgent').onclick = () => {
    const v = $('agentInput').value.trim();
    if (!v) return;
    $('agentInput').value = '';
    runQuickCmd(v);
  };
  $('agentInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('btnSendAgent').click();
  });
  $('agentModelSelect').onchange = async (e) => {
    await api('/api/config', { method: 'POST', body: JSON.stringify({ agent_model: e.target.value }) });
    toast(`Model preference set to ${e.target.value}`, 'ok');
    loadCopilot();
  };
  $('btnRefreshAgent').onclick = loadCopilot;
  $('btnExportTraining').onclick = () => {
    window.location.href = '/api/agent/export-training';
    toast('Exported citavex_training_data.jsonl', 'ok');
  };
  $('btnAddMemory').onclick = async () => {
    const key = $('memKey').value.trim();
    const val = $('memVal').value.trim();
    if (!key || !val) return;
    await api('/api/agent/memory', { method: 'POST', body: JSON.stringify({ kind: 'preference', key, value: val }) });
    $('memKey').value = '';
    $('memVal').value = '';
    toast('Rule saved to local agent memory!', 'ok');
    loadCopilot();
  };

  // Domain Alerts wiring
  $('btnOpenAlertModal').onclick = () => openModal('alertModal');
  $('btnSubmitAlert').onclick = async () => {
    try {
      await api('/api/alerts', {
        method: 'POST',
        body: JSON.stringify({
          name: $('alName').value,
          keywords: $('alKeywords').value,
          venue_filter: $('alVenue').value,
          exclude_keywords: $('alExclude').value,
          sources: $('alSources').value,
          rss_url: $('alRss').value,
        }),
      });
      closeModal('alertModal');
      ['alName','alKeywords','alVenue','alExclude','alRss'].forEach((id) => $(id).value = '');
      toast('Domain alert added!', 'ok');
      loadAlerts();
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnCheckAlertsNow').onclick = async () => {
    try {
      toast('Checking watched domains online...');
      const res = await api('/api/alerts/check', { method: 'POST', body: '{}' });
      toast(`Checked ${res.checked_domains} domain(s): ${res.new_count} new paper(s)!`, 'ok');
      await loadAll();
      await loadAlerts();
    } catch (e) { toast(e.message, 'err'); }
  };
  $('btnDismissAllNotifs').onclick = async () => {
    await api('/api/notifications/dismiss-all', { method: 'POST', body: '{}' });
    await loadAll();
    await loadAlerts();
  };

  // Global Ctrl+K Quick Command Palette
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openModal('cmdModal');
      setTimeout(() => $('quickCmdInput').focus(), 60);
    }
  });
  $('btnRunQuickModal').onclick = () => {
    const cmd = $('quickCmdInput').value.trim();
    if (!cmd) return;
    $('quickCmdInput').value = '';
    closeModal('cmdModal');
    document.querySelector('.nav-tab[data-view="copilot"]').click();
    runQuickCmd(cmd);
  };
  $('quickCmdInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('btnRunQuickModal').click();
  });

  loadAll();
});
