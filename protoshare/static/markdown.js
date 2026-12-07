/* Minimal, safe Markdown renderer (no dependencies).
 * Supports headings, paragraphs, bold/italic/strike, inline code, fenced code,
 * links, images, ordered/unordered/nested lists, task checkboxes, tables,
 * blockquotes and horizontal rules.  All text is HTML-escaped; only http(s),
 * mailto, #anchors and "attachments/<file>" links are allowed. */
(function (global) {
  'use strict';

  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function unesc(s) {
    return s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'").replace(/&amp;/g, '&');
  }

  function safeUrl(url, opts) {
    url = url.trim();
    if (/^(https?:|mailto:)/i.test(url)) return url;
    if (/^#/.test(url)) return url;
    var m = url.match(/^(?:\.\/)?attachments\/(.+)$/i);
    if (m && opts.attachmentUrl) {
      var name;
      try { name = decodeURIComponent(m[1]); } catch (e) { name = m[1]; }
      return opts.attachmentUrl(name);
    }
    return null;
  }

  function inline(src, opts) {
    var codes = [];
    src = src.replace(/`([^`]+)`/g, function (_, c) {
      codes.push('<code>' + esc(c) + '</code>');
      return '\u0000' + (codes.length - 1) + '\u0000';
    });
    var s = esc(src);
    s = s.replace(/!\[([^\]]*)\]\(<?([^)\s>]+)>?\)/g, function (m, alt, url) {
      var u = safeUrl(unesc(url), opts);
      return u ? '<img src="' + esc(u) + '" alt="' + alt + '" loading="lazy">' : m;
    });
    s = s.replace(/\[([^\]]+)\]\(<?([^)\s>]+)>?\)/g, function (m, text, url) {
      var u = safeUrl(unesc(url), opts);
      if (!u) return m;
      var ext = /^https?:|^mailto:|^\/api\//i.test(u) ? ' target="_blank" rel="noopener noreferrer"' : '';
      return '<a href="' + esc(u) + '"' + ext + '>' + text + '</a>';
    });
    s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, function (_, pre, url) {
      return pre + '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + url + '</a>';
    });
    s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?=[^\w]|$)/g, '$1<strong>$2</strong>');
    s = s.replace(/\*(?=\S)([^*]*?\S)\*/g, '<em>$1</em>');
    s = s.replace(/(^|[^\w])_(?=\S)([^_]*?\S)_(?=[^\w]|$)/g, '$1<em>$2</em>');
    s = s.replace(/~~(?=\S)([\s\S]*?\S)~~/g, '<del>$1</del>');
    s = s.replace(/\u0000(\d+)\u0000/g, function (_, i) { return codes[+i]; });
    return s;
  }

  var LIST_RE = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  var FENCE_RE = /^\s*(```|~~~)/;
  var HEADING_RE = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
  var HR_RE = /^\s*([-*_])(\s*\1){2,}\s*$/;
  var TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

  function isTableStart(line, next) {
    return line.indexOf('|') >= 0 && next !== undefined && TABLE_SEP_RE.test(next);
  }
  function isBlockStart(line, next) {
    return FENCE_RE.test(line) || HEADING_RE.test(line) || HR_RE.test(line) ||
      /^\s*>/.test(line) || LIST_RE.test(line) || isTableStart(line, next);
  }
  function splitRow(l) {
    l = l.trim();
    if (l.charAt(0) === '|') l = l.slice(1);
    if (l.charAt(l.length - 1) === '|') l = l.slice(0, -1);
    return l.split('|').map(function (c) { return c.trim(); });
  }

  function parseList(lines, i, opts) {
    var first = lines[i].match(LIST_RE);
    var indent = first[1].length;
    var ordered = /\d/.test(first[2]);
    var items = [];
    while (i < lines.length) {
      var m = lines[i].match(LIST_RE);
      if (m && m[1].length === indent && /\d/.test(m[2]) === ordered) {
        items.push({ text: [m[3]], children: [] });
        i++;
      } else if (m && m[1].length > indent && items.length) {
        var r = parseList(lines, i, opts);
        items[items.length - 1].children.push(r.html);
        i = r.next;
      } else if (!m && items.length && /^\s+\S/.test(lines[i])) {
        items[items.length - 1].text.push(lines[i].trim());
        i++;
      } else if (/^\s*$/.test(lines[i]) && i + 1 < lines.length) {
        var n = lines[i + 1].match(LIST_RE);
        if (n && (n[1].length > indent || (n[1].length === indent && /\d/.test(n[2]) === ordered))) {
          i++;
        } else break;
      } else break;
    }
    var start = ordered ? parseInt(first[2], 10) : 1;
    var tag = ordered ? 'ol' : 'ul';
    var html = '<' + tag + (ordered && start !== 1 ? ' start="' + start + '"' : '') + '>';
    items.forEach(function (it) {
      var text = it.text.join('\n');
      var task = text.match(/^\[( |x|X)\]\s+([\s\S]*)$/);
      var cls = '';
      if (task) {
        cls = ' class="task-item"';
        text = '<label><input type="checkbox" class="task"' + (task[1] !== ' ' ? ' checked' : '') +
          '> <span>' + task[2].split('\n').map(function (t) { return inline(t, opts); }).join('<br>') + '</span></label>';
      } else {
        text = text.split('\n').map(function (t) { return inline(t, opts); }).join('<br>');
      }
      html += '<li' + cls + '>' + text + it.children.join('') + '</li>';
    });
    return { html: html + '</' + tag + '>', next: i };
  }

  function render(src, opts) {
    opts = opts || {};
    var lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
    var out = [];
    var i = 0, m;
    while (i < lines.length) {
      var line = lines[i];
      if (/^\s*$/.test(line)) { i++; continue; }

      if ((m = line.match(FENCE_RE))) {
        var fence = m[1], buf = [];
        i++;
        while (i < lines.length && lines[i].trim().indexOf(fence) !== 0) { buf.push(lines[i]); i++; }
        i++;
        out.push('<pre><code>' + esc(buf.join('\n')) + '</code></pre>');
        continue;
      }
      if ((m = line.match(HEADING_RE))) {
        var lvl = m[1].length;
        out.push('<h' + lvl + '>' + inline(m[2], opts) + '</h' + lvl + '>');
        i++;
        continue;
      }
      if (HR_RE.test(line)) { out.push('<hr>'); i++; continue; }
      if (/^\s*>/.test(line)) {
        var q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { q.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
        out.push('<blockquote>' + render(q.join('\n'), opts) + '</blockquote>');
        continue;
      }
      if (isTableStart(line, lines[i + 1])) {
        var head = splitRow(line);
        var aligns = splitRow(lines[i + 1]).map(function (c) {
          return /^:-+:$/.test(c) ? 'center' : /-:$/.test(c) ? 'right' : '';
        });
        i += 2;
        var t = '<div class="table-wrap"><table><thead><tr>';
        head.forEach(function (c, k) {
          t += '<th' + (aligns[k] ? ' style="text-align:' + aligns[k] + '"' : '') + '>' + inline(c, opts) + '</th>';
        });
        t += '</tr></thead><tbody>';
        while (i < lines.length && lines[i].indexOf('|') >= 0 && !/^\s*$/.test(lines[i])) {
          var cells = splitRow(lines[i]);
          t += '<tr>';
          for (var k = 0; k < head.length; k++) {
            t += '<td' + (aligns[k] ? ' style="text-align:' + aligns[k] + '"' : '') + '>' + inline(cells[k] || '', opts) + '</td>';
          }
          t += '</tr>';
          i++;
        }
        out.push(t + '</tbody></table></div>');
        continue;
      }
      if (LIST_RE.test(line)) {
        var r = parseList(lines, i, opts);
        out.push(r.html);
        i = r.next;
        continue;
      }
      var para = [line];
      i++;
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !isBlockStart(lines[i], lines[i + 1])) {
        para.push(lines[i]);
        i++;
      }
      out.push('<p>' + para.map(function (l) { return inline(l.trim(), opts); }).join('<br>') + '</p>');
    }
    return out.join('\n');
  }

  global.ProtoMarkdown = { render: render, escape: esc };
})(window);
