'use strict';
const el = id => document.getElementById(id);
const state = {file:null, total:0, page:1, cache:new Map(), comparing:true, importSeq:0, zoom:100, mode:'compare', drawerOpen:false, drawerTab:'pages', pageFilter:'all', meta:{toc:[]}, docKey:null, db:null, persistTimer:0, thumbStart:1, starred:new Set(), aiConfig:null, aiModels:[], aiModelsBaseUrl:''};
const limit = 60 * 1024 * 1024;
const current = () => state.cache.get(state.page);

function openStore() {
  return new Promise(resolve => {
    if (!('indexedDB' in window)) return resolve(null);
    const request = indexedDB.open('PDFSlideTutor', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('documents', {keyPath:'key'});
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => resolve(null);
  });
}
function dbGet(key) {
  return new Promise(resolve => {
    if (!state.db) return resolve(null);
    const request = state.db.transaction('documents').objectStore('documents').get(key);
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => resolve(null);
  });
}
function dbPut(value) {
  return new Promise(resolve => {
    if (!state.db) return resolve(false);
    const request = state.db.transaction('documents','readwrite').objectStore('documents').put(value);
    request.onsuccess = () => resolve(true);
    request.onerror = () => resolve(false);
  });
}
function dbDelete(key) {
  return new Promise(resolve => {
    if (!state.db) return resolve(false);
    const request = state.db.transaction('documents','readwrite').objectStore('documents').delete(key);
    request.onsuccess = () => resolve(true);
    request.onerror = () => resolve(false);
  });
}
function buildDocSnapshot() {
  if (!state.docKey) return null;
  const pages = [...state.cache].filter(([,entry]) => entry.messages?.length || entry.userNote || entry.starred || [...(entry.translations || new Map())].some(([,v]) => v?.result)).map(([page,entry]) => ({
    page, messages:entry.messages || [], userNote:entry.userNote || '', starred:Boolean(entry.starred),
    translations:[...(entry.translations || new Map())].filter(([,value]) => value?.result).map(([lang,value]) => [lang,value.result]),
  }));
  return {key:state.docKey, name:state.file?.name || 'PDF', total:state.total, page:state.page, pages, updatedAt:Date.now(), toc:state.meta.toc || []};
}
async function persistNow() {
  clearTimeout(state.persistTimer);
  state.persistTimer = 0;
  const snapshot = buildDocSnapshot();
  if (!snapshot) return;
  const existing = await dbGet(snapshot.key) || {};
  const record = {...existing, ...snapshot, name:state.file?.name || existing.name || 'PDF'};
  await Promise.all([
    dbPut(record),
    fetch('/api/progress', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(record)}).catch(() => {}),
  ]);
  refreshProgress();
}
function schedulePersist() {
  clearTimeout(state.persistTimer);
  if (!state.docKey) return;
  state.persistTimer = setTimeout(() => { persistNow(); }, 250);
}
function flushPendingPersist() {
  if (!state.persistTimer || !state.docKey) return;
  clearTimeout(state.persistTimer);
  state.persistTimer = 0;
  const snapshot = buildDocSnapshot();
  if (!snapshot) return;
  dbPut(snapshot);
  fetch('/api/progress', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(snapshot), keepalive:true}).catch(() => {});
}
window.addEventListener('pagehide', flushPendingPersist);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') flushPendingPersist(); });
async function restoreDocument(key) {
  const [localSaved, diskRes] = await Promise.all([
    dbGet(key),
    fetch(`/api/progress?${new URLSearchParams({key})}`).then(r => r.ok ? r.json() : null).catch(() => null),
  ]);
  const diskSaved = diskRes?.doc || null;
  const saved = (!localSaved && !diskSaved) ? null :
    (!localSaved) ? diskSaved :
    (!diskSaved) ? localSaved :
    ((diskSaved.updatedAt || 0) >= (localSaved.updatedAt || 0) ? diskSaved : localSaved);
  if (!saved) return;
  state.page = Math.min(saved.page || 1, state.total);
  state.cache.clear(); state.starred.clear();
  for (const item of saved.pages || []) {
    const translations = new Map((item.translations || []).map(([lang, value]) => [lang, value?.result ? value : {result: value}]));
    const messages = item.messages || [];
    const notes = messages.find(message => message.role === 'assistant')?.content || '';
    const entry = {translations, messages, notes, userNote:item.userNote || '', starred:Boolean(item.starred)};
    if (entry.starred) state.starred.add(item.page);
    state.cache.set(item.page, entry);
  }
  state.meta.toc = saved.toc || state.meta.toc || [];
  renderToc(); renderThumbs(); refreshProgress();
}
async function fingerprint(file) {
  const bytes = await file.arrayBuffer();
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(hash)].map(value=>value.toString(16).padStart(2,'0')).join('');
}


function failure(message) {
  el('error-text').textContent = message;
  el('error').hidden = false;
}
el('error').onclick = () => { el('error').hidden = true; };

async function api(action, file, args = {}) {
  let response;
  try {
    response = await fetch(`/api/${action}?${new URLSearchParams(args)}`, {
      method:'POST', headers:{'Content-Type':'application/pdf'}, body:file
    });
  } catch {
    throw new Error('无法连接本机程序，请检查启动窗口是否仍开着。');
  }
  const value = await response.json().catch(() => null);
  if (!response.ok || !value) throw new Error(value?.error || `本机服务返回异常（HTTP ${response.status}）。`);
  return value;
}

function makeNode(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderMath(source, displayMode) {
  const katex = window.katex;
  if (!katex) return makeNode('code', source);
  const host = makeNode('span');
  try {
    katex.render(source, host, {displayMode, throwOnError:false, strict:'ignore', trust:false, output:'htmlAndMathml'});
  } catch {
    host.textContent = source;
  }
  host.className = displayMode ? 'math-display' : 'math-inline';
  return host;
}

function notesMarkup(target, text) {
  const fragment = document.createDocumentFragment();
  const normalized = String(text).replace(/\\\[([\s\S]*?)\\\]/g, (_, body) => `$$${body.replace(/\n\s*\n+/g,'\n').trim()}$$`);
  const lines = normalized.replace(/\r/g, '').split('\n');
  let paragraph = [], list = null, code = null, answer = null, inAnswer = false;
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = makeNode('p'); appendInline(p, paragraph.join(' ')); (inAnswer && answer ? answer : fragment).append(p); paragraph = [];
  };
  const closeList = () => { list = null; };
  const renderTable = rows => {
    const table = makeNode('table'), body = makeNode('tbody');
    rows.forEach((row, index) => {
      if (/^\s*\|?\s*:?-{3,}/.test(row)) return;
      const tr = makeNode('tr');
      row.replace(/^\|/,'').replace(/\|$/,'').split('|').forEach(cell => {
        const td = makeNode(index === 0 ? 'th' : 'td'); appendInline(td, cell.trim()); tr.append(td);
      });
      body.append(tr);
    });
    table.append(body); (inAnswer && answer ? answer : fragment).append(table);
  };
  const appendInline = (node, value) => {
    const pattern = /(\$\$[\s\S]+?\$\$|\$(?!\$)[^$\n]+?\$|\\\[([\s\S]*?)\\\]|\\\([\s\S]+?\\\)|`[^`]+`|\*\*(?:[^*]|\*(?!\*))+?\*\*|\*[^*]+\*)/g;
    let last = 0, match;
    while ((match = pattern.exec(value))) {
      if (match.index > last) node.append(document.createTextNode(value.slice(last, match.index)));
      const token = match[0];
      if (token.startsWith('\\[') || token.startsWith('$$')) {
        const math = token.startsWith('$$') ? token.slice(2,-2) : token.slice(2,-2);
        const wrapper = makeNode('div'); wrapper.className = 'math-display'; wrapper.append(renderMath(math.trim(), true)); node.append(wrapper);
      } else if (token.startsWith('\\(') || token.startsWith('$')) {
        node.append(renderMath(token.startsWith('$') ? token.replace(/^\$|\$$/g,'') : token.slice(2,-2), false));
      } else if (token.startsWith('`')) node.append(makeNode('code', token.slice(1,-1)));
      else if (token.startsWith('**')) {
        const strong = makeNode('strong');
        appendInline(strong, token.slice(2, -2));
        node.append(strong);
      } else {
        const em = makeNode('em');
        appendInline(em, token.slice(1, -1));
        node.append(em);
      }
      last = pattern.lastIndex;
    }
    if (last < value.length) node.append(document.createTextNode(value.slice(last)));
  };
  const closeCode = () => {
    if (!code) return;
    const codeText = code.text;
    const pre = makeNode('pre'), copy = makeNode('button','复制'); copy.type='button'; copy.className='copy-code';
    copy.onclick = async () => { await navigator.clipboard?.writeText(codeText); copy.textContent='已复制'; setTimeout(()=>copy.textContent='复制',1200); };
    pre.append(copy, makeNode('code',codeText)); (inAnswer && answer ? answer : fragment).append(pre); code = null;
  };
  for (let i=0;i<lines.length;i++) {
    const raw=lines[i], trimmed=raw.trim();
    if (code) { if (/^```/.test(trimmed)) closeCode(); else code.text += (code.text ? '\n' : '') + raw; continue; }
    const fence=trimmed.match(/^```(.*)$/);
    if (fence) { flushParagraph(); closeList(); code={text:''}; continue; }
    if (/^#{1,6}\s+参考答案\s*$/.test(trimmed)) {
      flushParagraph(); closeList(); inAnswer=true; answer=makeNode('div'); answer.className='answer-content'; answer.hidden=true;
      const btn=makeNode('button','显示参考答案'); btn.type='button'; btn.className='answer-toggle'; btn.setAttribute('aria-expanded','false');
      btn.onclick=()=>{answer.hidden=!answer.hidden;btn.textContent=answer.hidden?'显示参考答案':'收起参考答案';btn.setAttribute('aria-expanded',String(!answer.hidden));}; fragment.append(btn,answer); continue;
    }
    if (!trimmed) { flushParagraph(); closeList(); continue; }
    if (/^\|.*\|$/.test(trimmed) && lines[i+1]?.trim().startsWith('|')) {
      flushParagraph(); closeList(); const rows=[trimmed]; while(i+1<lines.length && /^\s*\|.*\|\s*$/.test(lines[i+1])) rows.push(lines[++i].trim()); renderTable(rows); continue;
    }
    const heading=trimmed.match(/^(#{1,6})\s+(.+)/);
    const bullet=trimmed.match(/^\s*([-*+] |\d+\. )(.*)$/);
    const quote=trimmed.match(/^>\s?(.*)$/);
    if (heading) { flushParagraph(); closeList(); const h=makeNode(heading[1].length<=2?'h3':'h4'); appendInline(h,heading[2]); (inAnswer&&answer?answer:fragment).append(h); continue; }
    if (bullet) { flushParagraph(); const ordered=/^\d/.test(bullet[1]); const tag=ordered?'OL':'UL'; if(!list||list.tagName!==tag){list=makeNode(tag.toLowerCase());(inAnswer&&answer?answer:fragment).append(list);} const li=makeNode('li');appendInline(li,bullet[2]);list.append(li);continue; }
    if (quote) { flushParagraph(); closeList(); const q=makeNode('blockquote');appendInline(q,quote[1]);(inAnswer&&answer?answer:fragment).append(q);continue; }
    paragraph.push(trimmed);
  }
  flushParagraph(); closeCode(); target.replaceChildren(fragment);
}


let overlayObserver;
const displayed = new WeakMap();
function drawSlide(target, data, alt) {
  if (displayed.get(target.firstElementChild) === data) return;
  const slide = makeNode('div'); slide.className = 'slide'; slide.setAttribute('aria-label', alt);
  displayed.set(slide, data);
  const img = makeNode('img'); img.alt = alt; img.src = data.image; slide.append(img);
  if (target === el('translated')) {
    overlayObserver?.disconnect();
    const overlay = makeNode('div'); overlay.className = 'overlay';
    const labels = data.regions.map(r => {
      const node = makeNode('span'); const content = makeNode('b', r.translated);
      node.style.color = r.color; node.style.fontWeight = r.bold ? '700' : '400';
      node.style.transform = `translate(-50%, -50%) rotate(${r.angle}deg)`;
      node.title = r.text ? `${r.translated}\\n\\n原文：${r.text}` : r.translated;
      node.dataset.original = r.text || '';
      node.addEventListener('pointerenter', () => {
        if (!node.dataset.original) return;
        const peek=el('hover-original'); peek.replaceChildren(makeNode('strong','原文透视'),makeNode('span',node.dataset.original)); peek.hidden=false;
      });
      node.addEventListener('pointerleave', () => { el('hover-original').hidden=true; });
      node.append(content); overlay.append(node); return {r,node,content};
    });
    slide.append(overlay);
    overlayObserver = new ResizeObserver(() => {
      const W = slide.clientWidth, H = slide.clientHeight;
      if (!W || !H) return;
      for (const {r,node,content} of labels) {
        const a = Math.abs(Math.sin(r.angle * Math.PI / 180));
        const c = Math.abs(Math.cos(r.angle * Math.PI / 180));
        const boxW = r.w * W, boxH = r.h * H;
        const height = r.multiline
          ? Math.max(1, boxH)
          : Math.max(1, Math.min(Math.max(boxW,boxH), Math.max(r.ocr ? boxH : 0, r.size * W * 1.35)));
        const width = r.multiline
          ? Math.max(1, boxW)
          : Math.max(1, c >= a ? (boxW - a*height)/Math.max(c,.1) : (boxH - c*height)/Math.max(a,.1));
        Object.assign(node.style, {left:`${(r.x+r.w/2)*100}%`, top:`${(r.y+r.h/2)*100}%`, width:`${width}px`, height:`${height}px`});
        let size = Math.max(1, Math.min(r.size*W, height/1.08));
        node.style.fontSize = `${size}px`;
        while (size > 1 && (content.offsetHeight > height + .5 || content.scrollWidth > width + 1)) {
          size = Math.max(1, size * .9); node.style.fontSize = `${size}px`;
        }
      }
    });
    overlayObserver.observe(slide);
  }
  target.replaceChildren(slide);
}

function placeholder(target, text) {
  const p = makeNode('div', text); p.className = 'placeholder'; target.replaceChildren(p);
}

const viewers = [el('source'), el('translated')];
function zoom(value, viewer, x, y) {
  const next = Math.min(250, Math.max(75, value));
  const slide = viewer?.querySelector('.slide');
  const before = slide?.getBoundingClientRect();
  state.zoom = next;
  el('grid').style.setProperty('--zoom', `${state.zoom}%`);
  el('zoom-value').textContent = `${state.zoom}%`;
  el('zoom-out').disabled = state.zoom === 75;
  el('zoom-in').disabled = state.zoom === 250;
  if (before?.width && before.height) {
    const after = slide.getBoundingClientRect();
    const u = Math.max(0, Math.min(1, (x - before.left) / before.width));
    const v = Math.max(0, Math.min(1, (y - before.top) / before.height));
    viewer.scrollBy(after.left + u * after.width - x, after.top + v * after.height - y);
  }
}
el('zoom-out').onclick = () => zoom(state.zoom - 25);
el('zoom-in').onclick = () => zoom(state.zoom + 25);
el('zoom-value').onclick = () => zoom(100);
for (const [index, from] of viewers.entries()) {
  let drag;
  from.addEventListener('wheel', event => {
    if (!event.deltaY || !from.querySelector('.slide')) return;
    event.preventDefault();
    const next = state.zoom - Math.sign(event.deltaY) * 25;
    if (next >= 75 && next <= 250) zoom(next, from, event.clientX, event.clientY);
  }, {passive:false});
  from.addEventListener('pointerdown', event => {
    if (event.button !== 0 || event.pointerType !== 'mouse' || !event.target.closest('.slide')) return;
    if (from.scrollWidth <= from.clientWidth && from.scrollHeight <= from.clientHeight) return;
    event.preventDefault();
    from.focus({preventScroll:true});
    drag = {id:event.pointerId, x:event.clientX, y:event.clientY, left:from.scrollLeft, top:from.scrollTop};
    from.setPointerCapture(drag.id);
    from.classList.add('panning');
  });
  from.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    from.scrollTo(drag.left + drag.x - event.clientX, drag.top + drag.y - event.clientY);
  });
  const stop = event => {
    if (drag?.id !== event.pointerId) return;
    drag = undefined;
    from.classList.remove('panning');
  };
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) from.addEventListener(type, stop);
  from.addEventListener('scroll', () => {
    const to = viewers[1-index];
    if (!state.comparing || !from.querySelector('.slide') || !to.querySelector('.slide')) return;
    if (Math.abs(to.scrollLeft - from.scrollLeft) > 1) to.scrollLeft = from.scrollLeft;
    if (Math.abs(to.scrollTop - from.scrollTop) > 1) to.scrollTop = from.scrollTop;
  }, {passive:true});
}

async function loadThumbnails(start = 1) {
  if (!state.file || !state.total) return;
  start=Math.max(1,Math.min(state.total,start)); state.thumbStart=start;
  const result=await api('thumbnails',state.file,{start,count:24});
  const target=el('thumbs'); target.replaceChildren();
  for(const item of result.items){
    const card=makeNode('button');card.type='button';card.className='thumb-item';card.dataset.page=String(item.page);
    card.setAttribute('aria-current',String(item.page===state.page?'page':'false'));
    const img=makeNode('img');img.src=item.image;img.alt=`第 ${item.page} 页缩略图`;
    const title=makeNode('span',`第 ${item.page} 页`);const entry=state.cache.get(item.page);
    if(entry?.starred||entry?.messages?.length||entry?.userNote){const flags=makeNode('span',`${entry.starred?'⭐':''}${entry.messages?.length?' ✓':''}${entry.userNote?' ✎':''}`);flags.className='thumb-flags';card.append(flags);}
    card.append(img,title);card.onclick=()=>go(item.page);target.append(card);
  }
}
function renderThumbs(){
  if(!state.file||el('drawer-panel-pages').hidden)return;
  const target=el('thumbs');
  for(const card of target.querySelectorAll('.thumb-item')){
    const p=Number(card.dataset.page),entry=state.cache.get(p);
    card.setAttribute('aria-current',String(p===state.page?'page':'false'));
    const flags=card.querySelector('.thumb-flags');
    const value=`${entry?.starred?'⭐':''}${entry?.messages?.length?' ✓':''}${entry?.userNote?' ✎':''}`;
    if(value){if(flags)flags.textContent=value;else{const mark=makeNode('span',value);mark.className='thumb-flags';card.append(mark);}}
    else flags?.remove();
    card.hidden=state.pageFilter==='starred'?!entry?.starred:state.pageFilter==='explained'?!entry?.messages?.length:state.pageFilter==='noted'?!entry?.userNote:false;
  }
}
function renderToc(){
  const target=el('toc-list');target.replaceChildren();
  if(!state.meta.toc?.length){placeholder(target,'此 PDF 没有內建書籤目錄。');return;}
  for(const item of state.meta.toc){const button=makeNode('button');button.type='button';button.className='toc-item';button.dataset.level=String(item.level);button.append(makeNode('span',item.title),makeNode('small',`第 ${item.page} 页`));button.onclick=()=>go(item.page);target.append(button);}
}
function refreshProgress(){
  if(!state.total)return;
  const learned=[...state.cache.values()].filter(item=>item.messages?.length||item.userNote).length;
  el('progress-pill').hidden=false;el('progress-pill').textContent=`已学习 ${learned}/${state.total} 页 · ${state.starred.size} 个重点`;
}
function setDrawerTab(tab){
  state.drawerTab=tab;
  for(const button of document.querySelectorAll('[data-drawer-tab]'))button.setAttribute('aria-selected',String(button.dataset.drawerTab===tab));
  for(const name of ['pages','toc','search'])el(`drawer-panel-${name}`).hidden=name!==tab;
  if(tab==='pages')loadThumbnails(state.thumbStart).catch(e=>failure(e.message));
}
function toggleDrawer(tab=state.drawerTab){
  state.drawerOpen=!state.drawerOpen;el('drawer').hidden=!state.drawerOpen;el('drawer-toggle').setAttribute('aria-expanded',String(state.drawerOpen));
  if(state.drawerOpen){setDrawerTab(tab);}
}
async function searchDocument(query){
  if(!query.trim())return;
  el('search-btn').disabled=true;el('search-results').replaceChildren(makeNode('p','正在搜索文字层…'));
  try{const result=await api('search',state.file,{q:query});const target=el('search-results');target.replaceChildren();
    if(!result.matches.length){target.append(makeNode('p','没有找到匹配内容。'));return;}
    for(const item of result.matches){const button=makeNode('button');button.type='button';button.className='search-result';button.append(makeNode('span',item.snippet),makeNode('small',`第 ${item.page} 页 · ${item.count} 处匹配`));button.onclick=()=>go(item.page);target.append(button);}
  }catch(error){failure(error.message);}finally{el('search-btn').disabled=false;}
}

let splitDrag=null;
for(const id of ['split-1','split-2']){
  const splitter=el(id);
  splitter.addEventListener('pointerdown',event=>{event.preventDefault();splitDrag={id,eventId:event.pointerId,startX:event.clientX,grid:el('grid'),source:parseFloat(getComputedStyle(el('grid')).getPropertyValue('--source-fr'))||1,translation:parseFloat(getComputedStyle(el('grid')).getPropertyValue('--translation-fr'))||1,lecture:parseFloat(getComputedStyle(el('grid')).getPropertyValue('--lecture-width'))||340};splitter.setPointerCapture(event.pointerId);});
  splitter.addEventListener('pointermove',event=>{if(!splitDrag||event.pointerId!==splitDrag.eventId)return;const width=splitDrag.grid.clientWidth,delta=event.clientX-splitDrag.startX;if(id==='split-1'){const ratio=Math.max(.55,Math.min(1.7,splitDrag.source+delta/width));splitDrag.grid.style.setProperty('--source-fr',`${ratio}fr`);splitDrag.grid.style.setProperty('--translation-fr',`${Math.max(.55,Math.min(1.7,splitDrag.translation-delta/width))}fr`);}else{const size=Math.max(280,Math.min(580,splitDrag.lecture-delta));splitDrag.grid.style.setProperty('--lecture-width',`${size}px`);}});
  splitter.addEventListener('pointerup',event=>{if(!splitDrag||event.pointerId!==splitDrag.eventId)return;localStorage.setItem('readerColumns',JSON.stringify({source:splitDrag.grid.style.getPropertyValue('--source-fr'),translation:splitDrag.grid.style.getPropertyValue('--translation-fr'),lecture:splitDrag.grid.style.getPropertyValue('--lecture-width')}));splitDrag=null;});
  splitter.addEventListener('dblclick',()=>{el('grid').style.removeProperty('--source-fr');el('grid').style.removeProperty('--translation-fr');el('grid').style.removeProperty('--lecture-width');localStorage.removeItem('readerColumns');});
}
const savedColumns=JSON.parse(localStorage.getItem('readerColumns')||'null');if(savedColumns){for(const [key,value] of Object.entries({source:'--source-fr',translation:'--translation-fr',lecture:'--lecture-width'}))if(savedColumns[key])el('grid').style.setProperty(value,savedColumns[key]);}

function show() {
  const entry = current();
  if (!entry) return;
  const language = el('lang').value;
  const translation = entry.translations.get(language);
  const p = state.page;
  el('page').value = p; el('page').max = state.total;
  el('total').textContent = state.total;
  el('prev').disabled = p <= 1; el('next').disabled = p >= state.total;
  el('lecture-page').textContent = `第 ${p} 页`;
  el('source-status').textContent = entry.source?.regions === 0 ? (entry.source?.images ? '纯图像页 · 支持识图翻译' : '无可选文字层') : '';
  if (entry.source) drawSlide(el('source'), entry.source, `第 ${p} 页原文`);
  else if (entry.pageError) placeholder(el('source'), '此页未能显示。重新输入页码可重试。');
  else el('source').replaceChildren();
  el('grid').classList.toggle('compare', state.mode === 'compare' && state.comparing);
  el('grid').classList.toggle('mode-focus', state.mode === 'focus');
  el('grid').classList.toggle('focus-reader', state.mode === 'canvas');
  el('mode-compare').setAttribute('aria-pressed',String(state.mode==='compare'));
  el('mode-focus').setAttribute('aria-pressed',String(state.mode==='focus'));
  el('focus-reader').setAttribute('aria-pressed',String(state.mode==='canvas'));
  el('translation').hidden = !state.comparing || state.mode==='canvas';
  el('toggle-translation').hidden = state.comparing;
  el('toggle-translation').setAttribute('aria-expanded', String(state.comparing));
  el('translated').classList.toggle('with-backdrop',localStorage.getItem('translationBackdrop')!=='false');
  const ENGINE_LABELS = {ai:'AI 翻译', google:'谷歌翻译', microsoft:'微软翻译'};
  const engineLabel = translation?.result?.engine ? ENGINE_LABELS[translation.result.engine] : '';
  const ocrCount = translation?.result?.ocrCount || 0;
  const ocrSuffix = ocrCount > 0 ? ` · 含识图 ${ocrCount} 处` : '';
  el('translation-lang').textContent = (engineLabel ? `${language} · ${engineLabel}` : language) + ocrSuffix;
  if (state.comparing && translation?.result) drawSlide(el('translated'), translation.result, `第 ${p} 页译文 · ${language}`);
  else if (state.comparing) {
    overlayObserver?.disconnect();
    placeholder(el('translated'), translation?.busy ? '正在翻译并对齐原文位置…' : '点击「翻译本页」，在这里对照查看。');
  }
  const selectedEngine = el('translate-engine').value;
  const sameEngine = translation?.result && (translation.result.engine === selectedEngine || (selectedEngine === 'auto' && translation.requestedEngine === 'auto') || !translation.result.engine);
  el('translate').disabled = !entry.source || Boolean(translation?.busy);
  el('translate').textContent = translation?.busy ? '翻译中…' : sameEngine && !state.comparing ? '显示译文' : translation?.result && !sameEngine ? '重新翻译' : '翻译本页';
  el('star-page').setAttribute('aria-pressed',String(Boolean(entry.starred)));
  el('star-page').textContent=entry.starred?'★ 重点':'☆ 重点';
  el('note-toggle').setAttribute('aria-expanded',String(Boolean(entry.noteOpen)));
  el('user-note-box').hidden=!entry.noteOpen;
  el('user-note').value=entry.userNote||'';
  el('crop-preview').hidden=!entry.crop;
  if(entry.crop) el('crop-thumb').src=entry.crop;
  showConversation(entry);
  el('explain').disabled = !entry.source || entry.explaining;
  el('explain').textContent = entry.explaining ? '讲解中…' : entry.notes ? '重新讲解' : '讲解本页';
  el('stop-explain').hidden=!entry.explaining;
  refreshProgress(); renderThumbs();
}

function visible(file, entry) { return state.file === file && current() === entry; }
function evictPages() {
  for (const [number, entry] of state.cache) {
    if (state.cache.size <= 16) break;
    if (number !== state.page && !entry.loading && !entry.explaining && !entry.messages?.length && !entry.crop && !entry.draft && !entry.userNote && !entry.starred && !entry.translations.size) state.cache.delete(number);
  }
}

async function go(number) {
  if (!state.file) return;
  const page = Number.isInteger(number) ? Math.min(state.total, Math.max(1, number)) : state.page;
  const file = state.file;
  if (page !== state.page) {
    viewers.forEach(node => node.scrollTo(0, 0));
    el('crop-toggle').setAttribute('aria-pressed','false');
    el('source').querySelector('.slide')?.classList.remove('selectable');
    if (cropDrag) { cropDrag.box.remove(); cropDrag = null; }
  }
  state.page = page;
  schedulePersist();
  let entry = state.cache.get(page);
  state.cache.delete(page);
  if (!entry) entry = {translations:new Map()};
  state.cache.set(page, entry);
  evictPages();
  if (entry.source || entry.loading) { show(); return; }
  entry.loading = true; entry.pageError = false;
  show();
  try { entry.source = await api('page', file, {page}); }
  catch (error) { entry.pageError = true; if (visible(file, entry)) failure(error.message); }
  finally { entry.loading = false; if (visible(file, entry)) show(); }
}

async function load(file) {
  if (!file) return;
  if (!/\.pdf$/i.test(file.name) || !file.size || file.size > limit) return failure('请选择不超过 60 MB 的 PDF 文件。');
  const serial = ++state.importSeq;
  el('error').hidden = true;
  el('open').textContent = '正在打开…';
  try {
    const [data, meta, key] = await Promise.all([api('document',file),api('meta',file),fingerprint(file)]);
    if (serial !== state.importSeq) return;
    for (const entry of state.cache.values()) entry.controller?.abort();
    el('crop-toggle').setAttribute('aria-pressed','false');
    if (cropDrag) { cropDrag.box.remove(); cropDrag = null; }
    state.file=file;state.total=data.total;state.page=1;state.meta=meta;state.cache.clear();state.starred.clear();state.comparing=true;state.mode='compare';state.docKey=key;
    zoom(100);viewers.forEach(node=>node.scrollTo(0,0));
    el('filename').textContent=file.name;el('filename').title=file.name;el('empty').hidden=true;el('work').hidden=false;el('export-open').hidden=false;
    renderToc();await restoreDocument(key);await go(state.page);schedulePersist();
    if(state.drawerOpen&&state.drawerTab==='pages')loadThumbnails().catch(e=>failure(e.message));
  } catch (err) { if (serial === state.importSeq) failure(err.message); }
  finally { if (serial === state.importSeq) el('open').textContent = '导入 PDF'; }
}

function showConversation(entry) {
  const target = el('notes');
  const nearBottom = target.scrollHeight - target.clientHeight - target.scrollTop < 60;
  const fragment = document.createDocumentFragment();
  const messages = [...(entry.messages || []), ...(entry.pending || [])];
  for (const message of messages) {
    const box = makeNode('section');
    box.className = `conversation-message ${message.role}`;
    box.append(makeNode('small', message.role === 'user' ? '你' : 'AI'));
    const body = makeNode('div');
    notesMarkup(body, message.content || 'AI 正在阅读本页…');
    box.append(body);
    if(message.role==='assistant' && message.content){const copy=makeNode('button','复制');copy.type='button';copy.className='copy-answer';copy.onclick=async()=>{await navigator.clipboard?.writeText(message.content);copy.textContent='已复制';setTimeout(()=>copy.textContent='复制',1200);};box.prepend(copy);}
    if (entry.streamError && entry.pending?.includes(message) && message.role === 'assistant') {
      box.append(makeNode('small', '输出中断，请重试。'));
    }
    fragment.append(box);
  }
  if (messages.length) target.replaceChildren(fragment);
  else placeholder(target, '讲解本页主旨、术语和图表，并给出一道自测题。');
  if (nearBottom) target.scrollTop = target.scrollHeight;
  el('followup').hidden = !entry.explaining && !entry.messages?.length && !entry.crop;
  el('question').value = entry.draft || '';
  el('question').disabled = Boolean(entry.explaining);
  el('followup-send').disabled = Boolean(entry.explaining) || !entry.source || (!entry.messages?.length && !entry.crop);
  el('lecture-status').textContent = entry.explaining ? '正在生成…' : entry.streamError ? '可重新发送' : '';
}

async function lectureStream(file, page, history, onDelta, signal, crop = null) {
  const pdf = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => reject(new Error('无法读取当前 PDF。'));
    reader.readAsDataURL(file);
  });
  const question = history.length ? history[history.length-1]?.content || '' : '';
  const response = await fetch('/api/lecture', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pdf, page, history, crop, question}), signal
  });
  if (!response.ok) {
    const value = await response.json().catch(() => null);
    throw new Error(value?.error || `讲解请求失败（HTTP ${response.status}）。`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '', done = false;
  const consume = line => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.error) throw new Error(event.error);
    if (typeof event.delta === 'string') onDelta(event.delta);
    if (event.done === true) done = true;
  };
  try {
    while (!done) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, {stream:!part.done});
      let split;
      while ((split = buffer.indexOf('\n')) >= 0) {
        consume(buffer.slice(0, split));
        buffer = buffer.slice(split + 1);
      }
      if (part.done) { consume(buffer); break; }
    }
    if (!done) throw new Error('讲解输出中断，请重试。');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function generateLecture(question = '') {
  const entry = current();
  if (!entry?.source || entry.explaining) return;
  const file = state.file, page = state.page;
  const history = question ? [...(entry.messages || []), {role:'user', content:question}] : [];
  const answer = {role:'assistant', content:''};
  entry.pending = question ? [{role:'user', content:question}, answer] : [answer];
  entry.streamError = false;
  entry.explaining = true;
  entry.controller = new AbortController();
  show();
  try {
    await lectureStream(file, page, history, delta => {
      answer.content += delta;
      if (visible(file, entry)) showConversation(entry);
    }, entry.controller.signal, entry.crop || null);
    if (!answer.content.trim()) throw new Error('AI 没有返回有效内容，请重试。');
    entry.messages = [...history, answer];
    entry.notes = entry.messages.find(message=>message.role==='assistant')?.content || '';
    entry.pending = null;
    entry.draft = '';
    persistNow();
  } catch (error) {
    if(error.name==='AbortError'){
      if(answer.content.trim()){entry.messages=[...history,answer];entry.notes=entry.messages.find(message=>message.role==='assistant')?.content||'';entry.pending=null;entry.draft='';persistNow();}
      else entry.pending=null;
    } else {
      entry.streamError = true;
      if (visible(file, entry)) failure(error.message || '讲解连接中断，请重试。');
    }
  } finally {
    entry.explaining = false;
    entry.controller = null;
    if (visible(file, entry)) show();
  }
}
el('explain').onclick = () => generateLecture();
el('stop-explain').onclick = () => { const entry=current(); if(entry?.explaining)entry.controller?.abort(); };
el('question').oninput = () => { if (current()) current().draft = el('question').value; };
el('question').onkeydown = event => { if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();el('followup').requestSubmit();} };
el('followup').onsubmit = event => {
  event.preventDefault();
  const question = el('question').value.trim();
  if (question && (current()?.messages?.length || current()?.crop)) generateLecture(question);
};
for(const button of document.querySelectorAll('[data-quick]'))button.onclick=()=>{el('question').value=button.dataset.quick;el('question').focus();el('followup').requestSubmit();};
el('translate').onclick = async () => {
  const entry = current(); if (!entry?.source) return;
  const file = state.file, page = state.page, lang = el('lang').value, engine = el('translate-engine').value;
  const item = entry.translations.get(lang) || {};
  state.comparing = true; state.mode = 'compare';
  if (item.busy) { show(); return; }
  if (item.result && (item.result.engine === engine || (engine === 'auto' && item.requestedEngine === 'auto'))) {
    show(); return;
  }
  item.busy = true; item.requestedEngine = engine; entry.translations.set(lang, item); show();
  try { item.result = await api('translate', file, {page, lang, engine}); persistNow(); }
  catch (error) { if (visible(file, entry)) failure(error.message); }
  finally { item.busy = false; if (visible(file, entry)) show(); }
};
el('translate-engine').onchange = () => {
  localStorage.setItem('translateEngine', el('translate-engine').value);
  show();
};
el('toggle-translation').onclick = () => {
  state.comparing = true;
  show();
  el('hide-translation').focus({preventScroll:true});
};
el('hide-translation').onclick = () => {
  state.comparing = false;
  show();
  el('toggle-translation').focus({preventScroll:true});
};
el('lang').onchange = show;
el('open').onclick = el('open-empty').onclick = () => el('file').click();
el('file').onchange = event => { load(event.target.files[0]); event.target.value = ''; };
el('prev').onclick = () => go(state.page - 1);
el('next').onclick = () => go(state.page + 1);
el('page').onchange = () => go(el('page').valueAsNumber);
el('page').onkeydown = event => { if (event.key === 'Enter') { event.preventDefault(); go(el('page').valueAsNumber); } };
el('mode-compare').onclick=()=>{state.mode='compare';state.comparing=true;show();};
el('mode-focus').onclick=()=>{state.mode='focus';state.comparing=false;show();};
el('focus-reader').onclick=()=>{state.mode=state.mode==='canvas'?'focus':'canvas';state.comparing=false;show();};
el('toggle-translation').onclick=()=>{state.comparing=true;state.mode='compare';show();};
el('hide-translation').onclick=()=>{state.comparing=false;state.mode='focus';show();};
el('star-page').onclick=()=>{const entry=current();entry.starred=!entry.starred;if(entry.starred)state.starred.add(state.page);else state.starred.delete(state.page);schedulePersist();show();};
el('note-toggle').onclick=()=>{const entry=current();entry.noteOpen=!entry.noteOpen;show();if(entry.noteOpen)el('user-note').focus();};
el('user-note').oninput=()=>{const entry=current();entry.userNote=el('user-note').value;el('user-note-status').textContent='保存中…';schedulePersist();setTimeout(()=>el('user-note-status').textContent='已自动保存',500);renderThumbs();};
el('overlay-backdrop-toggle').onclick=()=>{const active=el('translated').classList.toggle('with-backdrop');localStorage.setItem('translationBackdrop',String(active));el('overlay-backdrop-toggle').setAttribute('aria-pressed',String(active));};
el('drawer-toggle').onclick=()=>toggleDrawer();
for(const button of document.querySelectorAll('[data-drawer-tab]'))button.onclick=()=>setDrawerTab(button.dataset.drawerTab);
for(const button of document.querySelectorAll('[data-page-filter]'))button.onclick=()=>{state.pageFilter=button.dataset.pageFilter;document.querySelectorAll('[data-page-filter]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));renderThumbs();};
el('search-form').onsubmit=event=>{event.preventDefault();searchDocument(el('search-input').value);};
el('clear-doc-data').onclick=async()=>{if(!state.docKey||!confirm('清空这份 PDF 的已保存讲解、译文、笔记和重点？此操作无法撤销。'))return;clearTimeout(state.persistTimer);state.persistTimer=0;await Promise.all([dbDelete(state.docKey),fetch('/api/progress/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:state.docKey})}).catch(()=>{})]);state.cache.clear();state.starred.clear();state.cache.set(state.page,{translations:new Map()});refreshProgress();show();};
el('crop-toggle').onclick=()=>{
  const active=el('crop-toggle').getAttribute('aria-pressed')!=='true';el('crop-toggle').setAttribute('aria-pressed',String(active));
  const slide=el('source').querySelector('.slide');slide?.classList.toggle('selectable',active);
  if(active)el('source-status').textContent='拖动框选局部区域；按 Esc 取消';else show();
};
let cropDrag=null;
el('source').addEventListener('pointerdown',event=>{
  if(el('crop-toggle').getAttribute('aria-pressed')!=='true'||event.button!==0)return;
  const slide=el('source').querySelector('.slide');if(!slide)return;
  const rect=slide.getBoundingClientRect();cropDrag={slide,rect,x:Math.max(0,Math.min(rect.width,event.clientX-rect.left)),y:Math.max(0,Math.min(rect.height,event.clientY-rect.top)),box:makeNode('div')};cropDrag.box.className='selection-rect';slide.append(cropDrag.box);slide.setPointerCapture(event.pointerId);event.preventDefault();
});
el('source').addEventListener('pointermove',event=>{if(!cropDrag)return;const x=Math.max(0,Math.min(cropDrag.rect.width,event.clientX-cropDrag.rect.left)),y=Math.max(0,Math.min(cropDrag.rect.height,event.clientY-cropDrag.rect.top));Object.assign(cropDrag.box.style,{left:`${Math.min(x,cropDrag.x)}px`,top:`${Math.min(y,cropDrag.y)}px`,width:`${Math.abs(x-cropDrag.x)}px`,height:`${Math.abs(y-cropDrag.y)}px`});});
el('source').addEventListener('pointerup',async event=>{
  if(!cropDrag)return;const drag=cropDrag;cropDrag=null;const box=drag.box.getBoundingClientRect();drag.box.remove();
  if(box.width<18||box.height<18){failure('框选区域太小，请重新框选。');return;}
  try{const scale=Math.min(3,Math.max(1,2.2*window.devicePixelRatio));const canvas=document.createElement('canvas');canvas.width=Math.round(box.width*scale);canvas.height=Math.round(box.height*scale);const ctx=canvas.getContext('2d');ctx.drawImage(drag.slide.querySelector('img'),(box.left-drag.rect.left)*drag.slide.querySelector('img').naturalWidth/drag.rect.width,(box.top-drag.rect.top)*drag.slide.querySelector('img').naturalHeight/drag.rect.height,box.width*drag.slide.querySelector('img').naturalWidth/drag.rect.width,box.height*drag.slide.querySelector('img').naturalHeight/drag.rect.height,0,0,canvas.width,canvas.height);current().crop=canvas.toDataURL('image/jpeg',.88);show();el('question').focus();}
  catch{failure('无法生成局部截图，请重试。');}
  el('crop-toggle').setAttribute('aria-pressed','false');drag.slide.classList.remove('selectable');
});
el('crop-clear').onclick=()=>{current().crop=null;show();};
for(const button of document.querySelectorAll('[data-theme-choice]'))button.onclick=()=>{const theme=button.dataset.themeChoice;document.documentElement.dataset.theme=theme;localStorage.setItem('readerTheme',theme);document.querySelectorAll('[data-theme-choice]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));};
const savedTheme=localStorage.getItem('readerTheme');if(['paper','light','dark'].includes(savedTheme)){document.documentElement.dataset.theme=savedTheme;document.querySelector(`[data-theme-choice="${savedTheme}"]`)?.setAttribute('aria-pressed','true');document.querySelectorAll('[data-theme-choice]').forEach(item=>{if(item.dataset.themeChoice!==savedTheme)item.setAttribute('aria-pressed','false');});}
function modal(id,open){el(id).hidden=!open;if(open)el(id).querySelector('button')?.focus();}
async function jsonApi(path, method = 'GET', payload = null) {
  let response;
  try {
    const init = {method};
    if (payload !== null) {
      init.headers = {'Content-Type':'application/json'};
      init.body = JSON.stringify(payload);
    }
    response = await fetch(path, init);
  } catch {
    throw new Error('无法连接本机程序，请检查启动窗口是否仍开着。');
  }
  const value = await response.json().catch(() => null);
  if (!response.ok || !value) throw new Error(value?.error || `本机服务返回异常（HTTP ${response.status}）。`);
  return value;
}
function renderAiButton(cfg) {
  const btn = el('ai-config-open');
  const label = el('ai-config-label');
  const configured = Boolean(cfg?.configured);
  btn.classList.toggle('configured', configured);
  if (configured) {
    label.textContent = cfg.model ? `API: ${cfg.model}` : 'API 已配置';
    btn.title = `当前模型：${cfg.model || '默认'}（${cfg.has_saved_key ? '已保存在本地' : '仅本次运行有效'}）`;
  } else {
    label.textContent = 'API 配置';
    btn.title = '尚未配置 API Key，点击配置';
  }
}
function setConnectStatus(text, kind = '') {
  const node = el('ai-connect-status');
  node.textContent = text;
  node.className = kind ? `ai-status ${kind}` : 'ai-status';
}
function renderModelOptions(models, preferred = '', fallbackOnly = false) {
  const select = el('ai-model');
  const filter = el('ai-model-filter');
  const query = filter.value.trim().toLowerCase();
  select.replaceChildren();
  if (fallbackOnly) {
    filter.hidden = true;
    if (preferred) {
      const opt = makeNode('option', `${preferred}（当前配置）`);
      opt.value = preferred;
      select.append(opt);
      select.value = preferred;
      select.disabled = false;
    } else {
      const opt = makeNode('option', '请先点击「连接并读取模型」');
      opt.value = '';
      select.append(opt);
      select.disabled = true;
    }
    return;
  }
  filter.hidden = models.length <= 8;
  const filtered = query ? models.filter(id => id.toLowerCase().includes(query)) : models;
  if (!filtered.length) {
    const opt = makeNode('option', '没有匹配的模型');
    opt.value = '';
    select.append(opt);
    select.disabled = true;
    return;
  }
  for (const id of filtered) {
    const opt = makeNode('option', id);
    opt.value = id;
    select.append(opt);
  }
  select.disabled = false;
  select.value = filtered.includes(preferred) ? preferred : filtered[0];
}
function applyAiConfigToModal(cfg) {
  state.aiConfig = cfg;
  renderAiButton(cfg);
  el('ai-base-url').value = cfg.base_url || '';
  const keyInput = el('ai-api-key');
  keyInput.value = '';
  keyInput.type = 'password';
  el('ai-key-toggle').textContent = '显示';
  const hasKey = Boolean(cfg.has_saved_key || cfg.has_session_key);
  keyInput.placeholder = hasKey ? '留空以沿用当前密钥，或输入新密钥' : 'sk-...';
  if (cfg.has_saved_key) {
    el('ai-key-hint').textContent = `已从本地读取密钥（${cfg.key_hint}），下次启动可直接连接；留空即沿用当前密钥。`;
  } else if (cfg.has_session_key) {
    el('ai-key-hint').textContent = `已临时输入本次密钥（${cfg.key_hint}），不保存至本地；留空即沿用当前密钥。`;
  } else {
    el('ai-key-hint').textContent = '选择「保存在本地」后下次启动可直接连接；选择「每次需要输入」则仅本次运行有效。';
  }
  el('ai-clear-key').hidden = !hasKey;
  const mode = cfg.save_api_key ? 'local' : 'session';
  const radio = document.querySelector(`[name="ai-key-mode"][value="${mode}"]`);
  if (radio) radio.checked = true;
  el('ai-model-filter').value = '';
  if (state.aiModels.length && state.aiModelsBaseUrl === (cfg.base_url || '')) {
    renderModelOptions(state.aiModels, cfg.model || '', false);
  } else {
    renderModelOptions([], cfg.model || '', true);
  }
}
async function openAiConfigModal() {
  setConnectStatus('');
  try {
    const cfg = await jsonApi('/api/ai/config');
    applyAiConfigToModal(cfg);
    modal('ai-config-modal', true);
    if (!cfg.base_url) el('ai-base-url').focus();
    else if (!cfg.configured) el('ai-api-key').focus();
    else el('ai-connect').focus();
  } catch (err) {
    if (state.aiConfig) applyAiConfigToModal(state.aiConfig);
    modal('ai-config-modal', true);
    setConnectStatus(err.message, 'err');
  }
}
async function refreshAiConfig() {
  try {
    const cfg = await jsonApi('/api/ai/config');
    state.aiConfig = cfg;
    renderAiButton(cfg);
  } catch {}
}
el('ai-config-open').onclick = () => openAiConfigModal();
el('ai-config-close').onclick = el('ai-config-cancel').onclick = () => modal('ai-config-modal', false);
el('ai-key-toggle').onclick = () => {
  const input = el('ai-api-key');
  const showText = input.type === 'password';
  input.type = showText ? 'text' : 'password';
  el('ai-key-toggle').textContent = showText ? '隐藏' : '显示';
};
el('ai-model-filter').oninput = () => {
  if (!state.aiModels.length) return;
  renderModelOptions(state.aiModels, el('ai-model').value || state.aiConfig?.model || '', false);
};
el('ai-connect').onclick = async () => {
  const baseUrl = el('ai-base-url').value.trim();
  const apiKey = el('ai-api-key').value.trim();
  const hasKey = Boolean(state.aiConfig?.has_saved_key || state.aiConfig?.has_session_key);
  if (!baseUrl) { setConnectStatus('请输入 Base URL。', 'err'); el('ai-base-url').focus(); return; }
  if (!apiKey && !hasKey) { setConnectStatus('请输入 API Key。', 'err'); el('ai-api-key').focus(); return; }
  el('ai-connect').disabled = true;
  el('ai-config-save').disabled = true;
  setConnectStatus('正在连接并读取可用模型…');
  try {
    const result = await jsonApi('/api/ai/connect', 'POST', {base_url: baseUrl, api_key: apiKey});
    state.aiModels = result.models || [];
    state.aiModelsBaseUrl = baseUrl.replace(/\/+$/, '');
    el('ai-model-filter').value = '';
    const preferred = el('ai-model').value || state.aiConfig?.model || '';
    renderModelOptions(state.aiModels, preferred, false);
    setConnectStatus(`连接成功，读取到 ${state.aiModels.length} 个可用模型。`, 'ok');
    el('ai-model').focus();
  } catch (err) {
    setConnectStatus(err.message, 'err');
  } finally {
    el('ai-connect').disabled = false;
    el('ai-config-save').disabled = false;
  }
};
el('ai-clear-key').onclick = async () => {
  try {
    const cfg = await jsonApi('/api/ai/clear-key', 'POST', {});
    applyAiConfigToModal(cfg);
    setConnectStatus('已清除已保存的 API Key。', 'ok');
  } catch (err) {
    setConnectStatus(err.message, 'err');
  }
};
el('ai-config-form').onsubmit = async event => {
  event.preventDefault();
  const baseUrl = el('ai-base-url').value.trim();
  const apiKey = el('ai-api-key').value.trim();
  const saveApiKey = document.querySelector('[name="ai-key-mode"]:checked')?.value === 'local';
  const model = el('ai-model').value.trim();
  const hasKey = Boolean(state.aiConfig?.has_saved_key || state.aiConfig?.has_session_key);
  if (!baseUrl) { setConnectStatus('请输入 Base URL。', 'err'); el('ai-base-url').focus(); return; }
  if (!apiKey && !hasKey) { setConnectStatus('请输入 API Key。', 'err'); el('ai-api-key').focus(); return; }
  if (!model) { setConnectStatus('请先点击「连接并读取模型」并选择一个模型。', 'err'); el('ai-connect').focus(); return; }
  el('ai-config-save').disabled = true;
  try {
    const cfg = await jsonApi('/api/ai/config', 'POST', {base_url: baseUrl, api_key: apiKey, model, save_api_key: saveApiKey});
    state.aiConfig = cfg;
    state.aiModelsBaseUrl = cfg.base_url || '';
    renderAiButton(cfg);
    modal('ai-config-modal', false);
  } catch (err) {
    setConnectStatus(err.message, 'err');
  } finally {
    el('ai-config-save').disabled = false;
  }
};
el('help-open').onclick=()=>modal('help-modal',true);el('help-close').onclick=()=>modal('help-modal',false);el('export-close').onclick=el('export-cancel').onclick=()=>modal('export-modal',false);
el('export-open').onclick=()=>{const all=[...state.cache.values()].filter(entry=>entry.messages?.length||entry.userNote).length;el('export-summary').textContent=`当前记录 ${all} 个已学习页面、${state.starred.size} 个重点页。`;modal('export-modal',true);};
el('export-download').onclick=()=>{
  const starredOnly=document.querySelector('[name="export-scope"]:checked').value==='starred';
  const pages=[...state.cache].filter(([page,entry])=>starredOnly?entry.starred:(entry.messages?.length||entry.userNote)).sort((a,b)=>a[0]-b[0]);
  if(!pages.length){failure(starredOnly?'尚未标记重点页面。':'没有可导出的讲解或笔记。');return;}
  const lines=[`# ${state.meta.title||state.file.name.replace(/\.pdf$/i,'')} · 复习讲义`,'',`生成日期：${new Date().toLocaleDateString('zh-CN')}`,''];
  for(const [page,entry] of pages){lines.push(`## 第 ${page} 页${entry.starred?' ⭐':''}`,'');for(const message of entry.messages||[])lines.push(message.role==='assistant'?message.content:`**追问：** ${message.content}`,'');if(entry.userNote)lines.push('### 我的笔记','',entry.userNote,'');}
  const blob=new Blob([lines.join('\n')],{type:'text/markdown;charset=utf-8'}),url=URL.createObjectURL(blob),a=makeNode('a');a.href=url;a.download=`${state.file.name.replace(/\.pdf$/i,'')}-复习讲义.md`;a.click();URL.revokeObjectURL(url);modal('export-modal',false);
};
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {el('error').hidden = true;modal('help-modal',false);modal('export-modal',false);modal('ai-config-modal',false);if(el('crop-toggle').getAttribute('aria-pressed')==='true'){el('crop-toggle').click();}}
  if (event.altKey || event.ctrlKey || event.metaKey || /INPUT|SELECT|TEXTAREA/.test(event.target.tagName)) return;
  if (event.key === 'ArrowLeft') go(state.page - 1);
  if (event.key === 'ArrowRight') go(state.page + 1);
  if(event.key==='?' ){modal('help-modal',true);return;}
  if(event.key==='['&&state.file){toggleDrawer();return;}
  if(event.key==='/'&&state.file){if(!state.drawerOpen){state.drawerOpen=true;el('drawer').hidden=false;el('drawer-toggle').setAttribute('aria-expanded','true');}setDrawerTab('search');el('search-input').focus();return;}
  if(event.key==='+'||event.key==='=')zoom(state.zoom+25);
  if(event.key==='-')zoom(state.zoom-25);
  if(event.key==='0')zoom(100);
  if(event.key.toLowerCase()==='e')generateLecture();
  if(event.key.toLowerCase()==='t')el('translate').click();
  if(event.key.toLowerCase()==='s'&&state.file)el('star-page').click();
  if(event.key.toLowerCase()==='c'&&state.file){state.comparing=!state.comparing;state.mode=state.comparing?'compare':'focus';show();}
});
async function init() {
  refreshAiConfig();
  const savedEngine = localStorage.getItem('translateEngine');
  if (['auto', 'ai', 'google', 'microsoft'].includes(savedEngine)) el('translate-engine').value = savedEngine;
  state.db=await openStore();
  const theme=localStorage.getItem('readerTheme');
  if(['paper','light','dark'].includes(theme)){document.documentElement.dataset.theme=theme;for(const button of document.querySelectorAll('[data-theme-choice]'))button.setAttribute('aria-pressed',String(button.dataset.themeChoice===theme));}
  el('overlay-backdrop-toggle').setAttribute('aria-pressed',String(localStorage.getItem('translationBackdrop')!=='false'));
  const diskDocs = await fetch('/api/library').then(r => r.ok ? r.json() : null).then(d => d?.docs || []).catch(() => []);
  const dbDocs = await new Promise(resolve => {
    if (!state.db) return resolve([]);
    const request = state.db.transaction('documents').objectStore('documents').getAll();
    request.onsuccess = () => resolve(request.result || []);
    request.onerror = () => resolve([]);
  });
  const byKey = new Map();
  for (const doc of [...dbDocs, ...diskDocs]) {
    if (!doc?.key) continue;
    const count = typeof doc.pagesCount === 'number' ? doc.pagesCount : (doc.pages?.length || 0);
    const prev = byKey.get(doc.key);
    if (!prev || (doc.updatedAt || 0) >= (prev.updatedAt || 0)) byKey.set(doc.key, {...doc, pagesCount: count});
  }
  const docs = [...byKey.values()].sort((a,b)=>(b.updatedAt||0)-(a.updatedAt||0)).slice(0,5);
  if(!docs.length)return;
  el('recent-wrap').hidden=false;el('recent-list').replaceChildren();
  for(const doc of docs){const row=makeNode('li'),name=makeNode('span',doc.name||'PDF'),summary=makeNode('small',`第 ${doc.page||1}/${doc.total||'?'} 页 · ${doc.pagesCount||0} 页有学习记录`);row.append(name,summary);el('recent-list').append(row);}
}
init();

window.addEventListener('dragover', event => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; document.body.classList.add('dragging');
});
window.addEventListener('dragleave', event => { if (!event.relatedTarget) document.body.classList.remove('dragging'); });
window.addEventListener('drop', event => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault(); document.body.classList.remove('dragging'); load(event.dataTransfer.files[0]);
});
