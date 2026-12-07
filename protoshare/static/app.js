/* ProtoShare user interface (vanilla JavaScript, no build step).
 *
 * Two kinds of protocols:
 *   published ("finalized")  #/p/<id>   /api/protocols/<id>   only reviewers edit
 *   drafts                   #/d/<id>   /api/drafts/<id>      author + reviewers
 */
(function () {
  'use strict';

  var TOKEN = document.querySelector('meta[name="ps-token"]').content;
  var CLIENT_ID = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
    : String(Date.now()) + Math.random().toString(16).slice(2);
  var POLL_MS = 30000;
  var LOCK_RENEW_MS = 5 * 60000;
  var STAGES = {
    draft: 'Draft',
    submitted: 'Waiting for review',
    changes_requested: 'Changes requested'
  };

  var S = {
    app: null,          // /api/state
    list: [],           // published protocols + visible drafts matching the search
    facets: { categories: [], tags: [] },
    query: '', category: '', show: '', tag: '',
    current: null,      // protocol or draft shown in the main pane
    editor: null,       // { kind, pid, dirty, baseRevision }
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
    return fetch(url, { method: method, headers: headers, body: payload, keepalive: /unlock$/.test(url) })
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
    toastTimer = setTimeout(function () { t.hidden = true; }, isError ? 7000 : 2800);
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
  function isDraft(x) { return x === 'draft' || (x && x.kind === 'draft') || (x && x.meta && x.meta.kind === 'draft'); }
  function apiKind(kind) { return kind === 'draft' ? 'drafts' : 'protocols'; }
  function iUrl(kind, pid, rest) { return '/api/' + apiKind(kind) + '/' + encodeURIComponent(pid) + (rest || ''); }
  function attUrl(kind, pid, name) { return iUrl(kind, pid, '/attachments/' + encodeURIComponent(name)); }
  function hashOf(kind, pid, rest) { return (kind === 'draft' ? '#/d/' : '#/p/') + pid + (rest || ''); }
  function md(text, kind, pid) {
    return window.ProtoMarkdown.render(text, {
      attachmentUrl: pid ? function (n) { return attUrl(kind, pid, n); } : null
    });
  }
  function isImage(name) { return /\.(png|jpe?g|gif|webp)$/i.test(name); }
  function capital(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  function ready() { return S.app && S.app.user_name && S.app.user_email && S.app.library && !S.app.email_error; }
  function who(email) { return (S.app && S.app.people && S.app.people[email]) || email || ''; }
  function whoFull(email) { var n = who(email); return n && n !== email ? n + ' <' + email + '>' : (email || ''); }
  function reviewer() { return !!(S.app && S.app.is_reviewer); }
  function hasWorkspace() { return !!(S.app && S.app.workspace); }
  function sameName(a, b) { return (a || '').trim().toLowerCase() === (b || '').trim().toLowerCase(); }
  function mine(meta) { return sameName(meta.created_by, S.app.user); }
  function stageBadge(stage) {
    return el('span', { class: 'badge stage-' + (stage || 'draft') }, STAGES[stage] || 'Draft');
  }
  function confirmAsk(msg) { return window.confirm(msg); }

  // ------------------------------------------------------------ app state

  function loadState() {
    return api('GET', '/api/state').then(function (st) {
      S.app = st;
      $('lib-name').textContent = st.library ? st.library.name : '';
      $('user-chip').textContent = st.user_name ? st.user_name + (st.is_reviewer ? ' · reviewer' : '') : '';
      $('btn-new').disabled = !ready() || !hasWorkspace();
      $('btn-files').disabled = !ready();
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
    var catSel = $('filter-category'), showSel = $('filter-status');
    clear(catSel);
    catSel.appendChild(el('option', { value: '' }, 'All categories'));
    S.facets.categories.forEach(function (c) { catSel.appendChild(el('option', { value: c }, c)); });
    if (S.category && S.facets.categories.indexOf(S.category) < 0) S.category = '';
    catSel.value = S.category;
    clear(showSel);
    [['', 'Everything'], ['published', 'Finalized'], ['draft', reviewer() ? 'All drafts' : 'My drafts'],
     ['submitted', reviewer() ? 'Waiting for my review' : 'Waiting for review'], ['archived', 'Archived']]
      .forEach(function (o) { showSel.appendChild(el('option', { value: o[0] }, o[1])); });
    showSel.value = S.show;

    var cloud = $('tag-cloud');
    clear(cloud);
    S.facets.tags.slice(0, 24).forEach(function (t) {
      cloud.appendChild(el('span', {
        class: 'chip' + (S.tag === t ? ' on' : ''), role: 'button', tabindex: '0',
        onclick: function () { S.tag = S.tag === t ? '' : t; renderSidebar(); }
      }, t));
    });

    var items = S.list.filter(function (p) {
      var show = !S.show ||
        (S.show === 'published' && p.kind === 'published' && p.status !== 'archived') ||
        (S.show === 'archived' && p.kind === 'published' && p.status === 'archived') ||
        (S.show === 'draft' && p.kind === 'draft') ||
        (S.show === 'submitted' && p.kind === 'draft' && p.stage === 'submitted');
      return show && (!S.category || p.category === S.category) &&
        (!S.tag || (p.tags || []).indexOf(S.tag) >= 0);
    });
    // drafts first (they need attention), then finalized protocols
    items.sort(function (a, b) {
      if (a.kind !== b.kind) return a.kind === 'draft' ? -1 : 1;
      return (a.title || '').toLowerCase().localeCompare((b.title || '').toLowerCase());
    });
    $('list-count').textContent = ready()
      ? items.length + ' item' + (items.length === 1 ? '' : 's') + (S.query || S.category || S.show || S.tag ? ' found' : '')
      : '';
    var ul = $('protocol-list');
    clear(ul);
    var active = S.current && S.current.meta;
    items.forEach(function (p) {
      var isActive = active && active.id === p.id && active.kind === p.kind;
      var metaLine = p.kind === 'draft'
        ? [STAGES[p.stage] || 'Draft', p.revision_of ? 'changes' : 'new', 'by ' + who(p.created_by)]
        : [p.category, p.status === 'archived' ? 'Archived' : null, 'rev ' + p.revision + ' · ' + fmtDay(p.updated)];
      ul.appendChild(el('li', { class: p.kind === 'draft' ? 'is-draft stage-' + p.stage : '' },
        el('a', { href: hashOf(p.kind, p.id), class: isActive ? 'active' : '' },
          el('span', { class: 't' }, p.kind === 'draft' ? el('span', { class: 'dot', title: STAGES[p.stage] }) : null, p.title),
          el('span', { class: 'm' }, metaLine.filter(Boolean).join(' · ')),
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
  $('filter-status').addEventListener('change', function (e) { S.show = e.target.value; renderSidebar(); });

  // ------------------------------------------------------------------ router

  function go(hash) {
    if (location.hash === hash) route(); else location.hash = hash;
  }

  window.addEventListener('hashchange', function () {
    if (S.editor && S.editor.dirty && location.hash !== S.lastHash) {
      if (!confirmAsk('You have unsaved changes. Leave without saving?')) {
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
    if (S.editor.pid) api('POST', iUrl(S.editor.kind, S.editor.pid, '/unlock'), { client_id: CLIENT_ID }).catch(function () {});
    clearInterval(S.lockTimer);
    S.editor = null;
  }
  window.addEventListener('pagehide', leaveEditor);

  function route() {
    S.lastHash = location.hash;
    leaveEditor();
    main.scrollTop = 0;
    var parts = location.hash.replace(/^#\/?/, '').split('/');
    if (!ready() || parts[0] === 'settings') return renderSettings(!ready());
    if (parts[0] === 'new') return renderEditor('draft', null);
    if (parts[0] === 'files') return renderFiles();
    if (parts[0] === 'people') return renderPeople();
    if ((parts[0] === 'p' || parts[0] === 'd') && parts[1]) {
      var kind = parts[0] === 'd' ? 'draft' : 'published';
      var pid = decodeURIComponent(parts[1]);
      if (parts[2] === 'edit') return renderEditor(kind, pid);
      if (parts[2] === 'history') return renderHistory(kind, pid);
      return renderItem(kind, pid);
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

  function setupNotices(p) {
    if (S.app.storage && S.app.storage.provider === 'folder') {
      p.appendChild(el('div', { class: 'notice info' },
        el('b', null, 'This library is not on OneDrive or Google Drive. '),
        'Unless this folder is shared in another way (Dropbox, a network drive…), only this computer can see it. ',
        'To use OneDrive or Google Drive, go to ', el('a', { href: '#/settings' }, 'Settings → Storage'),
        ' and pick your drive. There you can create a new library on the drive or open one that is already there. ',
        'To keep these protocols, quit ProtoShare and move this folder',
        S.app.workspace ? ' and its Workspace folder' : '',
        ' into your OneDrive or Google Drive folder, then open it again in Settings.'));
    }
    if (S.app.workspace_error) {
      p.appendChild(el('div', { class: 'notice warn' }, S.app.workspace_error, ' ',
        el('a', { href: '#/settings' }, 'Open Settings')));
    }
    if (S.app.needs_review_setup) {
      p.appendChild(el('div', { class: 'notice info' },
        'This library was created with an older ProtoShare and has no reviewer yet. ',
        'Set up the review workflow to make yourself its reviewer and create the Workspace folder for drafts.',
        el('button', { class: 'primary', onclick: function () {
          if (!confirmAsk('Make “' + S.app.user_name + ' (' + S.app.user + ')” the reviewer of this library and create its Workspace folder?')) return;
          api('POST', '/api/setup-review').then(function (st) { S.app = st; return loadState(); })
            .then(refreshList).then(function () { toast('Review workflow set up.'); route(); }).catch(fail);
        } }, 'Set up review workflow')));
    }
  }

  // -------------------------------------------------------------- settings

  var PROVIDER = {
    onedrive: { name: 'OneDrive', cls: 'prov-onedrive', icon: '☁' },
    googledrive: { name: 'Google Drive', cls: 'prov-google', icon: '▲' },
    folder: { name: 'Folder', cls: 'prov-folder', icon: '📁' }
  };
  function provBadge(storage) {
    var pv = PROVIDER[(storage && storage.provider) || 'folder'] || PROVIDER.folder;
    return el('span', { class: 'prov ' + pv.cls, title: storage ? storage.path : '' }, pv.icon + ' ' + (storage ? storage.label : pv.name));
  }

  function renderSettings(firstRun) {
    S.current = null;
    renderSidebar();
    var st = S.app || {};
    var p = page();
    var hasLib = !!st.library;

    var nameIn = el('input', { type: 'text', value: st.user_name || '', placeholder: 'First and last name', maxlength: '80', required: true });
    var emailIn = el('input', { type: 'email', value: st.user_email || '', placeholder: 'name@umu.se', maxlength: '254', required: true, autocomplete: 'email' });

    function identity() {
      if (!nameIn.value.trim()) { nameIn.focus(); toast('Please enter your name first.', true); return null; }
      if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(emailIn.value.trim())) { emailIn.focus(); toast('Please enter a valid email address first.', true); return null; }
      return { user_name: nameIn.value, user_email: emailIn.value };
    }
    function saveSettings(extra, msg) {
      var body = identity();
      if (!body) return;
      Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
      api('POST', '/api/settings', body).then(function () { return loadState(); }).then(function () {
        toast(msg || 'Settings saved.');
        return refreshList();
      }).then(function () { go('#/'); }).catch(fail);
    }

    if (firstRun) {
      p.appendChild(el('div', { class: 'hero' },
        el('img', { src: 'favicon.svg', alt: '', width: '56', height: '56' }),
        el('h1', null, 'Welcome to ProtoShare'),
        el('p', { class: 'muted' }, 'Write, review and share lab protocols and files – stored on your lab’s OneDrive or Google Drive.')));
    } else {
      p.appendChild(el('h1', null, 'Settings'));
    }
    if (st.library_error) p.appendChild(el('div', { class: 'notice error' }, st.library_error));
    if (st.email_error) p.appendChild(el('div', { class: 'notice error' }, st.email_error));
    if (hasLib && st.workspace_error) p.appendChild(el('div', { class: 'notice warn' }, st.workspace_error));

    // 1. who are you
    p.appendChild(el('form', { class: 'card', onsubmit: function (e) { e.preventDefault(); saveSettings({}); } },
      el('h2', { class: 'section' }, firstRun ? '1. About you' : 'About you'),
      el('div', { class: 'edit-grid two' },
        el('label', { class: 'field' }, el('span', null, 'Your name'), nameIn),
        el('label', { class: 'field' }, el('span', null, 'Your email address'), emailIn)),
      el('div', { class: 'hint', style: 'margin:-8px 0 12px' }, 'Your email identifies you in the lab: it is recorded on everything you write, upload or approve. Use your university address, and the same one on every computer.'),
      hasLib ? el('button', { type: 'submit', class: 'primary' }, 'Save') : null));

    // 2. storage
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, firstRun ? '2. Connect the lab’s storage' : 'Storage'));
    p.appendChild(card);
    if (hasLib) {
      card.appendChild(el('div', { class: 'current-lib' },
        el('div', null, el('b', null, st.library.name), ' ', provBadge(st.storage)),
        el('div', { class: 'small muted' }, 'Library: ', el('code', null, st.library.path)),
        st.workspace ? el('div', { class: 'small muted' }, 'Workspace (drafts and shared files): ', el('code', null, st.workspace.path)) : null));
      card.appendChild(el('p', { class: 'small muted' }, 'To switch to another library, pick it below.'));
    } else {
      card.appendChild(el('p', { class: 'small' }, 'ProtoShare keeps all protocols and files in a folder on OneDrive or Google Drive, shared with the lab. ',
        el('b', null, 'Joining a lab? '), 'Open the library the PI shared with you. ',
        el('b', null, 'Setting up for the first time (PI)? '), 'Choose a drive, make a folder and create the library there.'));
    }

    // libraries found on this computer
    var foundBox = el('div', { class: 'found' }, el('p', { class: 'small muted' }, 'Looking for ProtoShare libraries on your drives…'));
    card.appendChild(el('h3', { class: 'sub' }, 'Libraries on this computer'));
    card.appendChild(foundBox);
    api('GET', '/api/find-libraries').then(function (r) {
      clear(foundBox);
      var libs = r.libraries.filter(function (l) { return !hasLib || l.path !== st.library.path; });
      if (!libs.length) {
        foundBox.appendChild(el('p', { class: 'small muted' }, hasLib ? 'No other libraries found.' :
          'None found yet. If the PI has shared the library with you, accept the invitation and add the shared folders to your drive (OneDrive: “Add shortcut to My files”; Google Drive: “Add shortcut to Drive”). It can take a minute to appear, then reopen this page – or browse to it below.'));
        return;
      }
      libs.forEach(function (l) {
        foundBox.appendChild(el('div', { class: 'found-row' },
          el('div', null, el('b', null, l.name), ' ', provBadge(l.storage), el('div', { class: 'small muted' }, l.path)),
          el('button', { class: 'primary', onclick: function () { saveSettings({ library_path: l.path }, 'Connected to ' + l.name + '.'); } }, 'Open this library')));
      });
    }).catch(function () { clear(foundBox); });

    // drive picker + folder browser
    var browser = el('div', { class: 'browser', hidden: true });
    var driveRow = el('div', { class: 'drive-row' }, el('span', { class: 'small muted' }, 'Detecting OneDrive and Google Drive…'));
    card.appendChild(el('h3', { class: 'sub' }, 'Connect to OneDrive or Google Drive'));
    card.appendChild(driveRow);
    card.appendChild(browser);
    api('GET', '/api/drives').then(function (r) {
      clear(driveRow);
      r.drives.forEach(function (d) {
        var pv = PROVIDER[d.provider] || PROVIDER.folder;
        driveRow.appendChild(el('button', { type: 'button', class: 'drive ' + pv.cls, title: d.path, onclick: function () { openFolder(d.path, d.path); } },
          el('span', { class: 'drive-icon' }, pv.icon), el('span', null, d.label)));
      });
      driveRow.appendChild(el('button', { type: 'button', class: 'drive prov-folder', onclick: function () { openFolder(r.home, ''); } },
        el('span', { class: 'drive-icon' }, PROVIDER.folder.icon), el('span', null, 'Other folder…')));
      if (!r.drives.length) {
        driveRow.appendChild(el('p', { class: 'small muted', style: 'width:100%' },
          'No OneDrive or Google Drive found on this computer. Install ',
          el('a', { href: 'https://www.microsoft.com/microsoft-365/onedrive/download', target: '_blank', rel: 'noopener noreferrer' }, 'OneDrive'), ' or ',
          el('a', { href: 'https://www.google.com/drive/download/', target: '_blank', rel: 'noopener noreferrer' }, 'Google Drive for desktop'),
          ' and sign in, then reopen this page. You can also use a lab network drive via “Other folder”.'));
      }
    }).catch(fail);

    var libNameIn = el('input', { type: 'text', value: 'NadeemLab Protocols', maxlength: '100' });

    function openFolder(path, driveRoot) {
      api('GET', '/api/browse?path=' + encodeURIComponent(path)).then(function (r) { drawBrowser(r, driveRoot); }).catch(fail);
    }

    function drawBrowser(r, driveRoot) {
      browser.hidden = false;
      clear(browser);
      var crumbs = el('div', { class: 'crumbs' });
      if (r.parent && (!driveRoot || r.path.length > driveRoot.length)) {
        crumbs.appendChild(el('button', { type: 'button', class: 'link', onclick: function () { openFolder(r.parent, driveRoot); } }, '← Up'));
      }
      crumbs.appendChild(el('code', null, r.path));
      browser.appendChild(crumbs);

      if (r.kind === 'library') {
        browser.appendChild(el('div', { class: 'notice info' }, 'This folder is a ProtoShare library. ',
          el('button', { class: 'primary', onclick: function () { saveSettings({ library_path: r.path }, 'Connected.'); } }, 'Open this library')));
      } else if (r.kind === 'workspace') {
        browser.appendChild(el('div', { class: 'notice warn' }, 'This is a Workspace folder. Open the library folder next to it instead (the one without “- Workspace”).'));
      }

      var ul = el('ul', { class: 'folder-list' });
      if (!r.folders.length) ul.appendChild(el('li', { class: 'muted small' }, 'No folders here.'));
      r.folders.forEach(function (f) {
        ul.appendChild(el('li', null,
          el('button', { type: 'button', class: 'folder', onclick: function () { openFolder(f.path, driveRoot); } },
            '📁 ' + f.name),
          f.kind === 'library' ? [el('span', { class: 'badge cat' }, 'ProtoShare library'),
            el('button', { type: 'button', class: 'primary small-btn', onclick: function () { saveSettings({ library_path: f.path }, 'Connected.'); } }, 'Open')] : null,
          f.kind === 'workspace' ? el('span', { class: 'badge' }, 'Workspace') : null));
      });
      browser.appendChild(ul);

      var newName = el('input', { type: 'text', placeholder: 'New folder name', maxlength: '100' });
      browser.appendChild(el('form', { class: 'browser-actions', onsubmit: function (e) {
        e.preventDefault();
        if (!newName.value.trim()) return newName.focus();
        api('POST', '/api/mkdir', { path: r.path, name: newName.value.trim() }).then(function (nr) { drawBrowser(nr, driveRoot); }).catch(fail);
      } }, newName, el('button', { type: 'submit' }, 'New folder')));

      if (r.kind !== 'library' && r.kind !== 'workspace') {
        browser.appendChild(el('div', { class: 'create-box' },
          el('div', null, el('b', null, 'Create a new library here'), el('div', { class: 'small muted' },
            'For the PI, once. ProtoShare creates two folders here: the library, and a matching “… - Workspace” folder for drafts and shared files. You become the reviewer.')),
          el('label', { class: 'field' }, el('span', null, 'Library name'), libNameIn),
          el('button', { type: 'button', class: 'primary', onclick: function () {
            var name = libNameIn.value.trim();
            if (!name) return libNameIn.focus();
            if (!identity()) return;
            if (!confirmAsk('Create the folders\n“' + name + '” and “' + name + ' - Workspace”\nin ' + r.path + '?')) return;
            api('POST', '/api/mkdir', { path: r.path, name: name }).then(function (nr) {
              return saveSettings({ library_path: nr.path, create: true, library_name: name }, 'Library created. Next: share the two folders with the lab (see Settings).');
            }).catch(fail);
          } }, 'Create library here')));
      }
      browser.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }

    // manual path (fallback) and workspace override
    var pathIn = el('input', { type: 'text', value: '', placeholder: 'Paste a library folder path' });
    var wsIn = el('input', { type: 'text', value: st.workspace_path || '', placeholder: 'Found automatically next to the library folder' });
    card.appendChild(el('details', { class: 'help' },
      el('summary', null, 'Enter a folder path instead'),
      el('form', { style: 'display:flex;gap:8px;margin-top:8px', onsubmit: function (e) {
        e.preventDefault();
        if (pathIn.value.trim()) saveSettings({ library_path: pathIn.value }, 'Connected.');
      } }, pathIn, el('button', { type: 'submit' }, 'Open'))));
    if (hasLib) {
      card.appendChild(el('details', { class: 'help' },
        el('summary', null, 'Workspace folder (advanced)'),
        el('form', { style: 'margin-top:8px', onsubmit: function (e) {
          e.preventDefault();
          saveSettings({ workspace_path: wsIn.value }, 'Workspace folder saved.');
        } }, el('div', { style: 'display:flex;gap:8px' }, wsIn, el('button', { type: 'submit' }, 'Save')),
          el('div', { class: 'hint' }, 'Only needed if the Workspace folder is not right next to the library folder on your computer.'))));
    }

    if (hasLib && reviewer()) {
      p.appendChild(reviewersCard());
      p.appendChild(sharingCard());
    }
    if (hasLib) p.appendChild(el('p', { class: 'small muted' }, 'ProtoShare ' + st.version));
    if (!st.user_name) nameIn.focus();
  }

  function reviewersCard() {
    var lib = S.app.library;
    var names = lib.reviewers.slice();
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Reviewers and access'),
      el('p', { class: 'small muted' }, 'Reviewers can edit, finalize, delete and lock. Everyone else writes drafts, submits them for review and shares files. ',
        el('a', { href: '#/people' }, 'See everyone who uses the library →')));
    var ul = el('ul', { class: 'att-list' });
    var input = el('input', { type: 'email', placeholder: 'Add a reviewer by email (e.g. a postdoc)', maxlength: '254' });
    function save(body) {
      api('POST', '/api/reviewers', body).then(function () { return loadState(); })
        .then(function () { toast('Saved.'); renderSettings(false); }).catch(fail);
    }
    names.forEach(function (n) {
      ul.appendChild(el('li', null, el('span', { class: 'name' }, whoFull(n)),
        names.length > 1 ? el('button', { type: 'button', class: 'link danger', onclick: function () {
          if (sameName(n, S.app.user) && !confirmAsk('Remove yourself as reviewer? You will no longer be able to finalize protocols.')) return;
          save({ reviewers: names.filter(function (x) { return x !== n; }) });
        } }, 'Remove') : el('span', { class: 'muted small' }, 'at least one reviewer is needed')));
    });
    card.appendChild(ul);
    card.appendChild(el('form', { style: 'display:flex;gap:8px;margin-bottom:18px', onsubmit: function (e) {
      e.preventDefault();
      if (input.value.trim()) save({ reviewers: names.concat([input.value.trim()]) });
    } }, input, el('button', { type: 'submit' }, 'Add reviewer')));

    var domIn = el('input', { type: 'text', value: (lib.allowed_domains || []).join(', '), placeholder: 'e.g. umu.se (leave empty to allow any address)' });
    card.appendChild(el('form', { onsubmit: function (e) {
      e.preventDefault();
      save({ allowed_domains: domIn.value.split(/[\s,;]+/).filter(Boolean) });
    } },
      el('label', { class: 'field' }, el('span', null, 'Allowed email domains'), domIn,
        el('div', { class: 'hint' }, 'Only people whose email ends in one of these domains can use the library in ProtoShare (subdomains such as student.umu.se are included). Reviewers are always allowed.')),
      el('button', { type: 'submit' }, 'Save domains')));
    return card;
  }

  function sharingCard() {
    var lib = S.app.library, ws = S.app.workspace;
    var prov = (S.app.storage && S.app.storage.provider) || 'folder';
    var libName = lib.path.split(/[\\/]/).pop(), wsName = ws ? ws.path.split(/[\\/]/).pop() : libName + ' - Workspace';
    var steps = {
      onedrive: [
        ['Library “' + libName + '”', 'In OneDrive (web or File Explorer/Finder), right-click the folder → Share → add the students’ emails → set ', el('b', null, 'Can view'), '. Add other reviewers with ', el('b', null, 'Can edit'), '.'],
        ['Workspace “' + wsName + '”', 'Share it with everyone in the lab with ', el('b', null, 'Can edit'), '.'],
        ['Each member', 'opens the invitation and clicks ', el('b', null, 'Add shortcut to My files'), ' for both folders, so they sync to their computer side by side. Then they open ProtoShare and click the library under “Libraries on this computer”.']],
      googledrive: [
        ['Library “' + libName + '”', 'In Google Drive, right-click the folder → Share → add the students’ emails as ', el('b', null, 'Viewer'), '. Add other reviewers as ', el('b', null, 'Editor'), '.'],
        ['Workspace “' + wsName + '”', 'Share it with everyone in the lab as ', el('b', null, 'Editor'), '.'],
        ['Each member', 'opens “Shared with me”, right-clicks each folder → ', el('b', null, 'Organize → Add shortcut'), ' → put both shortcuts in the same place in My Drive. Google Drive for desktop syncs them; then they open ProtoShare and click the library under “Libraries on this computer”.']],
      folder: [
        ['Library “' + libName + '”', 'Give students read-only access and reviewers write access.'],
        ['Workspace “' + wsName + '”', 'Give everyone write access.'],
        ['Each member', 'makes both folders available on their computer, opens ProtoShare and picks the library folder.']]
    }[prov] || [];
    return el('div', { class: 'card' },
      el('h2', { class: 'section' }, 'Sharing with the lab ', provBadge(S.app.storage)),
      el('ol', { class: 'share-steps' }, steps.map(function (st) { return el('li', null, el('b', null, st[0] + ': '), st.slice(1)); })),
      el('p', { class: 'small muted' }, 'Because students can only view the library folder, only reviewers can change finalized protocols and locked files – ',
        prov === 'googledrive' ? 'Google Drive enforces' : prov === 'onedrive' ? 'OneDrive enforces' : 'the folder permissions enforce', ' this. Everything students write or upload goes into the Workspace folder on the same drive.'),
      prov === 'googledrive' ? el('p', { class: 'small muted' }, 'Tip: use folders in My Drive rather than a Google shared drive – a shared drive gives every member the same access to all its folders, so students could change finalized protocols.') : null);
  }

  // ------------------------------------------------------------------ home

  function renderHome() {
    var p = page();
    var lib = S.app.library;
    var published = S.list.filter(function (x) { return x.kind === 'published'; });
    var drafts = S.list.filter(function (x) { return x.kind === 'draft'; });
    var queue = drafts.filter(function (x) { return x.stage === 'submitted'; });
    p.appendChild(el('h1', null, lib.name, ' ', provBadge(S.app.storage)));
    setupNotices(p);

    if (reviewer()) {
      p.appendChild(listCard('Waiting for your review' + (queue.length ? ' (' + queue.length + ')' : ''), queue,
        'Nothing to review right now. Drafts appear here when someone clicks “Submit for review”.', true));
      var others = drafts.filter(function (x) { return x.stage !== 'submitted'; });
      if (others.length) p.appendChild(listCard('Drafts in progress', others, '', true));
    } else {
      p.appendChild(listCard('My drafts', drafts,
        hasWorkspace() ? ['You have no drafts. ', el('a', { href: '#/new' }, 'Write a new protocol'),
          ' or open a finalized protocol and click “Suggest changes”.'] : 'Drafts are unavailable until the Workspace folder is found.', true));
    }

    p.appendChild(el('div', { class: 'stat-row' },
      el('div', { class: 'stat' }, el('b', null, String(published.length)), 'finalized protocols'),
      el('div', { class: 'stat' }, el('b', null, String(drafts.length)), reviewer() ? 'drafts' : 'my drafts'),
      el('div', { class: 'stat' }, el('b', null, String(queue.length)), 'waiting for review')));

    var recent = published.slice().sort(function (a, b) { return (b.updated || '').localeCompare(a.updated || ''); }).slice(0, 8);
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Recently finalized'));
    if (!recent.length) {
      card.appendChild(el('p', { class: 'muted' }, 'No finalized protocols yet.'));
    } else {
      var t = el('table', { class: 'hist' }, el('thead', null, el('tr', null,
        el('th', null, 'Protocol'), el('th', null, 'Category'), el('th', null, 'Updated by'), el('th', null, 'When'))));
      var tb = el('tbody');
      recent.forEach(function (x) {
        tb.appendChild(el('tr', null, el('td', null, el('a', { href: hashOf('published', x.id) }, x.title)),
          el('td', null, x.category || ''), el('td', null, who(x.updated_by)), el('td', null, fmtDate(x.updated))));
      });
      t.appendChild(tb);
      card.appendChild(t);
    }
    p.appendChild(card);
    p.appendChild(el('div', { class: 'card small' },
      el('h2', { class: 'section' }, 'How it works'),
      el('ol', null,
        el('li', null, el('b', null, 'Write: '), '“+ New protocol” starts a draft. Only you', reviewer() ? '' : ' and the reviewers', ' can see it.'),
        el('li', null, el('b', null, 'Submit: '), 'when it is ready, click “Submit for review”.'),
        el('li', null, el('b', null, 'Review: '), 'a reviewer edits it, comments, or sends it back with requested changes.'),
        el('li', null, el('b', null, 'Finalize: '), 'the reviewer clicks “Publish” and the protocol becomes available to everyone.'),
        el('li', null, el('b', null, 'Improve: '), 'on a finalized protocol, “Suggest changes” starts a draft of the next version.'))));
  }

  function listCard(title, items, emptyMsg, showStage) {
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, title));
    if (!items.length) {
      if (!emptyMsg) return el('span');
      card.appendChild(el('p', { class: 'muted small' }, emptyMsg));
      return card;
    }
    var t = el('table', { class: 'hist' }, el('thead', null, el('tr', null,
      el('th', null, 'Draft'), el('th', null, 'Author'), el('th', null, 'Status'), el('th', null, 'Last change'))));
    var tb = el('tbody');
    items.slice().sort(function (a, b) { return (b.updated || '').localeCompare(a.updated || ''); }).forEach(function (x) {
      tb.appendChild(el('tr', null,
        el('td', null, el('a', { href: hashOf('draft', x.id) }, x.title), x.revision_of ? el('span', { class: 'muted small' }, ' (changes to a finalized protocol)') : null),
        el('td', null, el('span', { title: x.created_by }, who(x.created_by))),
        el('td', null, showStage ? stageBadge(x.stage) : ''),
        el('td', null, fmtDate(x.updated))));
    });
    t.appendChild(tb);
    card.appendChild(t);
    return card;
  }

  // ---------------------------------------------------- protocol / draft view

  function loadItem(kind, pid) {
    return api('GET', iUrl(kind, pid)).then(function (data) { S.current = data; renderSidebar(); return data; });
  }

  function renderItem(kind, pid) {
    loadItem(kind, pid).then(function (data) { drawItem(data); }).catch(function (e) {
      S.current = null;
      var p = page();
      p.appendChild(el('div', { class: 'notice error' }, e.status === 404 && kind === 'draft'
        ? 'This draft no longer exists – it may have been published or deleted.' : e.message));
      p.appendChild(el('a', { href: '#/' }, 'Back to the library'));
    });
  }

  function drawItem(data) {
    var m = data.meta, pid = m.id, kind = m.kind;
    var draft = kind === 'draft';
    var p = page();
    p.appendChild(el('div', { id: 'update-banner' }));

    if (data.sync_conflicts && data.sync_conflicts.length) {
      p.appendChild(el('div', { class: 'notice warn' },
        'Your sync service created conflicting copies in this protocol’s folder (',
        el('code', null, data.sync_conflicts.join(', ')),
        '). Someone probably edited at the same time while offline. Compare them with the current text, then delete the extra files.'));
    }
    if (data.lock && data.lock.client !== CLIENT_ID) {
      p.appendChild(el('div', { class: 'notice warn' },
        who(data.lock.user) + ' has been editing this ' + (draft ? 'draft' : 'protocol') + ' since ' + fmtDate(data.lock.since) + '.'));
    }

    if (draft) {
      var stageText = {
        draft: mine(m) ? 'This is your draft. Only you and the reviewers can see it. Click “Submit for review” when it is ready.'
          : 'Draft by ' + who(m.created_by) + '. Not submitted for review yet.',
        submitted: reviewer() ? whoFull(m.created_by) + ' submitted this draft for review. Edit it if needed, then publish it or send it back with requested changes.'
          : 'Submitted for review. A reviewer will publish it or ask for changes.',
        changes_requested: mine(m) ? 'A reviewer asked for changes – see the review discussion below, edit the draft and submit it again.'
          : 'Sent back to ' + who(m.created_by) + ' for changes.'
      }[m.stage || 'draft'];
      p.appendChild(el('div', { class: 'notice ' + (m.stage === 'changes_requested' ? 'warn' : 'info') }, stageBadge(m.stage), ' ', stageText));
      if (m.revision_of) {
        p.appendChild(el('div', { class: 'notice info' }, 'Proposed changes to the finalized protocol ',
          data.original ? el('a', { href: hashOf('published', data.original.id) }, '“' + data.original.title + '” (revision ' + data.original.revision + ')')
            : el('i', null, '(which has since been deleted – publishing creates a new protocol)'),
          data.original && data.original.revision !== m.base_revision
            ? el('b', null, ' – it has been updated since this draft was started (revision ' + m.base_revision + ').') : '.'));
      }
    } else if (data.pending_drafts && data.pending_drafts.length) {
      p.appendChild(el('div', { class: 'notice info' }, 'Changes in progress: ',
        data.pending_drafts.map(function (d, i) {
          return [i ? ', ' : '', el('a', { href: hashOf('draft', d.id) }, who(d.created_by) + ' (' + (STAGES[d.stage] || 'Draft').toLowerCase() + ')')];
        })));
    }

    p.appendChild(el('div', { class: 'proto-head' },
      el('h1', null, m.title),
      el('div', null,
        draft ? el('span', { class: 'badge kind-draft' }, 'Draft') : el('span', { class: 'badge status-' + m.status }, m.status === 'archived' ? 'Archived' : 'Finalized'),
        m.category ? el('span', { class: 'badge cat' }, m.category) : null,
        (m.tags || []).map(function (t) { return el('span', { class: 'badge' }, '#' + t); })),
      el('div', { class: 'proto-meta' },
        (draft ? 'Draft revision ' : 'Revision ') + m.revision + ' · updated ' + fmtDate(m.updated) + ' by ' + who(m.updated_by) +
        ' · ' + (draft ? 'started ' : 'written ') + fmtDay(m.created) + ' by ' + whoFull(m.created_by) +
        ((m.contributors || []).length > 1 ? ' · contributors: ' + m.contributors.map(who).join(', ') : ''))));

    var compareBox = el('div');
    var tb = el('div', { class: 'toolbar' });
    if (data.can_edit) tb.appendChild(el('button', { class: draft ? '' : 'primary', onclick: function () { go(hashOf(kind, pid, '/edit')); } }, 'Edit'));
    if (draft) {
      if (mine(m) && m.stage !== 'submitted') {
        tb.appendChild(el('button', { class: 'primary', onclick: function () { submitDraft(m); } }, 'Submit for review'));
      }
      if (m.stage === 'submitted' && mine(m)) {
        tb.appendChild(el('button', { onclick: function () {
          api('POST', iUrl('draft', pid, '/withdraw')).then(function () { toast('Withdrawn – you can keep editing.'); return refreshList(); })
            .then(route).catch(fail);
        } }, 'Withdraw submission'));
      }
      if (reviewer()) tb.appendChild(el('button', { class: 'primary publish', onclick: function () { publishDraft(data); } }, 'Publish (finalize)'));
      if (m.revision_of && data.original) {
        tb.appendChild(el('button', { onclick: function () {
          api('GET', iUrl('published', m.revision_of)).then(function (orig) {
            clear(compareBox);
            compareBox.appendChild(el('div', { class: 'card' },
              el('h2', { class: 'section' }, 'Differences from the finalized version (revision ' + orig.meta.revision + ')'),
              el('p', { class: 'small muted' }, 'Green: added in this draft. Red: removed.'),
              diffView(diffLines(orig.body, data.body))));
            compareBox.scrollIntoView({ behavior: 'smooth' });
          }).catch(fail);
        } }, 'Compare with finalized'));
      }
    } else if (hasWorkspace()) {
      tb.appendChild(el('button', { class: reviewer() ? '' : 'primary', title: 'Start a draft of the next version of this protocol', onclick: function () {
        api('POST', iUrl('published', pid, '/suggest')).then(function (d) {
          toast('Draft started – your changes stay private until a reviewer publishes them.');
          return refreshList().then(function () { go(hashOf('draft', d.meta.id, '/edit')); });
        }).catch(fail);
      } }, 'Suggest changes'));
      tb.appendChild(el('button', { title: 'Start a new protocol based on this one', onclick: function () {
        api('POST', iUrl('published', pid, '/template')).then(function (d) {
          toast('New draft created from this protocol.');
          return refreshList().then(function () { go(hashOf('draft', d.meta.id, '/edit')); });
        }).catch(fail);
      } }, 'Use as template'));
    }
    tb.appendChild(el('button', { onclick: function () { go(hashOf(kind, pid, '/history')); } }, 'History (' + m.revision + ')'));
    tb.appendChild(el('button', { onclick: function () { window.print(); } }, 'Print / PDF'));
    tb.appendChild(el('a', { href: iUrl(kind, pid, '/export'), download: '' }, el('button', { type: 'button', tabindex: '-1' }, 'Export .md')));
    if (draft ? (mine(m) || reviewer()) : reviewer()) {
      tb.appendChild(el('button', { class: 'danger', onclick: function () {
        var q = draft ? 'Delete the draft “' + m.title + '”?\n\nIt is moved to the Workspace’s trash folder.'
          : 'Move “' + m.title + '” to the library’s trash folder?\n\nIt disappears for everyone, but can be recovered from the “trash” folder inside the library.';
        if (!confirmAsk(q)) return;
        api('DELETE', iUrl(kind, pid)).then(function () {
          toast(draft ? 'Draft deleted.' : 'Protocol moved to trash.');
          S.current = null;
          return refreshList();
        }).then(function () { go('#/'); }).catch(fail);
      } }, draft ? 'Delete draft' : 'Delete'));
    }
    p.appendChild(tb);
    p.appendChild(compareBox);

    if (m.summary) p.appendChild(el('p', { class: 'summary' }, m.summary));
    var body = el('div', { class: 'card markdown', html: md(data.body, kind, pid) });
    if (!data.body.trim()) body.innerHTML = '<p class="muted">This protocol has no text yet.</p>';
    p.appendChild(body);

    p.appendChild(attachmentsCard(data, false));
    p.appendChild(commentsCard(data));
  }

  function submitDraft(m) {
    var note = window.prompt('Submit “' + m.title + '” for review?\n\nOptional message for the reviewer:', '');
    if (note === null) return;
    api('POST', iUrl('draft', m.id, '/submit'), { note: note }).then(function () {
      toast('Submitted for review.');
      return refreshList();
    }).then(route).catch(fail);
  }

  function publishDraft(data) {
    var m = data.meta;
    var msg = m.revision_of && data.original
      ? 'Publish these changes to “' + data.original.title + '”?\nEveryone will see the new version; the previous version stays in History.'
      : 'Publish “' + m.title + '”?\nIt becomes a finalized protocol that everyone in the lab can see.';
    var note = window.prompt(msg + '\n\nOptional note for the history (e.g. “Approved after lab meeting”):', '');
    if (note === null) return;
    (function doPublish(force) {
      api('POST', iUrl('draft', m.id, '/publish'), { change_note: note, force: force }).then(function (res) {
        toast('Published – everyone can now see it.');
        return refreshList().then(function () { go(hashOf('published', res.meta.id)); });
      }).catch(function (e) {
        if (e.status === 409) {
          if (confirmAsk(e.message + '\n\nPublish anyway? The draft’s text replaces the current finalized text (which stays in History).')) doPublish(true);
        } else fail(e);
      });
    })(false);
  }

  function uploadFiles(kind, pid, files) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) return Promise.resolve([]);
    toast('Uploading ' + list.length + ' file' + (list.length > 1 ? 's' : '') + '…');
    var names = [];
    return list.reduce(function (chain, f) {
      return chain.then(function () {
        return api('POST', iUrl(kind, pid, '/attachments'), f, { 'X-Filename': encodeURIComponent(f.name) })
          .then(function (r) { names.push(r.name); });
      });
    }, Promise.resolve()).then(function () { toast('Upload finished.'); return names; });
  }

  function attachmentsCard(data, inEditor, onInsert) {
    var pid = data.meta.id, kind = data.meta.kind;
    var editable = data.can_edit;
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Attachments'));
    var ul = el('ul', { class: 'att-list' });
    function draw(list) {
      clear(ul);
      if (!list.length) ul.appendChild(el('li', { class: 'muted small' }, 'No files attached.'));
      list.forEach(function (a) {
        ul.appendChild(el('li', null,
          el('a', { class: 'name', href: attUrl(kind, pid, a.name), target: '_blank', rel: 'noopener' }, a.name),
          el('span', { class: 'muted small' }, fmtSize(a.size)),
          inEditor ? el('button', { type: 'button', class: 'link', title: 'Insert a link into the text',
            onclick: function () { onInsert(a.name); } }, 'Insert') : null,
          el('a', { href: attUrl(kind, pid, a.name) + '?download=1', class: 'small no-print' }, 'Download'),
          editable ? el('button', { type: 'button', class: 'link danger no-print', title: 'Delete file', onclick: function () {
            if (!confirmAsk('Delete the attachment “' + a.name + '”?')) return;
            api('DELETE', attUrl(kind, pid, a.name)).then(reload).catch(fail);
          } }, 'Delete') : null));
      });
    }
    function reload() {
      return api('GET', iUrl(kind, pid)).then(function (d) {
        if (!inEditor && S.current && S.current.meta.id === pid) S.current = d;
        draw(d.attachments);
        return d;
      });
    }
    draw(data.attachments);
    card.appendChild(ul);
    if (!editable) return card;
    var input = el('input', { type: 'file', multiple: true, hidden: true, onchange: function () {
      uploadFiles(kind, pid, input.files).then(function (names) {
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
      uploadFiles(kind, pid, e.dataTransfer.files).then(reload).catch(fail);
    });
    card.appendChild(dz);
    return card;
  }

  function commentsCard(data) {
    var m = data.meta, pid = m.id, kind = m.kind, draft = kind === 'draft';
    var card = el('div', { class: 'card' }, el('h2', { class: 'section' }, draft ? 'Review discussion' : 'Discussion'));
    if (draft) card.appendChild(el('p', { class: 'small muted' }, 'Only the author and reviewers see this. It is kept with the protocol when it is published.'));
    var list = el('div');
    function draw(comments) {
      clear(list);
      if (!comments.length) list.appendChild(el('p', { class: 'muted small' }, draft ? 'No comments yet.' : 'No comments yet. Share tips, troubleshooting or results here.'));
      comments.forEach(function (c) {
        list.appendChild(el('div', { class: 'comment' },
          el('span', { class: 'who', title: c.author }, who(c.author)), el('span', { class: 'when' }, fmtDate(c.created)),
          (sameName(c.author, S.app.user) || reviewer()) ? el('button', { class: 'link danger small no-print', onclick: function () {
            if (!confirmAsk('Delete this comment?')) return;
            api('DELETE', iUrl(kind, pid, '/comments/' + c.id)).then(reload).catch(fail);
          } }, 'Delete') : null,
          el('div', { class: 'txt' }, c.text)));
      });
    }
    function reload() { return api('GET', iUrl(kind, pid)).then(function (d) { draw(d.comments); }); }
    draw(data.comments);
    card.appendChild(list);
    if (!hasWorkspace()) return card;
    var ta = el('textarea', { rows: '3', placeholder: draft && reviewer() ? 'Feedback for ' + who(m.created_by) + '…' : 'Add a comment…', maxlength: '5000' });
    var buttons = el('div', { style: 'margin-top:8px;display:flex;gap:8px' }, el('button', { type: 'submit' }, 'Post comment'));
    if (draft && reviewer() && m.stage !== 'changes_requested') {
      buttons.appendChild(el('button', { type: 'button', class: 'warn-btn', onclick: function () {
        if (!ta.value.trim()) { ta.focus(); return toast('Write what should be changed first.', true); }
        api('POST', iUrl('draft', pid, '/request-changes'), { text: ta.value }).then(function () {
          toast('Sent back to ' + who(m.created_by) + ' with your requested changes.');
          return refreshList();
        }).then(route).catch(fail);
      } }, 'Request changes'));
    }
    card.appendChild(el('form', { class: 'no-print', style: 'margin-top:12px', onsubmit: function (e) {
      e.preventDefault();
      if (!ta.value.trim()) return;
      api('POST', iUrl(kind, pid, '/comments'), { text: ta.value }).then(function () { ta.value = ''; return reload(); }).catch(fail);
    } }, ta, buttons));
    return card;
  }

  function checkForUpdates() {
    var banner = $('update-banner');
    if (!S.current || !banner) return;
    var cur = S.current.meta;
    var fresh = S.list.filter(function (x) { return x.id === cur.id && x.kind === cur.kind; })[0];
    if (fresh && (fresh.revision > cur.revision || (fresh.stage || '') !== (cur.stage || ''))) {
      clear(banner);
      banner.appendChild(el('div', { class: 'notice info' },
        who(fresh.updated_by) + ' changed this ' + (cur.kind === 'draft' ? 'draft' : 'protocol') + '.',
        S.editor ? ' Your save will warn you about it.' : el('button', { onclick: function () { route(); } }, 'Show it')));
    } else if (!fresh && cur.kind === 'draft' && !S.query) {
      clear(banner);
      banner.appendChild(el('div', { class: 'notice info' }, 'This draft has been published or deleted. ',
        el('a', { href: '#/' }, 'Back to the library')));
    }
  }

  // ---------------------------------------------------------------- editor

  function renderEditor(kind, pid) {
    var load = pid ? loadItem(kind, pid) : Promise.resolve(null);
    load.then(function (data) {
      if (data && !data.can_edit) { toast('Only reviewers can edit finalized protocols. Use “Suggest changes”.', true); return go(hashOf(kind, pid)); }
      drawEditor(kind, data);
    }).catch(fail);
  }

  function drawEditor(kind, data) {
    var isNew = !data;
    var m = isNew ? { title: '', category: '', tags: [], status: 'active', summary: '' } : data.meta;
    var pid = isNew ? null : m.id;
    var draft = kind === 'draft';
    S.editor = { kind: kind, pid: pid, dirty: false, baseRevision: isNew ? null : m.revision };
    if (isNew) { S.current = null; renderSidebar(); }

    var p = page();
    p.appendChild(el('div', { id: 'update-banner' }));
    p.appendChild(el('h1', null, isNew ? 'New protocol' : draft ? 'Edit draft' : 'Edit finalized protocol'));
    if (isNew) p.appendChild(el('div', { class: 'notice info' }, 'This starts a private draft. Only you and the reviewers can see it until a reviewer publishes it.'));
    if (!draft) p.appendChild(el('div', { class: 'notice warn' }, 'You are editing the finalized version that everyone uses. Your change is visible to the whole lab as soon as you save.'));
    var lockBox = el('div');
    p.appendChild(lockBox);

    if (pid) {
      var takeLock = function () {
        api('POST', iUrl(kind, pid, '/lock'), { client_id: CLIENT_ID }).then(function (r) {
          clear(lockBox);
          if (r.other) {
            lockBox.appendChild(el('div', { class: 'notice warn' },
              who(r.other.user) + ' started editing this at ' + fmtDate(r.other.since) +
              '. If you both save, the second person to save will be asked how to combine the changes.'));
          }
        }).catch(function () {});
      };
      takeLock();
      S.lockTimer = setInterval(takeLock, LOCK_RENEW_MS);
    }

    var dl = el('datalist', { id: 'cat-list' }, S.facets.categories.map(function (c) { return el('option', { value: c }); }));
    var title = el('input', { type: 'text', value: m.title, maxlength: '200', required: true, placeholder: 'e.g. Western blot – wet transfer' });
    var category = el('input', { type: 'text', value: m.category, maxlength: '80', list: 'cat-list', placeholder: 'e.g. Protein, Cell culture, Imaging' });
    var status = el('select', null, [['active', 'Finalized (in use)'], ['archived', 'Archived (no longer used)']].map(function (s) { return el('option', { value: s[0] }, s[1]); }));
    status.value = m.status === 'archived' ? 'archived' : 'active';
    var tags = el('input', { type: 'text', value: (m.tags || []).join(', '), placeholder: 'comma separated, e.g. western, transfer, pvdf' });
    var summary = el('input', { type: 'text', value: m.summary, maxlength: '500', placeholder: 'One sentence: what is it for?' });
    var body = el('textarea', { spellcheck: 'true' });
    body.value = isNew ? S.app.template : data.body;
    var preview = el('div', { class: 'preview markdown' });
    var panes = el('div', { class: 'editor-panes split' }, body, preview);
    var note = el('input', { type: 'text', maxlength: '300', placeholder: isNew ? 'Optional' : 'What did you change? e.g. “Increased blocking time to 1 h”' });

    function updatePreview() { preview.innerHTML = md(body.value, kind, pid); }
    var pvTimer;
    function markDirty() {
      if (S.editor) S.editor.dirty = true;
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
      var n = 0;
      var out = v.slice(ls, e).split('\n').map(function (l) {
        n++;
        return (typeof prefix === 'function' ? prefix(n) : prefix) + l;
      }).join('\n');
      body.setRangeText(out, ls, e, 'end');
      body.focus();
      markDirty();
    }
    function insert(text) {
      var s = body.selectionStart;
      var pre = s > 0 && body.value.charAt(s - 1) !== '\n' ? '\n' : '';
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

    var form = el('form', { onsubmit: function (e) { e.preventDefault(); save(); } },
      el('div', { class: 'card' },
        el('div', { class: 'edit-grid' },
          el('label', { class: 'field' + (draft ? ' span2' : '') }, el('span', null, 'Title'), title),
          el('label', { class: 'field' }, el('span', null, 'Category'), category, dl),
          draft ? null : el('label', { class: 'field' }, el('span', null, 'Status'), status),
          el('label', { class: 'field wide' }, el('span', null, 'Summary'), summary),
          el('label', { class: 'field wide' }, el('span', null, 'Tags'), tags))),
      el('div', { class: 'card' }, tb, panes),
      el('div', { id: 'conflict-box' }),
      el('div', { class: 'sticky-actions' },
        el('label', { class: 'grow' }, note),
        el('button', { type: 'submit', class: 'primary' }, isNew ? 'Create draft' : draft ? 'Save draft' : 'Save'),
        el('button', { type: 'button', onclick: function () { go(isNew ? '#/' : hashOf(kind, pid)); } }, 'Cancel')));
    p.appendChild(form);

    if (pid) {
      p.appendChild(attachmentsCard(data, true, function (name) {
        insert((isImage(name) ? '!' : '') + '[' + name + '](attachments/' + encodeURIComponent(name) + ')');
      }));
    } else {
      p.appendChild(el('p', { class: 'muted small' }, 'You can attach files (PDFs, images, plate layouts…) after the draft has been created.'));
    }

    form.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); }
    });

    function payload() {
      return {
        title: title.value, category: category.value, status: draft ? 'draft' : status.value,
        tags: tags.value, summary: summary.value, body: body.value, change_note: note.value,
        client_id: CLIENT_ID, base_revision: S.editor ? S.editor.baseRevision : null
      };
    }

    function save() {
      if (!title.value.trim()) { title.focus(); return toast('Please give the protocol a title.', true); }
      var req = isNew ? api('POST', '/api/drafts', payload()) : api('PUT', iUrl(kind, pid), payload());
      req.then(function (res) {
        S.editor.dirty = false;
        toast(isNew ? 'Draft created.' : 'Saved (revision ' + res.meta.revision + ').');
        return refreshList().then(function () { go(hashOf(res.meta.kind, res.meta.id)); });
      }).catch(function (e) {
        if (e.status === 409 && e.data && e.data.current) return showConflict(e.message, e.data.current);
        fail(e);
      });
    }

    function showConflict(msg, current) {
      var box = $('conflict-box');
      clear(box);
      var theirs = current.meta;
      box.appendChild(el('div', { class: 'card' },
        el('div', { class: 'notice error' }, msg),
        el('p', null, 'Below: what would change if your version replaced theirs (green = yours, red = only in their version). Choose what to do:'),
        el('div', { class: 'toolbar' },
          el('button', { type: 'button', class: 'primary', onclick: function () {
            if (!confirmAsk('Replace ' + who(theirs.updated_by) + '’s revision ' + theirs.revision + ' with your version? Their version stays available in History.')) return;
            S.editor.baseRevision = theirs.revision;
            clear(box);
            save();
          } }, 'Save mine anyway (theirs stays in History)'),
          el('button', { type: 'button', onclick: function () {
            if (!confirmAsk('Discard your changes and load their version?')) return;
            S.editor.dirty = false;
            route();
          } }, 'Discard mine, load theirs')),
        diffView(diffLines(current.body, body.value))));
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

  function renderHistory(kind, pid) {
    Promise.all([loadItem(kind, pid), api('GET', iUrl(kind, pid, '/history'))]).then(function (res) {
      var cur = res[0], hist = res[1].history;
      var p = page();
      p.appendChild(el('a', { href: hashOf(kind, pid), class: 'small' }, '← Back to ' + (kind === 'draft' ? 'draft' : 'protocol')));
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
          el('td', null, who(h.updated_by)),
          el('td', null, h.change_note || el('span', { class: 'muted' }, '–')),
          el('td', { style: 'white-space:nowrap' },
            el('button', { class: 'link', onclick: function () { show(h.revision, tr, 'view'); } }, 'View'),
            isCur ? el('span', { class: 'badge' }, 'current') : [
              el('button', { class: 'link', onclick: function () { show(h.revision, tr, 'diff'); } }, 'Compare'),
              cur.can_edit ? el('button', { class: 'link', onclick: function () {
                if (!confirmAsk('Restore revision ' + h.revision + '? This saves it as a new revision; nothing is lost.')) return;
                api('POST', iUrl(kind, pid, '/history/' + h.revision + '/restore')).then(function () {
                  toast('Revision ' + h.revision + ' restored.');
                  return refreshList().then(function () { go(hashOf(kind, pid)); });
                }).catch(fail);
              } }, 'Restore') : null]));
        rows.push(tr);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      p.appendChild(el('div', { class: 'card' }, table));
      p.appendChild(detail);

      function show(rev, tr, mode) {
        rows.forEach(function (r) { r.classList.remove('sel'); });
        tr.classList.add('sel');
        api('GET', iUrl(kind, pid, '/history/' + rev)).then(function (snap) {
          clear(detail);
          var card = el('div', { class: 'card' });
          if (mode === 'diff') {
            card.appendChild(el('h2', { class: 'section' }, 'Changes from revision ' + rev + ' to the current revision ' + cur.meta.revision));
            var metaChanges = [];
            ['title', 'category', 'summary'].forEach(function (k) {
              if ((snap.meta[k] || '') !== (cur.meta[k] || '')) metaChanges.push(capital(k) + ': “' + (snap.meta[k] || '') + '” → “' + (cur.meta[k] || '') + '”');
            });
            if ((snap.meta.tags || []).join(',') !== (cur.meta.tags || []).join(',')) metaChanges.push('Tags: ' + (snap.meta.tags || []).join(', ') + ' → ' + (cur.meta.tags || []).join(', '));
            if (metaChanges.length) card.appendChild(el('ul', { class: 'small' }, metaChanges.map(function (c) { return el('li', null, c); })));
            card.appendChild(diffView(diffLines(snap.body, cur.body)));
          } else {
            card.appendChild(el('h2', { class: 'section' }, 'Revision ' + rev + ': ' + snap.meta.title));
            card.appendChild(el('div', { class: 'markdown', html: md(snap.body, kind, pid) }));
          }
          detail.appendChild(card);
          card.scrollIntoView({ behavior: 'smooth' });
        }).catch(fail);
      }
    }).catch(fail);
  }

  // ------------------------------------------------------------ shared files

  function fileKind(name) {
    var ext = (name.split('.').pop() || '').toLowerCase();
    if (/^(png|jpe?g|gif|webp)$/.test(ext)) return 'image';
    if (ext === 'pdf') return 'pdf';
    if (/^(xlsx?|xlsm|csv|tsv|ods)$/.test(ext)) return 'sheet';
    if (/^(docx?|odt|rtf|txt|md)$/.test(ext)) return 'doc';
    if (/^(pptx?|odp)$/.test(ext)) return 'slides';
    return 'other';
  }
  var KIND_LABEL = { image: 'Image', pdf: 'PDF', sheet: 'Spreadsheet', doc: 'Document', slides: 'Slides', other: 'File' };
  function fUrl(f, rest) { return '/api/files/' + encodeURIComponent(f.id) + (rest || ''); }

  function renderFiles() {
    S.current = null;
    renderSidebar();
    var p = page();
    var state = { q: '', category: '', files: [] };
    p.appendChild(el('h1', null, 'Shared files'));
    p.appendChild(el('p', { class: 'muted' }, 'Images, PDFs, spreadsheets and any other files the lab shares. Images, PDFs and text open in the browser; other files (Excel, Word, instrument data…) download and open in their usual program. ',
      reviewer() ? 'As a reviewer you see every file and can lock a file so nobody else can edit or delete it.'
        : 'You can change or delete files you uploaded unless a reviewer has locked them.',
      ' Files are saved in the lab’s Workspace folder on ', provBadge(S.app.storage), '.'));
    if (!hasWorkspace()) p.appendChild(el('div', { class: 'notice warn' }, S.app.workspace_error || 'The Workspace folder is not set up, so files cannot be uploaded.'));

    // upload
    var desc = el('input', { type: 'text', maxlength: '1000', placeholder: 'What is it? e.g. “Gel image, 12 Nov, lanes 1–6”' });
    var cat = el('input', { type: 'text', maxlength: '80', list: 'file-cats', placeholder: 'e.g. Gel images, Plate layouts, SOP scans' });
    var catList = el('datalist', { id: 'file-cats' });
    var input = el('input', { type: 'file', multiple: true, hidden: true, onchange: function () { upload(input.files); input.value = ''; } });
    function upload(files) {
      var list = Array.prototype.slice.call(files || []);
      if (!list.length) return;
      toast('Uploading ' + list.length + ' file' + (list.length > 1 ? 's' : '') + '…');
      list.reduce(function (chain, f) {
        return chain.then(function () {
          return api('POST', '/api/files', f, {
            'X-Filename': encodeURIComponent(f.name),
            'X-Description': encodeURIComponent(desc.value),
            'X-Category': encodeURIComponent(cat.value)
          });
        });
      }, Promise.resolve()).then(function () {
        toast('Upload finished – the file is now shared with the lab.');
        desc.value = '';
        return load();
      }).catch(fail);
    }
    if (hasWorkspace()) {
      var dz = el('div', { class: 'dropzone' }, 'Drop files here or ',
        el('button', { type: 'button', class: 'link', onclick: function () { input.click(); } }, 'choose files'),
        ' – any format, up to 200 MB each.', input);
      dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('over'); });
      dz.addEventListener('dragleave', function () { dz.classList.remove('over'); });
      dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('over'); upload(e.dataTransfer.files); });
      p.appendChild(el('div', { class: 'card' }, el('h2', { class: 'section' }, 'Share a file'),
        el('div', { class: 'edit-grid two' },
          el('label', { class: 'field' }, el('span', null, 'Description (optional)'), desc),
          el('label', { class: 'field' }, el('span', null, 'Category (optional)'), cat, catList)),
        dz));
    }

    // list
    var search = el('input', { type: 'search', placeholder: 'Search files by name, description or person…' });
    var catSel = el('select', { 'aria-label': 'Category' });
    var lockSel = el('select', { 'aria-label': 'Lock status' },
      el('option', { value: '' }, 'Locked and unlocked'), el('option', { value: 'locked' }, 'Locked only'), el('option', { value: 'unlocked' }, 'Unlocked only'));
    var listBox = el('div');
    p.appendChild(el('div', { class: 'card' },
      el('div', { class: 'filters', style: 'margin-bottom:12px' }, search, catSel, lockSel),
      listBox));
    var t;
    search.addEventListener('input', function () { clearTimeout(t); t = setTimeout(function () { state.q = search.value.trim(); load(); }, 250); });
    catSel.addEventListener('change', draw);
    lockSel.addEventListener('change', draw);

    function load() {
      return api('GET', '/api/files?q=' + encodeURIComponent(state.q)).then(function (r) { state.files = r.files; draw(); }).catch(fail);
    }

    function canChange(f) { return !f.locked && (reviewer() || sameName(f.uploaded_by, S.app.user)); }

    function draw() {
      var cats = [];
      state.files.forEach(function (f) { if (f.category && cats.indexOf(f.category) < 0) cats.push(f.category); });
      cats.sort();
      var keep = catSel.value;
      clear(catSel);
      catSel.appendChild(el('option', { value: '' }, 'All categories'));
      cats.forEach(function (c) { catSel.appendChild(el('option', { value: c }, c)); });
      catSel.value = cats.indexOf(keep) >= 0 ? keep : '';
      clear(catList);
      cats.forEach(function (c) { catList.appendChild(el('option', { value: c })); });

      var files = state.files.filter(function (f) {
        return (!catSel.value || f.category === catSel.value) &&
          (!lockSel.value || (lockSel.value === 'locked') === !!f.locked);
      });
      clear(listBox);
      if (!files.length) {
        listBox.appendChild(el('p', { class: 'empty' }, state.files.length ? 'No files match.' : 'No files shared yet.'));
        return;
      }
      var grid = el('div', { class: 'file-list' });
      files.forEach(function (f) {
        var kind = fileKind(f.name);
        var thumb = kind === 'image'
          ? el('img', { src: fUrl(f, '/content'), alt: '', loading: 'lazy' })
          : el('span', { class: 'ftype ftype-' + kind }, (f.name.split('.').pop() || '').toUpperCase().slice(0, 4));
        var actions = el('div', { class: 'file-actions' },
          el('a', { href: fUrl(f, '/content'), target: '_blank', rel: 'noopener' }, el('button', { type: 'button', tabindex: '-1' }, 'Open')),
          el('a', { href: fUrl(f, '/content?download=1') }, el('button', { type: 'button', tabindex: '-1' }, 'Download')));
        if (canChange(f)) {
          actions.appendChild(el('button', { onclick: function () {
            var d = window.prompt('Description of “' + f.name + '”:', f.description || '');
            if (d === null) return;
            var c = window.prompt('Category:', f.category || '');
            if (c === null) return;
            api('PUT', fUrl(f), { description: d, category: c }).then(load).catch(fail);
          } }, 'Edit details'));
          var rep = el('input', { type: 'file', hidden: true, onchange: function () {
            var nf = rep.files[0];
            if (!nf) return;
            if (!confirmAsk('Replace “' + f.name + '” with “' + nf.name + '”? The current version is kept under “Earlier versions”.')) return;
            api('POST', fUrl(f, '/replace'), nf, { 'X-Filename': encodeURIComponent(nf.name) })
              .then(function () { toast('New version uploaded.'); return load(); }).catch(fail);
          } });
          actions.appendChild(el('button', { onclick: function () { rep.click(); } }, 'Replace', rep));
          actions.appendChild(el('button', { class: 'danger', onclick: function () {
            if (!confirmAsk('Delete “' + f.name + '” for everyone? It is moved to the Workspace’s trash folder.')) return;
            api('DELETE', fUrl(f)).then(function () { toast('File deleted.'); return load(); }).catch(fail);
          } }, 'Delete'));
        }
        if (reviewer()) {
          actions.appendChild(f.locked
            ? el('button', { class: 'lock-btn on', title: 'Allow changes again', onclick: function () {
                api('POST', fUrl(f, '/unlock')).then(function () { toast('Unlocked – the uploader and reviewers can change it again.'); return load(); }).catch(fail);
              } }, '🔓 Unlock')
            : el('button', { class: 'lock-btn', title: 'Protect from editing and deletion', onclick: function () {
                if (!confirmAsk('Lock “' + f.name + '”? Nobody can edit, replace or delete it until a reviewer unlocks it.')) return;
                api('POST', fUrl(f, '/lock')).then(function () { toast('Locked.'); return load(); }).catch(fail);
              } }, '🔒 Lock'));
        }
        grid.appendChild(el('div', { class: 'file-row' + (f.locked ? ' locked' : '') },
          el('div', { class: 'file-thumb' }, thumb),
          el('div', { class: 'file-info' },
            el('div', { class: 'file-name' },
              el('a', { href: fUrl(f, '/content'), target: '_blank', rel: 'noopener' }, f.name),
              f.locked ? el('span', { class: 'badge locked', title: 'Locked by ' + whoFull(f.locked_by) + ' on ' + fmtDate(f.locked_at) }, '🔒 Locked') : null,
              f.category ? el('span', { class: 'badge cat' }, f.category) : null),
            f.description ? el('div', { class: 'small' }, f.description) : null,
            el('div', { class: 'small muted' }, KIND_LABEL[kind] + (f.size !== null ? ' · ' + fmtSize(f.size) : '') +
              ' · shared by ', el('span', { title: f.uploaded_by }, whoFull(f.uploaded_by)), ' on ' + fmtDate(f.uploaded) +
              (f.updated !== f.uploaded ? ' · last changed ' + fmtDate(f.updated) + ' by ' + who(f.updated_by) : '') +
              (f.locked ? ' · locked by ' + who(f.locked_by) : '')),
            f.versions && f.versions.length ? el('details', { class: 'small' },
              el('summary', null, 'Earlier versions (' + f.versions.length + ')'),
              el('ul', null, f.versions.map(function (v) {
                var stamp = v.slice(0, 16);
                var when = stamp.slice(0, 4) + '-' + stamp.slice(4, 6) + '-' + stamp.slice(6, 8) + ' ' + stamp.slice(9, 11) + ':' + stamp.slice(11, 13);
                return el('li', null, el('a', { href: fUrl(f, '/versions/' + encodeURIComponent(v) + '?download=1') }, v.slice(17)), ' – replaced ' + when + ' UTC');
              }))) : null,
            actions)));
      });
      listBox.appendChild(grid);
    }
    load();
  }

  // ------------------------------------------------------------------ people

  function renderPeople() {
    S.current = null;
    renderSidebar();
    var p = page();
    p.appendChild(el('a', { href: '#/settings', class: 'small' }, '← Settings'));
    p.appendChild(el('h1', null, 'People'));
    if (!reviewer()) { p.appendChild(el('p', { class: 'muted' }, 'Only reviewers can see this page.')); return; }
    p.appendChild(el('p', { class: 'muted' }, 'Everyone who has opened this library in ProtoShare, with the email address they entered.'));
    api('GET', '/api/people').then(function (r) {
      var drafts = {};
      S.list.forEach(function (x) { if (x.kind === 'draft') drafts[x.created_by] = (drafts[x.created_by] || 0) + 1; });
      var tb = el('tbody');
      r.people.sort(function (a, b) { return (a.name || '').localeCompare(b.name || ''); }).forEach(function (u) {
        tb.appendChild(el('tr', null,
          el('td', null, u.name || ''),
          el('td', null, el('a', { href: 'mailto:' + u.email }, u.email)),
          el('td', null, u.reviewer ? el('span', { class: 'badge cat' }, 'Reviewer') : 'Member',
            u.allowed ? null : el('span', { class: 'badge stage-changes_requested', title: 'Email domain not allowed' }, 'blocked')),
          el('td', null, String(drafts[u.email] || 0)),
          el('td', null, fmtDay(u.first_seen)),
          el('td', null, fmtDate(u.last_seen))));
      });
      p.appendChild(el('div', { class: 'card' }, el('table', { class: 'hist' },
        el('thead', null, el('tr', null, el('th', null, 'Name'), el('th', null, 'Email'), el('th', null, 'Role'),
          el('th', null, 'Drafts'), el('th', null, 'Joined'), el('th', null, 'Last active'))), tb)));
    }).catch(fail);
  }

  // ------------------------------------------------------------- top bar

  $('btn-new').addEventListener('click', function () { go('#/new'); });
  $('btn-files').addEventListener('click', function () { go('#/files'); });
  $('btn-settings').addEventListener('click', function () { go('#/settings'); });
  $('btn-quit').addEventListener('click', function () {
    if (S.editor && S.editor.dirty && !confirmAsk('You have unsaved changes. Quit anyway?')) return;
    if (!S.editor && !confirmAsk('Stop ProtoShare on this computer?')) return;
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
