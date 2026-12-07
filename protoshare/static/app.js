/* ProtoShare user interface (vanilla JavaScript, no build step). */
(function () {
  'use strict';

  var TOKEN = document.querySelector('meta[name="ps-token"]').content;
  var CLIENT_ID = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
    : String(Date.now()) + Math.random().toString(16).slice(2);
  var POLL_MS = 30000;
  var LOCK_RENEW_MS = 5 * 60000;

  var S = {
    app: null,          // /api/state
    list: [],           // protocols matching the search
    facets: { categories: [], tags: [] },
    query: '', category: '', status: '', tag: '',
    current: null,      // protocol shown in main pane
    editor: null,       // { pid, dirty, baseRevision }
    lockTimer: null,
    lastHash: location.hash
  };

  var $ = function (id) { return document.getElementById(id); };
  var main = $('main');

  // ------------------------------------------------------------------ utils

  function el(tag, attrs) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === 'class') e.className = v;
      else if (k === 'html') e.innerHTML = v;
      else if (k === 'value') e.value = v;
      else if (k === 'checked') e.checked = !!v;
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? '' : v);
    });
    for (var i = 2; i < arguments.length; i++) append(e, arguments[i]);
    return e;
  }
  function append(parent, kid) {
    if (kid === null || kid === undefined || kid === false) return;
    if (Array.isArray(kid)) { kid.forEach(function (k) { append(parent, k); }); return; }
    parent.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function api(method, url, body, extraHeaders) {
    var headers = { 'X-ProtoShare-Token': TOKEN };
    var payload;
    if (body instanceof Blob) {
      payload = body;
      headers['Content-Type'] = 'application/octet-stream';
    } else if (body !== undefined) {
      payload = JSON.stringify(body);
      headers['Content-Type'] = 'application/json';
    }
    Object.keys(extraHeaders || {}).forEach(function (k) { headers[k] = extraHeaders[k]; });
    return fetch(url, { method: method, headers: headers, body: payload, keepalive: method === 'POST' && /unlock$/.test(url) })
      .then(function (r) {
        return r.json().catch(function () { return null; }).then(function (data) {
          if (!r.ok) {
            var err = new Error((data && data.error) || ('Request failed (' + r.status + ')'));
            err.status = r.status; err.data = data;
            throw err;
          }
          return data;
        });
      }, function () {
        throw new Error('ProtoShare is not running. Start it again from its icon.');
      });
  }

  var toastTimer;
  function toast(msg, isError) {
    var t = $('toast');
    t.textContent = msg;
    t.className = 'toast' + (isError ? ' error' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, isError ? 6000 : 2800);
  }
  function fail(e) { toast(e.message || String(e), true); }

  function fmtDate(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d)) return iso;
    return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  function fmtDay(iso) {
    var d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }
  function fmtSize(n) {
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }
  function pUrl(pid, rest) { return '/api/protocols/' + encodeURIComponent(pid) + (rest || ''); }
  function attUrl(pid, name) { return pUrl(pid, '/attachments/' + encodeURIComponent(name)); }
  function md(text, pid) {
    return window.ProtoMarkdown.render(text, {
      attachmentUrl: pid ? function (n) { return attUrl(pid, n); } : null
    });
  }
  function isImage(name) { return /\.(png|jpe?g|gif|webp)$/i.test(name); }
  function capital(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  function ready() { return S.app && S.app.user_name && S.app.library; }

  // ------------------------------------------------------------ app state

  function loadState() {
    return api('GET', '/api/state').then(function (st) {
      S.app = st;
      $('lib-name').textContent = st.library ? st.library.name : '';
      $('user-chip').textContent = st.user_name ? 'Signed in as ' + st.user_name : '';
      $('btn-new').disabled = !ready();
      document.title = st.library ? st.library.name + ' – ProtoShare' : 'ProtoShare';
      return st;
    });
  }

  function refreshList() {
    if (!ready()) { S.list = []; renderSidebar(); return Promise.resolve(); }
    return Promise.all([
      api('GET', '/api/protocols?q=' + encodeURIComponent(S.query)),
      api('GET', '/api/facets')
    ]).then(function (res) {
      S.list = res[0].protocols;
      S.facets = res[1];
      renderSidebar();
      checkForUpdates();
    });
  }

  // ---------------------------------------------------------------- sidebar

  function renderSidebar() {
    var catSel = $('filter-category'), stSel = $('filter-status');
    clear(catSel);
    catSel.appendChild(el('option', { value: '' }, 'All categories'));
    S.facets.categories.forEach(function (c) { catSel.appendChild(el('option', { value: c }, c)); });
    if (S.category && S.facets.categories.indexOf(S.category) < 0) S.category = '';
    catSel.value = S.category;
    clear(stSel);
    stSel.appendChild(el('option', { value: '' }, 'Any status'));
    ((S.app && S.app.statuses) || []).forEach(function (s) { stSel.appendChild(el('option', { value: s }, capital(s))); });
    stSel.value = S.status;

    var cloud = $('tag-cloud');
    clear(cloud);
    S.facets.tags.slice(0, 24).forEach(function (t) {
      cloud.appendChild(el('span', {
        class: 'chip' + (S.tag === t ? ' on' : ''), role: 'button', tabindex: '0',
        onclick: function () { S.tag = S.tag === t ? '' : t; renderSidebar(); }
      }, t));
    });

    var items = S.list.filter(function (p) {
      return (!S.category || p.category === S.category) &&
        (!S.status || p.status === S.status) &&
        (!S.tag || (p.tags || []).indexOf(S.tag) >= 0);
    });
    $('list-count').textContent = ready()
      ? items.length + ' protocol' + (items.length === 1 ? '' : 's') + (S.query || S.category || S.status || S.tag ? ' found' : '')
      : '';
    var ul = $('protocol-list');
    clear(ul);
    var activeId = S.current && S.current.meta.id;
    items.forEach(function (p) {
      ul.appendChild(el('li', null, el('a', { href: '#/p/' + p.id, class: p.id === activeId ? 'active' : '' },
        el('span', { class: 't' }, p.title),
        el('span', { class: 'm' }, [p.category, capital(p.status), 'rev ' + p.revision + ' · ' + fmtDay(p.updated)]
          .filter(Boolean).join(' · ')),
        p.snippet ? el('span', { class: 's' }, p.snippet) : null)));
    });
    if (ready() && !items.length) {
      ul.appendChild(el('li', { class: 'empty small' }, S.list.length || S.query ? 'Nothing matches.' : 'No protocols yet.'));
    }
  }

  var searchTimer;
  $('search').addEventListener('input', function (e) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () { S.query = e.target.value.trim(); refreshList().catch(fail); }, 250);
  });
  $('filter-category').addEventListener('change', function (e) { S.category = e.target.value; renderSidebar(); });
  $('filter-status').addEventListener('change', function (e) { S.status = e.target.value; renderSidebar(); });

  // ------------------------------------------------------------------ router

  function go(hash) { location.hash = hash; }

  window.addEventListener('hashchange', function () {
    if (S.editor && S.editor.dirty && location.hash !== S.lastHash) {
      if (!confirm('You have unsaved changes. Leave without saving?')) {
        history.replaceState(null, '', S.lastHash || '#/');
        return;
      }
    }
    route();
  });
  window.addEventListener('beforeunload', function (e) {
    if (S.editor && S.editor.dirty) { e.preventDefault(); e.returnValue = ''; }
  });

  function leaveEditor() {
    if (!S.editor) return;
    if (S.editor.pid) api('POST', pUrl(S.editor.pid, '/unlock'), { client_id: CLIENT_ID }).catch(function () {});
    clearInterval(S.lockTimer);
    S.editor = null;
  }
  window.addEventListener('pagehide', leaveEditor);

  function route() {
    S.lastHash = location.hash;
    leaveEditor();
    main.scrollTop = 0;
    var h = location.hash.replace(/^#\/?/, '');
    var parts = h.split('/');
    if (!ready() || parts[0] === 'settings') return renderSettings(!ready());
    if (parts[0] === 'new') return renderEditor(null);
    if (parts[0] === 'p' && parts[1]) {
      var pid = decodeURIComponent(parts[1]);
      if (parts[2] === 'edit') return renderEditor(pid);
      if (parts[2] === 'history') return renderHistory(pid);
      return renderProtocol(pid);
    }
    S.current = null;
    renderSidebar();
    renderHome();
  }

  function page() {
    clear(main);
    var p = el('div', { class: 'page' });
    main.appendChild(p);
    return p;
  }

  // -------------------------------------------------------------- settings

  function renderSettings(firstRun) {
    S.current = null;
    renderSidebar();
    var st = S.app || {};
    var p = page();
    var hasLib = !!st.library;
    var mode = 'open';

    var nameIn = el('input', { type: 'text', value: st.user_name || '', placeholder: 'First and last name', maxlength: '80' });
    var pathIn = el('input', { type: 'text', value: st.library_path || '', placeholder: 'Paste the path of the shared folder' });
    var libNameIn = el('input', { type: 'text', value: 'NadeemLab protocols', maxlength: '100' });
    var libNameField = el('label', { class: 'field', hidden: true }, el('span', null, 'Library name'), libNameIn);

    function setMode(m) { mode = m; libNameField.hidden = m !== 'create'; }

    if (firstRun) {
      p.appendChild(el('div', { class: 'hero' },
        el('img', { src: 'favicon.svg', alt: '', width: '56', height: '56' }),
        el('h1', null, 'Welcome to ProtoShare'),
        el('p', { class: 'muted' }, 'Share, version and discuss lab protocols through a folder your whole group already syncs.')));
    } else {
      p.appendChild(el('h1', null, 'Settings'));
    }
    if (st.library_error) p.appendChild(el('div', { class: 'notice error' }, st.library_error));

    var recent = (st.recent_libraries || []).filter(function (r) { return r !== st.library_path; });

    var form = el('form', { class: 'card', onsubmit: function (e) {
      e.preventDefault();
      var body = { user_name: nameIn.value };
      var pathChanged = pathIn.value.trim() && (pathIn.value.trim() !== st.library_path || !hasLib || mode === 'create');
      if (pathChanged) {
        body.library_path = pathIn.value;
        body.create = mode === 'create';
        body.library_name = libNameIn.value;
      } else if (!hasLib) {
        return toast('Please enter the library folder.', true);
      }
      api('POST', '/api/settings', body).then(function (stNew) {
        S.app = stNew;
        return loadState();
      }).then(function () {
        toast('Settings saved.');
        return refreshList();
      }).then(function () { go('#/'); route(); }).catch(fail);
    } },
      el('label', { class: 'field' }, el('span', null, 'Your name'), nameIn,
        el('div', { class: 'hint' }, 'Shown on the protocols, revisions and comments you write.')),
      el('h2', { class: 'section' }, 'Protocol library'),
      el('p', { class: 'small muted' }, 'The library is a folder that everyone in the lab can reach – for example a OneDrive/SharePoint, Dropbox or Box folder shared with the group, or a lab network drive. One person creates the library; everyone else opens the same folder.'),
      el('div', { class: 'radio-row' },
        el('label', null, el('input', { type: 'radio', name: 'mode', checked: true, onchange: function () { setMode('open'); } }), 'Open an existing library'),
        el('label', null, el('input', { type: 'radio', name: 'mode', onchange: function () { setMode('create'); } }), 'Create a new library in this folder')),
      el('label', { class: 'field' }, el('span', null, 'Library folder'), pathIn),
      recent.length ? el('div', { class: 'hint', style: 'margin:-8px 0 12px' }, 'Recent: ',
        recent.map(function (r) {
          return el('button', { type: 'button', class: 'link', onclick: function () { pathIn.value = r; } }, r);
        })) : null,
      libNameField,
      el('details', { class: 'help' },
        el('summary', null, 'How do I copy a folder path?'),
        el('ul', null,
          el('li', null, el('b', null, 'Windows: '), 'in File Explorer, select the folder, then press Ctrl+Shift+C (or right-click → “Copy as path”) and paste it above.'),
          el('li', null, el('b', null, 'Mac: '), 'in Finder, select the folder, then press ⌥ Option+⌘ Cmd+C (or right-click, hold Option → “Copy … as Pathname”) and paste it above.'),
          el('li', null, 'For OneDrive/SharePoint, first use “Add shortcut to My files” or “Sync” so the folder exists on your computer.'))),
      el('div', { style: 'display:flex;gap:10px' },
        el('button', { type: 'submit', class: 'primary' }, firstRun ? 'Get started' : 'Save settings'),
        !firstRun ? el('button', { type: 'button', onclick: function () { go('#/'); } }, 'Cancel') : null));
    p.appendChild(form);
    if (hasLib) {
      p.appendChild(el('p', { class: 'small muted' }, 'Current library: ', el('code', null, st.library.path), ' · ProtoShare ' + st.version));
    }
    nameIn.focus();
  }

  // ------------------------------------------------------------------ home

  function renderHome() {
    var p = page();
    var lib = S.app.library;
    var drafts = S.list.filter(function (x) { return x.status === 'draft'; }).length;
    var recent = S.list.slice().sort(function (a, b) { return (b.updated || '').localeCompare(a.updated || ''); }).slice(0, 8);
    p.appendChild(el('h1', null, lib.name));
    p.appendChild(el('div', { class: 'stat-row' },
      el('div', { class: 'stat' }, el('b', null, String(S.list.length)), 'protocols'),
      el('div', { class: 'stat' }, el('b', null, String(S.facets.categories.length)), 'categories'),
      el('div', { class: 'stat' }, el('b', null, String(drafts)), 'drafts')));
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Recently updated'));
    if (!recent.length) {
      card.appendChild(el('p', { class: 'muted' }, 'The library is empty. ',
        el('a', { href: '#/new' }, 'Write the first protocol'), '.'));
    } else {
      var t = el('table', { class: 'hist' }, el('thead', null, el('tr', null,
        el('th', null, 'Protocol'), el('th', null, 'Category'), el('th', null, 'Updated by'), el('th', null, 'When'))));
      var tb = el('tbody');
      recent.forEach(function (x) {
        tb.appendChild(el('tr', null, el('td', null, el('a', { href: '#/p/' + x.id }, x.title)),
          el('td', null, x.category || ''), el('td', null, x.updated_by || ''), el('td', null, fmtDate(x.updated))));
      });
      t.appendChild(tb);
      card.appendChild(t);
    }
    p.appendChild(card);
    p.appendChild(el('div', { class: 'card small' },
      el('h2', { class: 'section' }, 'Tips'),
      el('ul', null,
        el('li', null, 'Write protocols in simple Markdown: ', el('code', null, '## Heading'), ', ', el('code', null, '1. step'), ', ', el('code', null, '- [ ] checkbox'), ', ', el('code', null, '**bold**'), '.'),
        el('li', null, 'Checkboxes can be ticked while you work at the bench; they reset when the page reloads.'),
        el('li', null, 'Every save is kept as a revision – open History to compare or restore older versions.'),
        el('li', null, 'Use Print to make a paper copy or PDF of a protocol.'))));
  }

  // -------------------------------------------------------------- protocol

  function loadProtocol(pid) {
    return api('GET', pUrl(pid)).then(function (data) { S.current = data; renderSidebar(); return data; });
  }

  function renderProtocol(pid) {
    loadProtocol(pid).then(function (data) { drawProtocol(data); }).catch(function (e) {
      S.current = null;
      var p = page();
      p.appendChild(el('div', { class: 'notice error' }, e.message));
      p.appendChild(el('a', { href: '#/' }, 'Back to the library'));
    });
  }

  function drawProtocol(data) {
    var m = data.meta, pid = m.id;
    var p = page();
    p.appendChild(el('div', { id: 'update-banner' }));

    if (data.sync_conflicts && data.sync_conflicts.length) {
      p.appendChild(el('div', { class: 'notice warn' },
        'Your sync service created conflicting copies in this protocol’s folder (',
        el('code', null, data.sync_conflicts.join(', ')),
        '). Someone probably edited at the same time while offline. Compare them with the current text, then delete the extra files from ',
        el('code', null, S.app.library.path + '/protocols/' + pid), '.'));
    }
    if (data.lock && data.lock.client !== CLIENT_ID) {
      p.appendChild(el('div', { class: 'notice warn' },
        data.lock.user + ' has been editing this protocol since ' + fmtDate(data.lock.since) + '.'));
    }

    p.appendChild(el('div', { class: 'proto-head' },
      el('h1', null, m.title),
      el('div', null,
        m.category ? el('span', { class: 'badge cat' }, m.category) : null,
        el('span', { class: 'badge status-' + m.status }, capital(m.status)),
        (m.tags || []).map(function (t) { return el('span', { class: 'badge' }, '#' + t); })),
      el('div', { class: 'proto-meta' },
        'Revision ' + m.revision + ' · updated ' + fmtDate(m.updated) + ' by ' + m.updated_by +
        ' · created ' + fmtDay(m.created) + ' by ' + m.created_by +
        ((m.contributors || []).length > 1 ? ' · contributors: ' + m.contributors.join(', ') : ''))));

    p.appendChild(el('div', { class: 'toolbar' },
      el('button', { class: 'primary', onclick: function () { go('#/p/' + pid + '/edit'); } }, 'Edit'),
      el('button', { onclick: function () { go('#/p/' + pid + '/history'); } }, 'History (' + m.revision + ')'),
      el('button', { onclick: function () {
        api('POST', pUrl(pid, '/duplicate')).then(function (d) {
          toast('Copy created – edit it to make your variant.');
          return refreshList().then(function () { go('#/p/' + d.meta.id + '/edit'); });
        }).catch(fail);
      } }, 'Duplicate'),
      el('button', { onclick: function () { window.print(); } }, 'Print / PDF'),
      el('a', { href: pUrl(pid, '/export'), download: '' }, el('button', { type: 'button', tabindex: '-1' }, 'Export .md')),
      el('button', { class: 'danger', onclick: function () {
        if (!confirm('Move “' + m.title + '” to the library’s trash folder?\n\nIt disappears for everyone, but can be recovered from the “trash” folder inside the library.')) return;
        api('DELETE', pUrl(pid)).then(function () {
          toast('Protocol moved to trash.');
          S.current = null;
          return refreshList();
        }).then(function () { go('#/'); }).catch(fail);
      } }, 'Delete')));

    if (m.summary) p.appendChild(el('p', { class: 'summary' }, m.summary));
    var body = el('div', { class: 'card markdown', html: md(data.body, pid) });
    if (!data.body.trim()) body.innerHTML = '<p class="muted">This protocol has no text yet.</p>';
    p.appendChild(body);

    p.appendChild(attachmentsCard(data, false));
    p.appendChild(commentsCard(data));
  }

  function uploadFiles(pid, files) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) return Promise.resolve([]);
    toast('Uploading ' + list.length + ' file' + (list.length > 1 ? 's' : '') + '…');
    var names = [];
    return list.reduce(function (chain, f) {
      return chain.then(function () {
        return api('POST', pUrl(pid, '/attachments'), f, { 'X-Filename': encodeURIComponent(f.name) })
          .then(function (r) { names.push(r.name); });
      });
    }, Promise.resolve()).then(function () { toast('Upload finished.'); return names; });
  }

  function attachmentsCard(data, inEditor, onInsert) {
    var pid = data.meta.id;
    var card = el('div', { class: 'card no-print-empty' }, el('h2', { class: 'section' }, 'Attachments'));
    var ul = el('ul', { class: 'att-list' });
    function draw(list) {
      clear(ul);
      if (!list.length) ul.appendChild(el('li', { class: 'muted small' }, 'No files attached.'));
      list.forEach(function (a) {
        ul.appendChild(el('li', null,
          el('a', { class: 'name', href: attUrl(pid, a.name), target: '_blank', rel: 'noopener' }, a.name),
          el('span', { class: 'muted small' }, fmtSize(a.size)),
          inEditor ? el('button', { type: 'button', class: 'link', title: 'Insert a link into the text',
            onclick: function () { onInsert(a.name); } }, 'Insert') : null,
          el('a', { href: attUrl(pid, a.name) + '?download=1', class: 'small no-print' }, 'Download'),
          el('button', { type: 'button', class: 'link danger no-print', title: 'Delete file', onclick: function () {
            if (!confirm('Delete the attachment “' + a.name + '” for everyone?')) return;
            api('DELETE', attUrl(pid, a.name)).then(reload).catch(fail);
          } }, 'Delete')));
      });
    }
    function reload() {
      return api('GET', pUrl(pid)).then(function (d) {
        if (!inEditor && S.current && S.current.meta.id === pid) S.current = d;
        draw(d.attachments);
        return d;
      });
    }
    draw(data.attachments);
    card.appendChild(ul);
    var input = el('input', { type: 'file', multiple: true, hidden: true, onchange: function () {
      uploadFiles(pid, input.files).then(function (names) {
        input.value = '';
        return reload().then(function () { if (inEditor && names.length === 1) onInsert(names[0]); });
      }).catch(fail);
    } });
    var dz = el('div', { class: 'dropzone no-print' }, 'Drop files here (PDF, images, spreadsheets, …) or ',
      el('button', { type: 'button', class: 'link', onclick: function () { input.click(); } }, 'choose files'), input);
    dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('over'); });
    dz.addEventListener('dragleave', function () { dz.classList.remove('over'); });
    dz.addEventListener('drop', function (e) {
      e.preventDefault(); dz.classList.remove('over');
      uploadFiles(pid, e.dataTransfer.files).then(reload).catch(fail);
    });
    card.appendChild(dz);
    return card;
  }

  function commentsCard(data) {
    var pid = data.meta.id;
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Discussion'));
    var list = el('div');
    function draw(comments) {
      clear(list);
      if (!comments.length) list.appendChild(el('p', { class: 'muted small' }, 'No comments yet. Share tips, troubleshooting or results here.'));
      comments.forEach(function (c) {
        list.appendChild(el('div', { class: 'comment' },
          el('span', { class: 'who' }, c.author), el('span', { class: 'when' }, fmtDate(c.created)),
          c.author === S.app.user_name ? el('button', { class: 'link danger small no-print', onclick: function () {
            if (!confirm('Delete your comment?')) return;
            api('DELETE', pUrl(pid, '/comments/' + c.id)).then(reload).catch(fail);
          } }, 'Delete') : null,
          el('div', { class: 'txt' }, c.text)));
      });
    }
    function reload() { return api('GET', pUrl(pid)).then(function (d) { draw(d.comments); }); }
    draw(data.comments);
    card.appendChild(list);
    var ta = el('textarea', { rows: '3', placeholder: 'Add a comment…', maxlength: '5000' });
    card.appendChild(el('form', { class: 'no-print', style: 'margin-top:12px', onsubmit: function (e) {
      e.preventDefault();
      if (!ta.value.trim()) return;
      api('POST', pUrl(pid, '/comments'), { text: ta.value }).then(function () { ta.value = ''; return reload(); }).catch(fail);
    } }, ta, el('div', { style: 'margin-top:8px' }, el('button', { type: 'submit' }, 'Post comment'))));
    return card;
  }

  function checkForUpdates() {
    var banner = $('update-banner');
    if (!S.current || !banner) return;
    var cur = S.current.meta;
    var fresh = S.list.filter(function (x) { return x.id === cur.id; })[0];
    if (fresh && fresh.revision > cur.revision) {
      clear(banner);
      banner.appendChild(el('div', { class: 'notice info' },
        fresh.updated_by + ' saved a newer version (revision ' + fresh.revision + ').',
        S.editor ? ' Your save will warn you about it.' : el('button', { onclick: function () { route(); } }, 'Show it')));
    }
  }

  // ---------------------------------------------------------------- editor

  function renderEditor(pid) {
    var load = pid ? loadProtocol(pid) : Promise.resolve(null);
    load.then(function (data) { drawEditor(data); }).catch(fail);
  }

  function drawEditor(data) {
    var isNew = !data;
    var m = isNew ? { title: '', category: '', tags: [], status: 'draft', summary: '' } : data.meta;
    var pid = isNew ? null : m.id;
    S.editor = { pid: pid, dirty: false, baseRevision: isNew ? null : m.revision };
    if (isNew) { S.current = null; renderSidebar(); }

    var p = page();
    p.appendChild(el('div', { id: 'update-banner' }));
    p.appendChild(el('h1', null, isNew ? 'New protocol' : 'Edit protocol'));
    var lockBox = el('div');
    p.appendChild(lockBox);

    if (pid) {
      var takeLock = function () {
        api('POST', pUrl(pid, '/lock'), { client_id: CLIENT_ID }).then(function (r) {
          clear(lockBox);
          if (r.other) {
            lockBox.appendChild(el('div', { class: 'notice warn' },
              r.other.user + ' started editing this protocol at ' + fmtDate(r.other.since) +
              '. If you both save, the second person to save will be asked how to combine the changes. Consider talking to them first.'));
          }
        }).catch(function () {});
      };
      takeLock();
      S.lockTimer = setInterval(takeLock, LOCK_RENEW_MS);
    }

    var dl = el('datalist', { id: 'cat-list' }, S.facets.categories.map(function (c) { return el('option', { value: c }); }));
    var title = el('input', { type: 'text', value: m.title, maxlength: '200', required: true, placeholder: 'e.g. Western blot – wet transfer' });
    var category = el('input', { type: 'text', value: m.category, maxlength: '80', list: 'cat-list', placeholder: 'e.g. Protein, Cell culture, Imaging' });
    var status = el('select', null, (S.app.statuses || []).map(function (s) { return el('option', { value: s }, capital(s)); }));
    status.value = m.status;
    var tags = el('input', { type: 'text', value: (m.tags || []).join(', '), placeholder: 'comma separated, e.g. western, transfer, pvdf' });
    var summary = el('input', { type: 'text', value: m.summary, maxlength: '500', placeholder: 'One sentence: what is it for?' });
    var body = el('textarea', { spellcheck: 'true' });
    body.value = isNew ? S.app.template : data.body;
    var preview = el('div', { class: 'preview markdown' });
    var panes = el('div', { class: 'editor-panes split' }, body, preview);
    var note = el('input', { type: 'text', maxlength: '300', placeholder: isNew ? 'Optional' : 'What did you change? e.g. “Increased blocking time to 1 h”' });

    function updatePreview() { preview.innerHTML = md(body.value, pid); }
    var pvTimer;
    function markDirty() {
      S.editor && (S.editor.dirty = true);
      clearTimeout(pvTimer);
      pvTimer = setTimeout(updatePreview, 150);
    }
    [title, category, status, tags, summary, body, note].forEach(function (x) {
      x.addEventListener('input', markDirty);
      x.addEventListener('change', markDirty);
    });
    updatePreview();

    function wrap(before, after, placeholder) {
      var s = body.selectionStart, e = body.selectionEnd;
      var sel = body.value.slice(s, e) || placeholder;
      body.setRangeText(before + sel + after, s, e, 'end');
      body.focus();
      body.selectionStart = s + before.length;
      body.selectionEnd = s + before.length + sel.length;
      markDirty();
    }
    function linePrefix(prefix) {
      var s = body.selectionStart, e = body.selectionEnd, v = body.value;
      var ls = v.lastIndexOf('\n', s - 1) + 1;
      var block = v.slice(ls, e);
      var n = 0;
      var out = block.split('\n').map(function (l) {
        n++;
        return (typeof prefix === 'function' ? prefix(n) : prefix) + l;
      }).join('\n');
      body.setRangeText(out, ls, e, 'end');
      body.focus();
      markDirty();
    }
    function insert(text) {
      var s = body.selectionStart;
      var v = body.value;
      var pre = s > 0 && v.charAt(s - 1) !== '\n' ? '\n' : '';
      body.setRangeText(pre + text + '\n', s, body.selectionEnd, 'end');
      body.focus();
      markDirty();
    }
    var previewOn = true;
    var tb = el('div', { class: 'md-toolbar' },
      el('button', { type: 'button', title: 'Bold', onclick: function () { wrap('**', '**', 'bold text'); } }, el('b', null, 'B')),
      el('button', { type: 'button', title: 'Italic', onclick: function () { wrap('*', '*', 'italic text'); } }, el('i', null, 'I')),
      el('button', { type: 'button', title: 'Section heading', onclick: function () { linePrefix('## '); } }, 'Heading'),
      el('button', { type: 'button', title: 'Bulleted list', onclick: function () { linePrefix('- '); } }, '• List'),
      el('button', { type: 'button', title: 'Numbered steps', onclick: function () { linePrefix(function (n) { return n + '. '; }); } }, '1. Steps'),
      el('button', { type: 'button', title: 'Checklist', onclick: function () { linePrefix('- [ ] '); } }, '☐ Checklist'),
      el('button', { type: 'button', title: 'Table', onclick: function () {
        insert('| Reagent | Stock | Final | Volume |\n|---|---|---|---|\n| | | | |\n| | | | |');
      } }, 'Table'),
      el('button', { type: 'button', title: 'Warning / note', onclick: function () { linePrefix('> **Caution:** '); } }, '⚠ Note'),
      el('button', { type: 'button', title: 'Link', onclick: function () { wrap('[', '](https://)', 'link text'); } }, 'Link'),
      el('span', { class: 'spacer' }),
      el('button', { type: 'button', onclick: function (e) {
        previewOn = !previewOn;
        panes.className = 'editor-panes' + (previewOn ? ' split' : '');
        preview.hidden = !previewOn;
        e.target.textContent = previewOn ? 'Hide preview' : 'Show preview';
      } }, 'Hide preview'));

    var form = el('form', { onsubmit: function (e) { e.preventDefault(); save(false); } },
      el('div', { class: 'card' },
        el('div', { class: 'edit-grid' },
          el('label', { class: 'field' }, el('span', null, 'Title'), title),
          el('label', { class: 'field' }, el('span', null, 'Category'), category, dl),
          el('label', { class: 'field' }, el('span', null, 'Status'), status),
          el('label', { class: 'field wide' }, el('span', null, 'Summary'), summary),
          el('label', { class: 'field wide' }, el('span', null, 'Tags'), tags))),
      el('div', { class: 'card' }, tb, panes),
      el('div', { id: 'conflict-box' }),
      el('div', { class: 'sticky-actions' },
        el('label', { class: 'grow' }, note),
        el('button', { type: 'submit', class: 'primary' }, isNew ? 'Create protocol' : 'Save'),
        el('button', { type: 'button', onclick: function () { go(isNew ? '#/' : '#/p/' + pid); } }, 'Cancel')));
    p.appendChild(form);

    if (pid) {
      p.appendChild(attachmentsCard(data, true, function (name) {
        insert((isImage(name) ? '!' : '') + '[' + name + '](attachments/' + encodeURIComponent(name).replace(/%20/g, '%20') + ')');
      }));
    } else {
      p.appendChild(el('p', { class: 'muted small' }, 'You can attach files (PDFs, images, plate layouts…) after the protocol has been created.'));
    }

    form.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(false); }
    });

    function payload() {
      return {
        title: title.value, category: category.value, status: status.value, tags: tags.value,
        summary: summary.value, body: body.value, change_note: note.value,
        client_id: CLIENT_ID, base_revision: S.editor ? S.editor.baseRevision : null
      };
    }

    function save(force) {
      if (!title.value.trim()) { title.focus(); return toast('Please give the protocol a title.', true); }
      var data = payload();
      var req = isNew ? api('POST', '/api/protocols', data) : api('PUT', pUrl(pid), data);
      req.then(function (res) {
        S.editor.dirty = false;
        toast(isNew ? 'Protocol created.' : 'Saved as revision ' + res.meta.revision + '.');
        return refreshList().then(function () { go('#/p/' + res.meta.id); });
      }).catch(function (e) {
        if (e.status === 409 && e.data && e.data.current) return showConflict(e.message, e.data.current);
        fail(e);
      });
    }

    function showConflict(msg, current) {
      var box = $('conflict-box');
      clear(box);
      var theirs = current.meta;
      var diff = diffLines(current.body, body.value);
      box.appendChild(el('div', { class: 'card' },
        el('div', { class: 'notice error' }, msg),
        el('p', null, 'Below: what would change if your version replaced theirs (', el('span', { class: 'diff-legend add' }, 'green = yours'), ', ',
          el('span', { class: 'diff-legend del' }, 'red = only in their version'), '). Choose what to do:'),
        el('div', { class: 'toolbar' },
          el('button', { type: 'button', class: 'primary', onclick: function () {
            if (!confirm('Replace ' + theirs.updated_by + '’s revision ' + theirs.revision + ' with your version? Their version stays available in History.')) return;
            S.editor.baseRevision = theirs.revision;
            clear(box);
            save(true);
          } }, 'Save mine anyway (theirs stays in History)'),
          el('button', { type: 'button', onclick: function () {
            if (!confirm('Discard your changes and load their version?')) return;
            S.editor.dirty = false;
            route();
          } }, 'Discard mine, load theirs')),
        diffView(diff)));
      box.scrollIntoView({ behavior: 'smooth' });
    }
  }

  // --------------------------------------------------------------- history

  function diffLines(a, b) {
    var A = a.split('\n'), B = b.split('\n');
    var n = A.length, m = B.length, i, j;
    if (n * m > 4000000) return null;
    var dp = [];
    for (i = 0; i <= n; i++) dp.push(new Uint32Array(m + 1));
    for (i = n - 1; i >= 0; i--) {
      for (j = m - 1; j >= 0; j--) {
        dp[i][j] = A[i] === B[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    var out = [];
    i = 0; j = 0;
    while (i < n && j < m) {
      if (A[i] === B[j]) { out.push([' ', A[i]]); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(['-', A[i]]); i++; }
      else { out.push(['+', B[j]]); j++; }
    }
    while (i < n) out.push(['-', A[i++]]);
    while (j < m) out.push(['+', B[j++]]);
    return out;
  }

  function diffView(diff) {
    if (!diff) return el('p', { class: 'muted' }, 'The texts are too long to compare.');
    var changed = diff.some(function (d) { return d[0] !== ' '; });
    if (!changed) return el('p', { class: 'muted' }, 'The protocol text is identical.');
    var box = el('div', { class: 'diff' });
    diff.forEach(function (d) {
      box.appendChild(el('div', { class: d[0] === '+' ? 'add' : d[0] === '-' ? 'del' : '' }, (d[0] === ' ' ? '  ' : d[0] + ' ') + d[1]));
    });
    return box;
  }

  function renderHistory(pid) {
    Promise.all([loadProtocol(pid), api('GET', pUrl(pid, '/history'))]).then(function (res) {
      var cur = res[0], hist = res[1].history;
      var p = page();
      p.appendChild(el('a', { href: '#/p/' + pid, class: 'small' }, '← Back to protocol'));
      p.appendChild(el('h1', null, 'History: ' + cur.meta.title));
      var detail = el('div');
      var rows = [];
      var table = el('table', { class: 'hist' }, el('thead', null, el('tr', null,
        el('th', null, 'Rev'), el('th', null, 'Saved'), el('th', null, 'By'), el('th', null, 'Change note'), el('th', null, ''))));
      var tbody = el('tbody');
      hist.forEach(function (h) {
        var isCur = h.revision === cur.meta.revision;
        var tr = el('tr', null,
          el('td', null, String(h.revision)),
          el('td', null, fmtDate(h.updated)),
          el('td', null, h.updated_by || ''),
          el('td', null, h.change_note || el('span', { class: 'muted' }, '–')),
          el('td', { style: 'white-space:nowrap' },
            el('button', { class: 'link', onclick: function () { show(h.revision, tr, 'view'); } }, 'View'),
            isCur ? el('span', { class: 'badge' }, 'current') : [
              el('button', { class: 'link', onclick: function () { show(h.revision, tr, 'diff'); } }, 'Compare'),
              el('button', { class: 'link', onclick: function () {
                if (!confirm('Restore revision ' + h.revision + '? This saves it as a new revision; nothing is lost.')) return;
                api('POST', pUrl(pid, '/history/' + h.revision + '/restore')).then(function () {
                  toast('Revision ' + h.revision + ' restored.');
                  return refreshList().then(function () { go('#/p/' + pid); });
                }).catch(fail);
              } }, 'Restore')]));
        rows.push(tr);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      p.appendChild(el('div', { class: 'card' }, table));
      p.appendChild(detail);

      function show(rev, tr, mode) {
        rows.forEach(function (r) { r.classList.remove('sel'); });
        tr.classList.add('sel');
        api('GET', pUrl(pid, '/history/' + rev)).then(function (snap) {
          clear(detail);
          var card = el('div', { class: 'card' });
          if (mode === 'diff') {
            card.appendChild(el('h2', { class: 'section' }, 'Changes from revision ' + rev + ' to the current revision ' + cur.meta.revision));
            var metaChanges = [];
            ['title', 'category', 'status', 'summary'].forEach(function (k) {
              if ((snap.meta[k] || '') !== (cur.meta[k] || '')) metaChanges.push(capital(k) + ': “' + (snap.meta[k] || '') + '” → “' + (cur.meta[k] || '') + '”');
            });
            if ((snap.meta.tags || []).join(',') !== (cur.meta.tags || []).join(',')) metaChanges.push('Tags: ' + (snap.meta.tags || []).join(', ') + ' → ' + (cur.meta.tags || []).join(', '));
            if (metaChanges.length) card.appendChild(el('ul', { class: 'small' }, metaChanges.map(function (c) { return el('li', null, c); })));
            card.appendChild(diffView(diffLines(snap.body, cur.body)));
          } else {
            card.appendChild(el('h2', { class: 'section' }, 'Revision ' + rev + ': ' + snap.meta.title));
            card.appendChild(el('div', { class: 'markdown', html: md(snap.body, pid) }));
          }
          detail.appendChild(card);
          card.scrollIntoView({ behavior: 'smooth' });
        }).catch(fail);
      }
    }).catch(fail);
  }

  // ------------------------------------------------------------- top bar

  $('btn-new').addEventListener('click', function () { go('#/new'); });
  $('btn-settings').addEventListener('click', function () { go('#/settings'); });
  $('btn-quit').addEventListener('click', function () {
    if (S.editor && S.editor.dirty && !confirm('You have unsaved changes. Quit anyway?')) return;
    if (!S.editor && !confirm('Stop ProtoShare on this computer?')) return;
    leaveEditor();
    api('POST', '/api/shutdown').catch(function () {}).then(function () {
      document.body.innerHTML = '';
      document.body.appendChild(el('div', { class: 'hero' },
        el('h1', null, 'ProtoShare has stopped'),
        el('p', { class: 'muted' }, 'You can close this tab. Start ProtoShare again from its icon whenever you need it.')));
    });
  });

  // ------------------------------------------------------------------ boot

  loadState().then(refreshList).then(route).catch(function (e) {
    page().appendChild(el('div', { class: 'notice error' }, e.message));
  });
  setInterval(function () {
    if (document.hidden || !ready()) return;
    refreshList().catch(function () {});
  }, POLL_MS);
})();
