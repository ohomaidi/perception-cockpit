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

/* ---------- highlighting: asset names (light blue), crown jewels (crown), critical steps (red !) ---------- */
let CAT = null;
function assets() { if (!CAT) CAT = fetch('/api/app/assets').then(r => r.json()).catch(() => ({ assets: [] })); return CAT; }
const KINDS = { device: 'Endpoint', identity: 'Identity', workload: 'Workload', ip: 'IP address' };
const reEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const URGENT = /\b(immediately|urgent(ly)?|critical(ly)?|as soon as possible|asap|without delay|right away|before (any|further|anything)|first priority|top priority)\b/i;
function matcher(cat) { if (cat._re) return cat._re; const by = {};
  (cat.assets || []).forEach(a => { by[a.n.toLowerCase()] = a; });
  const names = Object.keys(by).sort((a, b) => b.length - a.length).slice(0, 2500).map(reEsc);
  const parts = ['([\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+)', '(\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b)'];
  if (names.length) parts.push('(?<![\\w.@-])(' + names.join('|') + ')(?![\\w-])');
  cat._re = { re: new RegExp(parts.join('|'), 'gi'), by }; return cat._re; }
function mark(root, cat) { if (!root || !cat) return; const { re, by } = matcher(cat);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => n.nodeValue.trim() && !n.parentElement.closest('.asset,script,style,select,option,textarea,.no-mark') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT });
  const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(n => { const t = n.nodeValue; re.lastIndex = 0; if (!re.test(t)) return; re.lastIndex = 0; const frag = document.createDocumentFragment(); let last = 0, m;
    while ((m = re.exec(t))) { const txt = m[0], a = by[txt.toLowerCase()], kind = a ? a.t : m[1] ? 'identity' : m[2] ? 'ip' : 'workload', crown = a && a.crown;
      frag.appendChild(document.createTextNode(t.slice(last, m.index)));
      const sp = document.createElement('span'); sp.className = 'asset a-' + kind + (crown ? ' crown' : ''); sp.title = (crown ? 'Crown jewel · ' : '') + (KINDS[kind] || 'Asset') + (a && a.level != null ? ' · criticality level ' + a.level : '');
      sp.textContent = (crown ? '👑 ' : '') + txt; frag.appendChild(sp); last = m.index + txt.length; }
    frag.appendChild(document.createTextNode(t.slice(last))); n.parentNode.replaceChild(frag, n); }); }
// in an agent's full report, list items, paragraphs and table rows that the agent marks urgent get a red !
function markCritical(root) { if (!root) return; root.querySelectorAll('li, p, tr').forEach(el => { if (el.classList.contains('crit') || el.querySelector('li, p, tr')) return;
  if (URGENT.test(el.textContent)) { el.classList.add('crit'); const b = document.createElement('span'); b.className = 'bang'; b.textContent = '!'; b.title = 'Critical: the agent marked this as urgent';
    (el.tagName === 'TR' ? el.firstElementChild || el : el).prepend(b); } }); }
function decorate(root) { return assets().then(c => { mark(root, c); return c; }); }
window.MD = { render, inline, esc, assets, mark, markCritical, decorate };
})();
