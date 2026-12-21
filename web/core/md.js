/* Renders Perception's markdown reports as readable HTML, for the app and the Live view.
   Handles headings, lists, tables, code, quotes, "**Label:** value" lines (kept one per line),
   the <details>/<summary> wrappers Perception uses, and mermaid attack graphs (drawn as readable "from → to" steps). */
(function () {
'use strict';
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
function inline(s) { s = esc(s);
  return s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<i>$2</i>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>').replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<span class="muted">$1</span>'); }
function clean(src) { return (src || '').replace(/\r/g, '').split('\n').map(l => l.replace(/^(\s*>\s?)+/, '').replace(/<a id=[^>]*><\/a>/g, '').replace(/<\/?details[^>]*>/g, '')
  .replace(/<summary>\s*(?:<strong>)?(.*?)(?:<\/strong>)?\s*<\/summary>/g, '## $1').replace(/<br\s*\/?>/g, '; ')).join('\n'); }
// mermaid "graph" blocks -> a list of readable steps
function graph(lines) { const names = {}, edges = [];
  const node = t => { const m = t.trim().match(/^([A-Za-z0-9_]+)\s*(?:\[\(?"?(.*?)"?\)?\]|\(\(?"?(.*?)"?\)?\)|\{"?(.*?)"?\})?$/); if (!m) return t.trim(); const id = m[1], lbl = m[2] || m[3] || m[4]; if (lbl) names[id] = lbl; return id; };
  lines.forEach(l => { const m = l.match(/^\s*(.+?)\s*-{1,2}[->.]+(?:\|([^|]*)\|)?\s*(.+?)\s*;?$/); if (!m || /^(graph|flowchart)\b/.test(l.trim())) return;
    edges.push([node(m[1]), (m[2] || '').trim(), node(m[3])]); });
  if (!edges.length) return null;
  const n = id => esc(names[id] || id);
  return '<div class="flowg">' + edges.map(([a, e, b]) => `<div class="flow"><span class="nd">${n(a)}</span><span class="ed">${esc(e) || ''}<i>→</i></span><span class="nd">${n(b)}</span></div>`).join('') + '</div>'; }
function render(src) { const L = clean(src).split('\n'), out = []; let i = 0;
  while (i < L.length) { const l = L[i];
    if (/^```/.test(l)) { const lang = l.replace(/^```/, '').trim(); const b = []; i++; while (i < L.length && !/^```/.test(L[i])) b.push(L[i++]); i++;
      const g = /mermaid/i.test(lang) ? graph(b) : null; out.push(g ? (/^<h\d/.test(out[out.length - 1] || '') ? '' : '<div class="h-graph">Attack path</div>') + g : '<pre><code>' + esc(b.join('\n')) + '</code></pre>'); continue; }
    let m = l.match(/^(#{1,4})\s+(.*)$/); if (m) { const lv = Math.min(4, m[1].length + 1); out.push(`<h${lv}>${inline(m[2])}</h${lv}>`); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < L.length && /^\s*\|?\s*:?-{2,}/.test(L[i + 1])) { const row = r => r.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
      const h = row(l); i += 2; const rows = []; while (i < L.length && /^\s*\|/.test(L[i])) rows.push(row(L[i++]));
      out.push('<div class="tblw"><table><tr>' + h.map(c => `<th>${inline(c)}</th>`).join('') + '</tr>' + rows.map(r => '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</table></div>'); continue; }
    if (/^\s*([-*]|\d+\.)\s+/.test(l)) { const ord = /^\s*\d+\./.test(l), items = []; while (i < L.length && (/^\s*([-*]|\d+\.)\s+/.test(L[i]) || (/^\s{2,}\S/.test(L[i]) && items.length))) {
        if (/^\s*([-*]|\d+\.)\s+/.test(L[i])) items.push(L[i].replace(/^\s*([-*]|\d+\.)\s+/, '')); else items[items.length - 1] += ' ' + L[i].trim(); i++; }
      out.push(`<${ord ? 'ol' : 'ul'}>` + items.map(x => `<li>${inline(x)}</li>`).join('') + `</${ord ? 'ol' : 'ul'}>`); continue; }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) { out.push('<hr>'); i++; continue; }
    if (!l.trim()) { i++; continue; }
    const p = []; while (i < L.length && L[i].trim() && !/^(#{1,4}\s|```|\s*([-*]|\d+\.)\s|\s*\|)/.test(L[i])) p.push(L[i++]);
    // "**Label:** value" lines stay one per line, as a small definition list
    if (p.length > 1 && p.every(x => /^\*\*[^*]+:?\*\*:?\s*/.test(x.trim()))) out.push('<dl class="kv">' + p.map(x => { const mm = x.trim().match(/^\*\*([^*]+?):?\*\*:?\s*(.*)$/); return `<dt>${inline(mm[1])}</dt><dd>${inline(mm[2])}</dd>`; }).join('') + '</dl>');
    else out.push('<p>' + inline(p.join(' ')) + '</p>'); }
  return out.join('\n'); }
window.MD = { render, inline, esc };
})();
