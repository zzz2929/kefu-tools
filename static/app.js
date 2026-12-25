/* 商超客服每日工作台 —— 前端逻辑（每日销售 / 每日退货 / 每日活动） */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  view: 'sales',
  date: todayStr(),
  salesTab: 'other',
  salesMode: 'sale',
  setTab: 'paths',
  data: null,
  results: [],
  extra: [],
  activeIndex: -1,
  selected: null,
  selectedExtra: false,
  session: [],
  draftSales: [],
  draftReturns: [],
  rResults: [],
  rExtra: [],
  rActive: -1,
  rSelected: null,
  actItems: [],
  actTemplate: '{name}{price}{unit}！',
  actRaw: [],
  tablePick: null,
  lists: { reasons: [], regions: [] },
};

function todayStr() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body && !(opts.body instanceof FormData) ? { 'Content-Type': 'application/json' } : undefined,
    ...opts,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    data = { ok: false, error: '服务返回异常' };
  }
  if (!res.ok && data && !data.error) data.error = `HTTP ${res.status}`;
  return data;
}

/* ---------------- 动效（GSAP，本地 vendor；无 GSAP 时自动退化为静态） ---------------- */
let G = window.gsap || null;
const motion = { on: true };

function setupMotion() {
  if (!G || motion.ready) return;
  const mm = G.matchMedia();
  mm.add(
    {
      animate: '(prefers-reduced-motion: no-preference)',
      still: '(prefers-reduced-motion: reduce)',
    },
    (ctx) => {
      motion.on = !!ctx.conditions.animate;
    }
  );
  motion.ready = true;
}

setupMotion();

/* 个别内嵌浏览器不会执行外链 <script>，这里兜底：抓本地文件后执行一次 */
async function ensureGsap() {
  if (G) return G;
  try {
    const res = await fetch('/static/vendor/gsap.min.js', { signal: AbortSignal.timeout(6000) });
    if (res.ok) {
      const code = await res.text();
      (0, eval)(code);
    }
  } catch (e) {
    /* 离线或读取失败：静默退化为无动效 */
  }
  G = window.gsap || null;
  setupMotion();
  return G;
}

function canAnimate() {
  return !!G && motion.on;
}

function toast(message, kind = '', sub = '') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = `<div>${escapeHtml(message)}</div>${sub ? `<small>${escapeHtml(sub)}</small>` : ''}`;
  $('#toastWrap').prepend(el); // 最新的压在最上面
  if (canAnimate()) {
    G.from(el, { opacity: 0, y: -8, scale: 0.985, duration: 0.22, ease: 'power2.out' });
  }
  setTimeout(() => {
    if (canAnimate()) {
      G.to(el, { opacity: 0, y: -6, duration: 0.18, ease: 'power1.in', onComplete: () => el.remove() });
    } else {
      el.remove();
    }
  }, 2600);
}

/* 视图入场：抬头 + 各板块略微错开浮起 */
function animateView(viewEl) {
  if (!viewEl || !canAnimate()) return;
  const blocks = [
    ...viewEl.querySelectorAll(
      ':scope > .view-head, :scope > .tabs, :scope > .panel, :scope > .grid-entry > *, :scope > .grid-ocr > *, :scope > .grid-settings > *'
    ),
  ];
  if (!blocks.length) return;
  G.fromTo(
    blocks,
    { opacity: 0, y: 12 },
    { opacity: 1, y: 0, duration: 0.36, ease: 'power2.out', stagger: 0.045, clearProps: 'transform,opacity' }
  );
  /* 窗口在后台时 rAF 被暂停，动效会卡在起始的透明态；用定时器兜底直接落地 */
  setTimeout(() => G.set(blocks, { clearProps: 'transform,opacity' }), 900);
}

/* 列表行依次浮现（搜索结果、录入记录等） */
function animateRows(container, selector) {
  if (!container || !canAnimate()) return;
  const rows = container.querySelectorAll(selector);
  if (!rows.length || rows.length > 60) return;
  G.fromTo(
    rows,
    { opacity: 0, x: -7 },
    { opacity: 1, x: 0, duration: 0.22, ease: 'power1.out', stagger: 0.022, clearProps: 'transform,opacity' }
  );
  setTimeout(() => G.set(rows, { clearProps: 'transform,opacity' }), 900);
}

/* 左栏红色标记条跟着当前页走 */
function placeNavInd(animate = true) {
  const ind = $('#navInd');
  const active = $('.nav-item.active');
  if (!ind || !active) return;
  const y = active.offsetTop + active.offsetHeight / 2 - ind.offsetHeight / 2;
  if (animate && canAnimate()) {
    G.to(ind, { y, duration: 0.3, ease: 'power3.out' });
  } else {
    ind.style.transform = `translateY(${y}px)`;
  }
}


function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function copyText(text) {
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch (err) {
      ok = false;
    }
    ta.remove();
    return ok;
  }
}

function formatMoney(v) {
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(2).replace(/\.00$/, '') : String(v);
}

/* 金额：先乘再截两位，第三位直接舍去（不进位）。
   toFixed(4) 这一步只是抹掉 0.1+0.2 那类浮点噪声，比如 15.20176 会被压回 1520.1760 分。 */
function trunc2(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0;
  return Math.trunc(Number((n * 100).toFixed(4))) / 100;
}

function moneyOf(qty, price) {
  const q = Number(qty);
  const p = Number(price);
  if (!Number.isFinite(q) || !Number.isFinite(p) || !q || !p) return 0;
  return trunc2(q * p);
}

/* ---------------- 视图切换 ---------------- */
function switchView(name) {
  state.view = name;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${name}`));
  placeNavInd(true);
  animateView($(`#view-${name}`));
  if (name === 'sales') setTimeout(() => $('#salesSearch').focus(), 60);
  if (name === 'returns') {
    loadReturnList();
    setTimeout(() => $('#returnSearch').focus(), 60);
  }
  if (name === 'activity') setTimeout(() => ($('#activityTemplate').value = state.actTemplate), 30);
  if (name === 'products') {
    loadSheetRows();
    loadCustomProducts(); // 自建商品跟表格切换无关，各走各的
  }
  if (name === 'settings') {
    fillSettings();
    switchSetTab(state.setTab || 'paths');
  }
}

$$('.nav-item').forEach((btn) => btn.addEventListener('click', () => switchView(btn.dataset.view)));

/* ---------------- 设置分组 tab ---------------- */
function switchSetTab(name) {
  state.setTab = name;
  $$('.set-tabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.setTab === name));
  $$('[data-set-pane]').forEach((p) => {
    p.hidden = p.dataset.setPane !== name;
  });
  if (name === 'ocr') loadOcrMemory();
}

$$('.set-tabs .tab').forEach((b) => b.addEventListener('click', () => switchSetTab(b.dataset.setTab)));

/* ---------------- 状态加载 ---------------- */
async function loadState() {
  const data = await api(`/api/state?date=${state.date}`);
  state.data = data;
  if (!data || data.error) {
    toast('读取状态失败', 'err', data && data.error);
    return;
  }
  $('#sideDate').textContent = `${data.month}.${String(data.day).padStart(2, '0')}`;
  $('#sideWeek').textContent = `${data.today} ${data.weekday}`;
  $('#productCount').textContent = `${data.products.count} 条`;
  state.actTemplate = (data.activity && data.activity.template) || state.actTemplate;
  $('#activityTemplate').value = state.actTemplate;
  if (!state.salesTab || !tableByKey(state.salesTab)) {
    const first = (data.tables || []).find((t) => t.enabled);
    if (first) state.salesTab = first.key;
  }
  renderStatus();
  buildSalesTabs();
  renderReturnSelects();
  renderListEditors();
  renderSalesTarget();
  if (state.view === 'settings') fillSettings();
}

function tableByKey(key) {
  return (state.data?.tables || []).find((t) => t.key === key);
}

function shortLabel(key) {
  const t = tableByKey(key);
  if (!t) return key;
  return t.label.replace('库存销量表', '').replace('每日销售记录表', '').replace('表', '') || t.label;
}

function renderStatus() {
  const box = $('#statusCards');
  if (!state.data) return;
  const cards = [];
  for (const t of state.data.tables) {
    if (!t.enabled) continue;
    const ok = t.sheet_exists;
    const p = t.progress || { filled: 0, total: 0 };
    const pct = p.total ? Math.round((p.filled / p.total) * 100) : 0;
    const colInfo = t.today?.sales ? `${t.today.sales.header}` : '今日列缺失';
    cards.push(`
      <div class="status-card ${ok ? '' : 'warn'}">
        <div class="sc-top">
          <span class="sc-title">${escapeHtml(shortLabel(t.key))}</span>
          <span class="sc-num">${p.filled}/${p.total}</span>
        </div>
        <div class="sc-sub">
          <span>表页 ${escapeHtml(t.sheet || '缺失')}</span>
          <span>·</span>
          <span>${escapeHtml(colInfo)}</span>
        </div>
        <div class="bar"><i style="width:${pct}%"></i></div>
        ${ok ? '' : `<div class="sc-sub">${escapeHtml(t.hint || t.error || '未就绪')}</div>`}
      </div>`);
  }
  const r = state.data.returns;
  cards.push(`
    <div class="status-card">
      <div class="sc-top">
        <span class="sc-title">退货明细</span>
        <span class="sc-num">${r.exists ? '已建表' : '待创建'}</span>
      </div>
      <div class="sc-sub"><span>${escapeHtml(r.path.split('\\').pop())}</span></div>
    </div>`);
  box.innerHTML = cards.join('');
  if (canAnimate()) {
    G.fromTo(
      $$('.bar > i', box),
      { scaleX: 0 },
      { scaleX: 1, transformOrigin: 'left center', duration: 0.6, ease: 'power2.out', stagger: 0.07, clearProps: 'transform' }
    );
  }
}

/* ---------------- 每日销售：表格 tab ---------------- */
function buildSalesTabs() {
  const box = $('#salesTabs');
  if (!state.data) return;
  const tables = (state.data.tables || []).filter((t) => t.enabled);
  box.innerHTML = tables
    .map(
      (t) => `<button class="tab ${state.salesTab === t.key ? 'active' : ''}" data-key="${t.key}">
        ${escapeHtml(shortLabel(t.key))}
        <span class="tab-sub">${t.sheet_exists ? '' : '缺表页'}</span>
      </button>`
    )
    .join('');
  $$('.tab', box).forEach((b) =>
    b.addEventListener('click', () => {
      if (state.salesTab === b.dataset.key) return;
      state.salesTab = b.dataset.key;
      resetSalesComposer();
      buildSalesTabs();
      renderSalesTarget();
      $('#salesSearch').value = '';
      state.results = [];
      state.extra = [];
      renderSalesResults();
      $('#salesSearch').focus();
    })
  );
}

function renderSalesTarget() {
  const t = tableByKey(state.salesTab);
  if (!t) return;
  const modeLabel = state.salesMode === 'stock' ? '记入库' : '记销售';
  const text = `${shortLabel(state.salesTab)} · ${modeLabel}`;
  $('#salesTarget').value = text;
  $('#salesTarget').title = `${t.label} · ${modeLabel}`;
  if (state.selected) {
    const inTable = (state.selected.in_tables || []).includes(state.salesTab);
    $('#salesAppend').hidden = inTable;
  }
}

/* ---------------- 每日销售：搜索 ---------------- */
let salesTimer = null;
$('#salesSearch').addEventListener('input', (e) => {
  clearTimeout(salesTimer);
  const q = e.target.value.trim();
  if (!q) {
    state.results = [];
    state.extra = [];
    renderSalesResults();
    return;
  }
  salesTimer = setTimeout(() => doSalesSearch(q), 120);
});

async function doSalesSearch(q) {
  const res = await api(`/api/products?q=${encodeURIComponent(q)}&limit=25&table=${encodeURIComponent(state.salesTab)}`);
  if (!res || (!res.items && !res.extra)) return;
  state.results = res.items || [];
  state.extra = res.extra || [];
  state.activeIndex = state.results.length ? 0 : -1;
  renderSalesResults();
}

function renderSalesResults() {
  const box = $('#salesResults');
  const q = $('#salesSearch').value.trim();
  if (!q) {
    box.innerHTML = '<div class="empty">输入关键词开始查找商品</div>';
    return;
  }
  if (!state.results.length && !state.extra.length) {
    box.innerHTML = `<div class="empty">
        <div>本表和商品档案里都没有匹配的商品</div>
        <button class="ghost small" data-quick-add="sales" data-q="${escapeHtml(q)}">＋ 把「${escapeHtml(q)}」加进商品库</button>
      </div>`;
    bindEmptyQuickAdd(box, 'sales');
    return;
  }
  const rowHtml = (it, i, isExtra) => {
    const tables = (it.in_tables || []).map((k) => `<span class="badge ok">${escapeHtml(shortLabel(k))}</span>`).join('');
    return `
      <div class="result-item ${!isExtra && i === state.activeIndex ? 'active' : ''}" data-index="${i}" data-extra="${isExtra ? 1 : 0}">
        <div>
          <div class="result-name">${escapeHtml(it.name)}</div>
          <div class="result-sub">
            <span>${escapeHtml(it.barcode || '无条码')}</span>
            ${tables}
            ${it.custom ? '<span class="badge warn">自建</span>' : ''}
            ${isExtra ? '<span class="badge warn">不在本表</span>' : ''}
          </div>
        </div>
        <div class="result-price">${it.price == null ? '' : formatMoney(it.price)}</div>
      </div>`;
  };
  let html = state.results.map((it, i) => rowHtml(it, i, false)).join('');
  if (state.extra.length) {
    html += `<div class="list-sep">不在本表的匹配商品 · 选中后可追加到表尾</div>`;
    html += state.extra.map((it, i) => rowHtml(it, i, true)).join('');
  }
  box.innerHTML = html;
  $$('.result-item', box).forEach((el) =>
    el.addEventListener('click', () => {
      const isExtra = el.dataset.extra === '1';
      chooseSalesProduct(Number(el.dataset.index), isExtra);
    })
  );
  animateRows(box, '.result-item');
}

function moveSalesActive(delta) {
  if (!state.results.length) return;
  state.activeIndex = (state.activeIndex + delta + state.results.length) % state.results.length;
  renderSalesResults();
  const el = $(`.result-item[data-index="${state.activeIndex}"][data-extra="0"]`);
  if (el) el.scrollIntoView({ block: 'nearest' });
}

$('#salesSearch').addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    moveSalesActive(1);
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    moveSalesActive(-1);
  } else if (e.key === 'Enter') {
    e.preventDefault();
    if (state.activeIndex >= 0) chooseSalesProduct(state.activeIndex, false);
  } else if (e.key === 'Escape') {
    $('#salesSearch').value = '';
    state.results = [];
    state.extra = [];
    renderSalesResults();
  }
});

function chooseSalesProduct(index, isExtra) {
  const item = isExtra ? state.extra[index] : state.results[index];
  if (!item) return;
  state.selected = item;
  state.selectedExtra = !!isExtra;
  $('#salesName').textContent = item.name;
  const tables = (item.in_tables || []).map((k) => shortLabel(k)).join(' / ') || '两张表内都没有';
  $('#salesMeta').textContent = `条码 ${item.barcode || '—'} · 零售价 ${item.price == null ? '—' : formatMoney(item.price)} · 所属 ${tables}`;
  $('#salesQty').value = '';
  $('#salesComposer').hidden = false;
  $('#salesAppend').hidden = (item.in_tables || []).includes(state.salesTab);
  renderSalesTarget();
  setTimeout(() => $('#salesQty').focus(), 30);
}

$('#salesQty').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    submitSales(false);
  }
});
$('#salesCancel').addEventListener('click', resetSalesComposer);

function resetSalesComposer() {
  $('#salesComposer').hidden = true;
  state.selected = null;
  state.selectedExtra = false;
  $('#salesAppend').hidden = true;
}

$$('#salesMode .seg').forEach((b) =>
  b.addEventListener('click', () => {
    state.salesMode = b.dataset.mode;
    $$('#salesMode .seg').forEach((x) => x.classList.toggle('active', x === b));
    renderSalesTarget();
  })
);

$('#salesSubmit').addEventListener('click', () => submitSales(false));
$('#salesAppend').addEventListener('click', () => submitSales(true));

async function submitSales(allowAppend) {
  const item = state.selected;
  if (!item) return;
  const qtyRaw = $('#salesQty').value;
  const qty = parseFloat(qtyRaw);
  if (!qtyRaw || !Number.isFinite(qty) || qty === 0) {
    toast('请填写数量', 'err');
    $('#salesQty').focus();
    return;
  }
  if (!tableByKey(state.salesTab)?.sheet_exists && !allowAppend) {
    toast('当前表格缺少本月表页', 'err', '可先到「设置」复制上月表页生成');
    return;
  }

  const row = {
    barcode: item.barcode,
    name: item.name,
    qty,
    table: state.salesTab,
    mode: state.salesMode,
    allowAppend: !!allowAppend,
    err: '',
  };
  const same = state.draftSales.find(
    (d) => !d.err && d.table === row.table && d.mode === row.mode && d.allowAppend === row.allowAppend && d.barcode === row.barcode && d.name === row.name
  );
  if (same) {
    same.qty = Math.round((same.qty + qty) * 1000) / 1000;
    toast('待导出里已有这条，数量已合并', '', `${same.name} → ${same.qty}`);
  } else {
    state.draftSales.push(row);
    toast(`已加入待导出（${state.draftSales.length} 条）`, 'ok', '核对完点「写入表格」');
  }
  renderDraftSales();
  resetSalesComposer();
  $('#salesQty').value = '';
  const salesSearch = $('#salesSearch');
  salesSearch.focus();
  salesSearch.select(); // 全选上一件商品的码，直接打新码就覆盖，接着录下一条
}

/* ---------------- 待导出：每日销售 ---------------- */
function draftKey(d) {
  return `${d.table}|${d.mode}|${d.allowAppend ? 1 : 0}`;
}

function tableOptions(selected) {
  return (state.data?.tables || [])
    .filter((t) => t.enabled)
    .map((t) => `<option value="${t.key}"${t.key === selected ? ' selected' : ''}>${escapeHtml(t.label || t.key)}</option>`)
    .join('');
}

/* 下拉最后一项：选项里没有的，可以当场输入并存进选项列表 */
const NEW_OPT = '__new__';
const NEW_LABEL = { reasons: '退货原因', regions: '退货区域' };

function optionList(values, current, placeholder, allowNew = false) {
  const list = (values || []).map((v) => String(v ?? ''));
  const opts = list.map(
    (v) => `<option value="${escapeHtml(v)}"${v === current ? ' selected' : ''}>${escapeHtml(v)}</option>`
  );
  // 旧数据里的值后来从列表删掉了：也让它显示出来，别让下拉框空转
  const keep = current && current !== NEW_OPT && !list.includes(current)
    ? `<option value="${escapeHtml(current)}" selected>${escapeHtml(current)}（不在列表里）</option>`
    : '';
  const extra = allowNew ? `<option value="${NEW_OPT}">＋ 新增一项…</option>` : '';
  return `<option value=""${current && current !== NEW_OPT ? '' : ' selected'}>${escapeHtml(placeholder)}</option>${keep}${opts.join('')}${extra}`;
}

/* 把新填的值追加进 config 里的选项列表（已存在就什么都不做） */
async function ensureListValue(kind, value) {
  const v = String(value || '').trim();
  if (!v) return false;
  const cur = Array.isArray(state.data?.returns?.[kind]) ? [...state.data.returns[kind]] : [];
  if (cur.includes(v)) return true;
  cur.push(v);
  const res = await api('/api/config', {
    method: 'POST',
    body: JSON.stringify({ returns: { [kind]: cur } }),
  });
  if (!res || res.error) {
    toast('新选项没能保存', 'err', res?.error || '');
    return false;
  }
  await loadState(); // 刷新选项列表（录入区下拉会一起重建）
  return true;
}

/* 上次真正选中的值（change 事件里 value 已经是 __new__，取不到旧值） */
const lastPick = new WeakMap();
function rememberPick(select, value) {
  if (value && value !== NEW_OPT) lastPick.set(select, value);
}
function prevPick(select) {
  const v = lastPick.get(select);
  if (v && v !== NEW_OPT) return v;
  const first = [...select.options].map((o) => o.value).find((x) => x && x !== NEW_OPT);
  return first || '';
}

/* 在下拉旁边就地变出一个输入框：回车保存进列表，Esc 取消 */
async function askNewListValue(select, kind, onPicked) {
  if (select.dataset.newing === '1') return;
  select.dataset.newing = '1';
  const input = document.createElement('input');
  input.type = 'text';
  input.className = select.classList.contains('di-sel') ? 'di-new' : 'new-value';
  input.placeholder = `新${NEW_LABEL[kind]}，回车保存`;
  input.maxLength = 30;
  select.hidden = true;
  select.after(input);
  input.focus();
  let done = false;
  let busy = false;
  const close = () => {
    done = true;
    input.remove();
    select.hidden = false;
    delete select.dataset.newing;
  };
  const cancel = () => {
    if (done) return;
    close();
    select.value = prevPick(select); // 回到上次选中的那一项，别留空
  };
  const commit = async () => {
    if (done || busy) return;
    const v = input.value.trim();
    if (!v) {
      cancel();
      return;
    }
    busy = true;
    const ok = await ensureListValue(kind, v);
    busy = false;
    if (!ok) {
      input.focus();
      return;
    }
    close();
    onPicked(v, select);
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation(); // 别让全局回车把这条直接提交了
      commit();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation(); // 只撤销这次输入，不连带关掉整张录入表单
      cancel();
    }
  });
  input.addEventListener('blur', () => commit());
}

/* 表单被关掉/重开时，把还挂着的临时输入框收掉，别把下拉留在隐藏状态 */
function dropPendingNewInputs(scope) {
  $$('.new-value', scope).forEach((inp) => {
    const sel = inp.previousElementSibling;
    inp.remove();
    if (sel && sel.tagName === 'SELECT') {
      sel.hidden = false;
      if (sel.value === NEW_OPT) sel.selectedIndex = 0; // 别把「＋ 新增一项…」留在那儿
      delete sel.dataset.newing;
    }
  });
}

function draftIndexOf(el) {
  const item = el.closest('[data-idx]');
  return item ? Number(item.dataset.idx) : -1;
}

/* 待导出标题旁：条数是「几种商品」，后面再挂一个总件数 */
function qtySumOf(list) {
  const s = (list || []).reduce((a, d) => a + (Number(d?.qty) || 0), 0);
  return Math.round(s * 1000) / 1000;
}

function paintDraftQty() {
  const paint = (sel, list) => {
    const el = $(sel);
    if (!el) return;
    if (!list || !list.length) {
      el.textContent = '';
      el.hidden = true;
      return;
    }
    el.textContent = `共 ${qtySumOf(list)} 件`;
    el.hidden = false;
  };
  paint('#salesDraftQty', state.draftSales);
  paint('#returnDraftQty', state.draftReturns);
}

function renderDraftSales(animate = true) {
  const box = $('#salesDraftBox');
  const list = $('#salesDraftList');
  $('#salesDraftCount').textContent = state.draftSales.length;
  paintDraftQty();
  box.hidden = state.draftSales.length === 0;
  if (!state.draftSales.length) {
    list.innerHTML = '';
    return;
  }
  list.innerHTML = state.draftSales
    .map(
      (d, i) => `
      <div class="draft-item ${d.err ? 'err' : ''}" data-idx="${i}">
        <div class="di-main">
          <div class="di-head">
            <span class="di-name">${escapeHtml(d.name)}</span>
            <input class="di-num" type="number" step="any" value="${d.qty}" data-edit="qty" title="要写进表里的数量，直接改这里">
          </div>
          <div class="di-editrow">
            <select class="di-sel" data-edit="table" title="写进哪张表">${tableOptions(d.table)}</select>
            <select class="di-sel" data-edit="mode" title="记销售（负数）还是记入库（正数）">
              <option value="sale"${d.mode === 'sale' ? ' selected' : ''}>记销售</option>
              <option value="stock"${d.mode === 'stock' ? ' selected' : ''}>记入库</option>
            </select>
            ${d.allowAppend ? '<span class="di-tag">追加表尾</span>' : ''}
            ${d.err ? `<span class="di-err">${escapeHtml(d.err)}</span>` : ''}
          </div>
        </div>
        <button class="di-x" data-draft-del="${i}" title="从待导出里删掉">×</button>
      </div>`
    )
    .join('');
  if (animate) animateRows(list, '.draft-item');
}

/* 清单里的编辑：数量边打边存，换表/换模式即时生效 */
$('#salesDraftList').addEventListener('click', (e) => {
  const del = e.target.closest('[data-draft-del]');
  if (!del) return;
  state.draftSales.splice(Number(del.dataset.draftDel), 1);
  renderDraftSales();
});

$('#salesDraftList').addEventListener('input', (e) => {
  const el = e.target.closest('input[data-edit="qty"]');
  if (!el) return;
  const d = state.draftSales[draftIndexOf(el)];
  const v = Number(el.value);
  if (!d || !Number.isFinite(v) || v === 0) return;
  d.qty = v;
  paintDraftQty(); // 改了数量，标题旁的总件数跟着走
});

$('#salesDraftList').addEventListener('change', (e) => {
  const el = e.target.closest('select[data-edit]');
  if (!el) return;
  const d = state.draftSales[draftIndexOf(el)];
  if (!d) return;
  const field = el.dataset.edit;
  if (field !== 'table' && field !== 'mode') return;
  d[field] = el.value;
});

async function commitDraftSales() {
  if (!state.draftSales.length) return;
  const btn = $('#salesDraftCommit');
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = '写入中…';
  const groups = new Map();
  state.draftSales.forEach((d) => {
    const k = draftKey(d);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(d);
  });
  const pending = [];
  const problems = [];
  let okCount = 0;
  for (const arr of groups.values()) {
    const first = arr[0];
    const payload = {
      mode: first.mode,
      date: state.date,
      targets: [first.table],
      allow_append: first.allowAppend,
      append_table: first.allowAppend ? first.table : null,
      items: arr.map((d) => ({ barcode: d.barcode, name: d.name, qty: d.qty })),
    };
    const res = await api('/api/entry', { method: 'POST', body: JSON.stringify(payload) });
    if (!res) {
      problems.push('写入失败：无响应');
      pending.push(...arr);
      continue;
    }
    const oks = (res.results || []).filter((r) => r.ok);
    const fails = (res.results || []).filter((r) => !r.ok);
    for (const r of oks) {
      okCount += 1;
      const t = tableByKey(r.table);
      state.session.unshift({
        ok: true,
        name: r.name,
        qty: r.qty,
        label: r.table_label || (t && t.label) || r.table,
        detail: `${r.sheet} · ${r.header} · ${r.match || ''}`,
        undo: r.row && r.col && t ? { path: t.path, sheet: r.sheet, row: r.row, col: r.col, before: r.before } : null,
      });
    }
    for (const f of fails) {
      const src = arr.find((d) => d.name === f.name) || arr[0];
      pending.push({ ...src, err: f.error || '写入失败' });
      problems.push(`${f.name}：${f.error || '写入失败'}`);
    }
    if (res.errors && res.errors.length) problems.push(...res.errors);
  }
  btn.disabled = false;
  btn.textContent = label;
  state.draftSales = pending;
  renderDraftSales();
  renderSession();
  if (okCount) toast(`已写入 ${okCount} 处`, 'ok', pending.length ? `还有 ${pending.length} 条没写进去` : '待导出已清空');
  if (problems.length) toast(problems[0], 'err', problems.length > 1 ? `共 ${problems.length} 条问题` : '');
  await loadState();
}

function renderSession() {
  $('#sessionCount').textContent = state.session.length;
  const box = $('#sessionList');
  if (!state.session.length) {
    box.innerHTML = '<div class="empty small">还没有录入记录</div>';
    return;
  }
  box.innerHTML = state.session
    .map(
      (s, i) => `
      <div class="session-item ${s.ok ? '' : 'fail'}">
        <div>
          <div class="si-name">${escapeHtml(s.name)} <span class="pill">${s.ok ? '+' : ''}${s.qty}</span></div>
          <div class="si-sub">${escapeHtml(s.label)} · ${escapeHtml(s.detail || '')}</div>
        </div>
        ${s.undo ? `<button class="ghost small" data-undo="${i}">撤销</button>` : '<span class="tiny">—</span>'}
      </div>`
    )
    .join('');
  animateRows(box, '.session-item');
  $$('[data-undo]', box).forEach((btn) =>
    btn.addEventListener('click', async () => {
      const idx = Number(btn.dataset.undo);
      const rec = state.session[idx];
      if (!rec?.undo) return;
      btn.disabled = true;
      const res = await api('/api/undo', { method: 'POST', body: JSON.stringify({ ops: [rec.undo] }) });
      if (res?.ok) {
        state.session.splice(idx, 1);
        renderSession();
        toast('已撤销该条记录', 'ok');
        await loadState();
      } else {
        btn.disabled = false;
        toast('撤销失败', 'err', (res?.errors || []).join('；'));
      }
    })
  );
}

$('#salesDate').addEventListener('change', async (e) => {
  state.date = e.target.value || todayStr();
  $('#returnDate').value = state.date;
  await loadState();
  toast(`日期切换为 ${state.date}`, '', '写入的是该日期的日期列');
});

/* ---------------- 每日退货 ---------------- */
/* 录入区的下拉：不设空值，默认选第一项（和以前一致），末尾挂「＋ 新增一项…」 */
function composerOptions(values, current) {
  const list = (values || []).map((v) => String(v ?? ''));
  const sel = current && list.includes(current) ? current : list[0] || '';
  const opts = list.map(
    (v) => `<option value="${escapeHtml(v)}"${v === sel ? ' selected' : ''}>${escapeHtml(v)}</option>`
  );
  if (current && current !== NEW_OPT && !list.includes(current)) {
    opts.unshift(`<option value="${escapeHtml(current)}" selected>${escapeHtml(current)}（不在列表里）</option>`);
  }
  opts.push(`<option value="${NEW_OPT}">＋ 新增一项…</option>`);
  return opts.join('');
}

function renderReturnSelects() {
  if (!state.data) return;
  const r = state.data.returns;
  const reason = $('#returnReason');
  const region = $('#returnRegion');
  const keepReason = reason.value;
  const keepRegion = region.value;
  reason.innerHTML = composerOptions(r.reasons || [], keepReason);
  region.innerHTML = composerOptions(r.regions || [], keepRegion);
  rememberPick(reason, reason.value);
  rememberPick(region, region.value);
}

/* 录入区下拉里选了「＋ 新增一项…」：就地输入，保存后自动选中 */
[
  ['#returnReason', 'reasons'],
  ['#returnRegion', 'regions'],
].forEach(([sel, kind]) => {
  $(sel).addEventListener('change', (e) => {
    const el = e.target;
    if (el.value !== NEW_OPT) {
      rememberPick(el, el.value);
      return;
    }
    askNewListValue(el, kind, (v) => {
      el.value = v;
      rememberPick(el, v);
    });
  });
});

async function loadReturnList() {
  const res = await api(`/api/returns/list?date=${state.date}`);
  const body = $('#returnTable tbody');
  if (!res || !res.ok) {
    body.innerHTML = `<tr><td colspan="6" class="empty small">${escapeHtml(res?.error || '读取失败')}</td></tr>`;
    $('#returnRowCount').textContent = '0';
    $('#returnTotal').textContent = '0.00';
    return;
  }
  const items = res.items || [];
  const fname = res.path ? res.path.split('\\').pop() : '还没选输出目录';
  $('#returnFile').textContent = res.path ? `${res.exists ? '文件' : '待创建'}：${fname}` : fname;
  $('#returnRowCount').textContent = String(items.length);
  if (!items.length) {
    body.innerHTML = '<tr><td colspan="6" class="empty small">当天还没有退货记录</td></tr>';
  } else {
    body.innerHTML = items
      .map(
        (it) => `<tr>
        <td>${escapeHtml(it.date)}</td>
        <td>${escapeHtml(it.region || '—')}</td>
        <td>${escapeHtml(it.name)}</td>
        <td class="num">${it.qty == null ? '' : it.qty}</td>
        <td>${escapeHtml(it.reason || '—')}</td>
        <td class="num">${it.amount == null ? '' : formatMoney(it.amount)}</td>
      </tr>`
      )
      .join('');
  }
  const total = items.reduce((s, it) => s + (Number(it.amount) || 0), 0);
  $('#returnTotal').textContent = total.toFixed(2);
}

let returnTimer = null;
$('#returnSearch').addEventListener('input', (e) => {
  clearTimeout(returnTimer);
  const q = e.target.value.trim();
  if (!q) {
    state.rResults = [];
    renderReturnResults();
    return;
  }
  returnTimer = setTimeout(() => doReturnSearch(q), 120);
});

async function doReturnSearch(q) {
  const res = await api(`/api/products?q=${encodeURIComponent(q)}&limit=25`);
  if (!res || !res.items) return;
  state.rResults = res.items;
  state.rActive = res.items.length ? 0 : -1;
  renderReturnResults();
}

function renderReturnResults() {
  const box = $('#returnResults');
  const q = $('#returnSearch').value.trim();
  if (!q) {
    box.innerHTML = '<div class="empty">输入关键词开始查找商品</div>';
    return;
  }
  if (!state.rResults.length) {
    box.innerHTML = `<div class="empty">
        <div>没有匹配的商品</div>
        <button class="ghost small" data-quick-add="return" data-q="${escapeHtml(q)}">＋ 把「${escapeHtml(q)}」加进商品库</button>
      </div>`;
    bindEmptyQuickAdd(box, 'return');
    return;
  }
  box.innerHTML = state.rResults
    .map((it, i) => {
      const tables = (it.in_tables || []).map((k) => `<span class="badge ok">${escapeHtml(shortLabel(k))}</span>`).join('');
      return `
      <div class="result-item ${i === state.rActive ? 'active' : ''}" data-index="${i}">
        <div>
          <div class="result-name">${escapeHtml(it.name)}</div>
          <div class="result-sub"><span>${escapeHtml(it.barcode || '无条码')}</span>${tables}${it.custom ? '<span class="badge warn">自建</span>' : ''}</div>
        </div>
        <div class="result-price">${it.price == null ? '' : formatMoney(it.price)}</div>
      </div>`;
    })
    .join('');
  $$('.result-item', box).forEach((el) =>
    el.addEventListener('click', () => chooseReturnProduct(Number(el.dataset.index)))
  );
  animateRows(box, '.result-item');
}

$('#returnSearch').addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!state.rResults.length) return;
    const d = e.key === 'ArrowDown' ? 1 : -1;
    state.rActive = (state.rActive + d + state.rResults.length) % state.rResults.length;
    renderReturnResults();
  } else if (e.key === 'Enter') {
    e.preventDefault();
    if (state.rActive >= 0) chooseReturnProduct(state.rActive);
  } else if (e.key === 'Escape') {
    $('#returnSearch').value = '';
    state.rResults = [];
    renderReturnResults();
  }
});

function chooseReturnProduct(index) {
  const item = state.rResults[index];
  if (!item) return;
  state.rSelected = item;
  $('#returnName').textContent = item.name;
  $('#returnMeta').textContent = `条码 ${item.barcode || '—'} · 零售价 ${item.price == null ? '—' : formatMoney(item.price)}`;
  $('#returnQty').value = '';
  $('#returnPrice').value = item.price ?? '';
  $('#returnComposer').hidden = false;
  setSelectIfExists('#returnRegion', item.meta?.region);
  setSelectIfExists('#returnReason', item.meta?.reason);
  updateReturnAmount();
  setTimeout(() => $('#returnQty').focus(), 30);
}

/* 只在选项里确实存在时才选中，避免商品上次用的区域/原因被删掉后下拉框空转 */
function setSelectIfExists(sel, value) {
  const el = $(sel);
  if (!el || !value) return;
  if (Array.from(el.options).some((o) => o.value === value)) el.value = value;
}

function updateReturnAmount() {
  const qty = parseFloat($('#returnQty').value) || 0;
  const price = parseFloat($('#returnPrice').value) || 0;
  $('#returnAmount').value = qty && price ? moneyOf(qty, price).toFixed(2) : '';
}

$('#returnQty').addEventListener('input', updateReturnAmount);
$('#returnPrice').addEventListener('input', updateReturnAmount);
$('#returnQty').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    submitReturn();
  }
});
$('#returnCancel').addEventListener('click', resetReturnComposer);

function resetReturnComposer() {
  dropPendingNewInputs($('#returnComposer'));
  $('#returnComposer').hidden = true;
  state.rSelected = null;
}

$('#returnSubmit').addEventListener('click', () => submitReturn());
$('#returnRefresh').addEventListener('click', () => loadReturnList());

async function submitReturn() {
  const item = state.rSelected;
  if (!item) return;
  const qtyRaw = $('#returnQty').value;
  const qty = parseFloat(qtyRaw);
  if (!qtyRaw || !Number.isFinite(qty) || qty === 0) {
    toast('请填写数量', 'err');
    $('#returnQty').focus();
    return;
  }
  const price = parseFloat($('#returnPrice').value) || 0;
  state.draftReturns.push({
    barcode: item.barcode,
    name: item.name,
    qty,
    price,
    amount: moneyOf(qty, price),
    reason: $('#returnReason').value,
    region: $('#returnRegion').value,
  });
  renderDraftReturns();
  resetReturnComposer();
  $('#returnQty').value = '';
  $('#returnPrice').value = '';
  $('#returnAmount').value = '';
  const search = $('#returnSearch');
  search.focus();
  search.select(); // 全选上一件商品的码，直接打新码就覆盖，接着录下一条
  toast(`已加入待导出（${state.draftReturns.length} 条）`, 'ok', '核对完点「写入退货明细」');
}

/* ---------------- 待导出：每日退货（按区域分组排序） ---------------- */
function regionOrder() {
  return (state.data?.returns?.regions || []).map((r) => String(r || '').trim()).filter(Boolean);
}

function regionRank(region, order) {
  const r = String(region || '').trim();
  const i = order.indexOf(r);
  if (i !== -1) return i;
  return r ? order.length + 1 : order.length + 2; // 未配置的区域排后面，空区域垫底
}

function sortByRegion(items) {
  const order = regionOrder();
  return items
    .map((d, i) => ({ d, i, k: regionRank(d.region, order) }))
    .sort((a, b) => a.k - b.k || a.i - b.i)
    .map((x) => ({ d: x.d, i: x.i }));
}

function renderDraftReturns(animate = true) {
  const box = $('#returnDraftBox');
  const list = $('#returnDraftList');
  const total = state.draftReturns.length;
  $('#returnDraftCount').textContent = total;
  paintDraftQty();
  box.hidden = total === 0;
  if (!total) {
    list.innerHTML = '';
    return;
  }
  const reasons = state.data?.returns?.reasons || [];
  const regions = state.data?.returns?.regions || [];
  const rows = sortByRegion(state.draftReturns);
  let html = '';
  let n = 0;
  while (n < rows.length) {
    const key = String(rows[n].d.region || '').trim();
    let m = n;
    while (m < rows.length && String(rows[m].d.region || '').trim() === key) m += 1;
    const group = rows.slice(n, m);
    const sum = group.reduce((s, x) => s + (Number(x.d.amount) || 0), 0);
    html += `<div class="draft-group">
        <span class="dg-name">${escapeHtml(key || '未填区域')}</span>
        <span class="dg-meta">${group.length} 条</span>
        <span class="dg-sum">${escapeHtml(formatMoney(sum))}</span>
      </div>`;
    group.forEach(({ d, i }) => {
      html += `<div class="draft-item" data-idx="${i}">
        <div class="di-main">
          <div class="di-head">
            <span class="di-name">${escapeHtml(d.name)}</span>
            <input class="di-num di-amount" type="number" step="0.01" value="${Number(d.amount || 0).toFixed(2)}" data-edit="amount" title="金额；手改过就以你填的为准，再改数量或单价会按公式重算">
          </div>
          <div class="di-editrow">
            <label>数量<input class="di-num" type="number" step="any" value="${d.qty}" data-edit="qty"></label>
            <label>单价<input class="di-num" type="number" step="any" value="${d.price}" data-edit="price"></label>
            <select class="di-sel" data-edit="reason" title="退货原因，选项里没有就选最后一项自己填">${optionList(reasons, d.reason, '原因', true)}</select>
            <select class="di-sel" data-edit="region" title="区域，改完按区域重新分段；选项里没有就选最后一项自己填">${optionList(regions, d.region, '区域', true)}</select>
          </div>
        </div>
        <button class="di-x" data-draft-del="${i}" title="从待导出里删掉">×</button>
      </div>`;
    });
    n = m;
  }
  list.innerHTML = html;
  if (animate) animateRows(list, '.draft-item');
}

$('#returnDraftList').addEventListener('click', (e) => {
  const del = e.target.closest('[data-draft-del]');
  if (!del) return;
  state.draftReturns.splice(Number(del.dataset.draftDel), 1);
  renderDraftReturns();
});

/* 数量/单价/金额边打边存：改数量或单价就按公式重算金额 */
$('#returnDraftList').addEventListener('input', (e) => {
  const el = e.target.closest('input[data-edit]');
  if (!el) return;
  const d = state.draftReturns[draftIndexOf(el)];
  if (!d) return;
  const field = el.dataset.edit;
  const v = Number(el.value);
  if (!Number.isFinite(v)) return;
  if (field === 'amount') {
    d.amount = trunc2(v);
    d.amountManual = true;
    return;
  }
  if (field !== 'qty' && field !== 'price') return;
  d[field] = v;
  d.amount = moneyOf(d.qty, d.price);
  d.amountManual = false;
  const amt = el.closest('.di-main')?.querySelector('input[data-edit="amount"]');
  if (amt) amt.value = d.amount.toFixed(2);
  paintDraftQty(); // 改了数量，标题旁的总件数跟着走
});

/* 离开输入框 / 换下拉：只刷小计和分段，不重画整张清单（重画会把手里的输入框换掉） */
$('#returnDraftList').addEventListener('change', (e) => {
  const el = e.target.closest('[data-edit]');
  if (!el) return;
  const d = state.draftReturns[draftIndexOf(el)];
  if (!d) return;
  if (el.tagName === 'SELECT') {
    const field = el.dataset.edit;
    if (el.value === NEW_OPT) {
      // 清单里这条选「＋ 新增一项…」：输完存进选项列表，这一条也跟着改成新值
      askNewListValue(el, field === 'reason' ? 'reasons' : 'regions', (v) => {
        d[field] = v;
        renderDraftReturns(false);
      });
      return;
    }
    if (field === 'reason') {
      d.reason = el.value;
      return;
    }
    if (field === 'region') {
      d.region = el.value;
      renderDraftReturns(false); // 区域变了要重新分段排序
      return;
    }
    return;
  }
  if (field === 'qty' || field === 'price' || field === 'amount') paintDraftQty();
  refreshReturnSums();
});

/* 按当前 state 重算每段的小计与条数，不碰输入框 */
function refreshReturnSums() {
  const list = $('#returnDraftList');
  if (!list) return;
  let groupEl = null;
  let sum = 0;
  let count = 0;
  const flush = () => {
    if (!groupEl) return;
    const meta = groupEl.querySelector('.dg-meta');
    const val = groupEl.querySelector('.dg-sum');
    if (meta) meta.textContent = `${count} 条`;
    if (val) val.textContent = formatMoney(sum);
  };
  Array.from(list.children).forEach((el) => {
    if (el.classList.contains('draft-group')) {
      flush();
      groupEl = el;
      sum = 0;
      count = 0;
    } else if (el.classList.contains('draft-item')) {
      const d = state.draftReturns[Number(el.dataset.idx)];
      sum += Number(d?.amount) || 0;
      count += 1;
    }
  });
  flush();
}


async function commitDraftReturns() {
  if (!state.draftReturns.length) return;
  const btn = $('#returnDraftCommit');
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = '写入中…';
  const payload = {
    mode: 'return',
    date: state.date,
    // 按设置里的区域顺序排好再送进去，表格里就是按区域成段的
    items: sortByRegion(state.draftReturns).map(({ d }) => ({
      barcode: d.barcode,
      name: d.name,
      qty: d.qty,
      price: d.price,
      amount: d.amount,
      reason: d.reason,
      region: d.region,
    })),
  };
  const res = await api('/api/entry', { method: 'POST', body: JSON.stringify(payload) });
  btn.disabled = false;
  btn.textContent = label;
  if (!res || !res.ok) {
    toast('写入退货明细失败', 'err', (res?.errors || [res?.error || '']).join('；'));
    return;
  }
  const count = state.draftReturns.length;
  state.draftReturns = [];
  renderDraftReturns();
  const file = res.file || {};
  toast(`已写入退货明细 ${count} 条`, 'ok', `${(file.path || '').split('\\').pop()} · 共 ${file.rows || 0} 行`);
  await loadReturnList();
  await loadState();
}

$('#returnDraftCommit').addEventListener('click', commitDraftReturns);
$('#salesDraftCommit').addEventListener('click', commitDraftSales);
$('#salesDraftClear').addEventListener('click', () => {
  if (!state.draftSales.length) return;
  if (state.draftSales.length > 1 && !window.confirm(`清空待导出的 ${state.draftSales.length} 条？`)) return;
  state.draftSales = [];
  renderDraftSales();
  toast('待导出已清空');
});
$('#returnDraftClear').addEventListener('click', () => {
  if (!state.draftReturns.length) return;
  if (state.draftReturns.length > 1 && !window.confirm(`清空待导出的 ${state.draftReturns.length} 条？`)) return;
  state.draftReturns = [];
  renderDraftReturns();
  toast('待导出已清空');
});

$('#returnDate').addEventListener('change', async (e) => {
  state.date = e.target.value || todayStr();
  $('#salesDate').value = state.date;
  await loadState();
  await loadReturnList();
  toast(`日期切换为 ${state.date}`, '', '退货会写进该日期的退货明细表');
});

$('#returnReveal').addEventListener('click', () =>
  api('/api/reveal', {
    method: 'POST',
    body: JSON.stringify({ path: (state.data?.returns?.path || '').replace(/[^\\]+$/, '') }),
  })
);

/* ---------------- 每日活动 ---------------- */
const actDrop = $('#activityDrop');
const actFile = $('#activityFile');
let actBlobs = [];

actDrop.addEventListener('click', () => actFile.click());
actFile.addEventListener('change', () => {
  if (actFile.files) addActivityFiles(Array.from(actFile.files));
});

['dragenter', 'dragover'].forEach((ev) =>
  actDrop.addEventListener(ev, (e) => {
    e.preventDefault();
    actDrop.classList.add('drag');
  })
);
['dragleave', 'drop'].forEach((ev) =>
  actDrop.addEventListener(ev, (e) => {
    e.preventDefault();
    actDrop.classList.remove('drag');
  })
);
actDrop.addEventListener('drop', (e) => {
  const files = Array.from(e.dataTransfer?.files || []);
  if (files.length) addActivityFiles(files);
});

document.addEventListener('paste', (e) => {
  if (state.view !== 'activity') return;
  const items = e.clipboardData?.items || [];
  for (const it of items) {
    if (it.type && it.type.startsWith('image/')) {
      const f = it.getAsFile();
      if (f) {
        addActivityFiles([f]);
        e.preventDefault();
      }
      break;
    }
  }
});

function addActivityFiles(files) {
  for (const f of files) {
    if (!f.type || !f.type.startsWith('image/')) continue;
    actBlobs.push(f);
  }
  renderActivityThumbs();
}

function renderActivityThumbs() {
  const box = $('#activityThumbs');
  box.innerHTML = actBlobs
    .map(
      (f, i) => `<div class="thumb">
        <img src="${URL.createObjectURL(f)}" alt="海报${i + 1}" />
        <button class="thumb-x" data-del="${i}" title="移除">×</button>
      </div>`
    )
    .join('');
  $$('[data-del]', box).forEach((b) =>
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      actBlobs.splice(Number(b.dataset.del), 1);
      renderActivityThumbs();
    })
  );
  const n = actBlobs.length;
  $('#activityRun').disabled = n === 0;
  $('#activityStatus').textContent = n ? `已选择 ${n} 张海报` : '';
}

$('#activityRun').addEventListener('click', async () => {
  if (!actBlobs.length) return;
  const btn = $('#activityRun');
  btn.disabled = true;
  btn.textContent = '识别中…';
  $('#activityStatus').textContent = '正在识别海报，10 秒左右…';
  const fd = new FormData();
  actBlobs.forEach((f, i) => fd.append('files', f, f.name || `poster_${i + 1}.png`));
  const res = await api('/api/activity', { method: 'POST', body: fd });
  btn.disabled = false;
  btn.textContent = '开始识别';
  if (!res || !res.ok) {
    $('#activityStatus').textContent = '';
    toast('识别失败', 'err', res?.error || '');
    return;
  }
  state.actItems = (res.items || []).map((it) => ({
    include: !!(it.name || '').trim(),
    name: it.name || '',
    price: it.price || '',
    unit: it.unit || '',
    ok: !!it.ok,
    source: it.source || '',
    fixed: it.fixed || '',
    deduped: !!it.deduped,
    raw: {
      name: it.raw_name ?? it.name ?? '',
      price: it.raw_price ?? it.price ?? '',
      unit: it.raw_unit ?? it.unit ?? '',
    },
  }));
  state.actRaw = res.raw || [];
  $('#activityRaw').textContent = state.actRaw.join('\n') || '（无文本）';
  renderActivityItems();
  const need = state.actItems.filter((it) => !it.ok).length;
  const corrected = res.corrected || 0;
  $('#activityStatus').textContent =
    `识别到 ${state.actItems.length} 条${corrected ? ` · 记忆纠正 ${corrected} 条` : ''}${need ? ` · ${need} 条待核对` : ''}`;
  if (!state.actItems.length) {
    toast('没有识别到商品价格，请看原始文本', 'err');
    return;
  }
  if (need) {
    toast('识别完成，价格待核对', '', `${need} 条价格要对着海报核一下再复制`);
  } else {
    const ok = await copyText($('#activityOutput').value.trim());
    toast(ok ? '识别完成，已复制到剪贴板' : '识别完成', 'ok', `${state.actItems.length} 行`);
  }
});

$('#activityClear').addEventListener('click', () => {
  actBlobs = [];
  actFile.value = '';
  state.actItems = [];
  state.actRaw = [];
  $('#activityRaw').textContent = '';
  renderActivityThumbs();
  renderActivityItems();
});

$('#activityAddRow').addEventListener('click', () => {
  state.actItems.push({ include: true, name: '', price: '', unit: '', ok: true, source: '' });
  renderActivityItems();
});

$('#activityAll').addEventListener('change', (e) => {
  const on = e.target.checked;
  state.actItems.forEach((it) => (it.include = on));
  renderActivityItems();
});

function activityFlag(it) {
  if (it.fixed === 'all') return '<span class="flag on" title="按纠错记忆改好：名称 / 价格 / 单位">记</span>';
  if (it.fixed === 'name_unit') return '<span class="flag on" title="按纠错记忆改好：名称 / 单位（价格用本次识别值）">记</span>';
  if (it.fixed === 'name') return '<span class="flag on" title="按纠错记忆改好：名称">记</span>';
  if (it.deduped) return '<span class="flag" title="名称里已经带了价格，价格与单位不再重复输出">省</span>';
  return '';
}

function renderActivityItems() {
  const body = $('#activityTable tbody');
  $('#activityCount').textContent = String(state.actItems.length);
  if (!state.actItems.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty small">尚无识别结果</td></tr>';
    $('#activityOutput').value = '';
    $('#activityNeedCheck').textContent = '待核对 0 条';
    return;
  }
  body.innerHTML = state.actItems
    .map(
      (it, i) => `<tr class="${it.ok ? '' : 'row-warn'}${it.fixed ? ' row-fixed' : ''}">
        <td><input type="checkbox" data-i="${i}" data-k="include" ${it.include ? 'checked' : ''} /></td>
        <td><input data-i="${i}" data-k="name" value="${escapeHtml(it.name)}" placeholder="商品名称"${it.name ? '' : ' class="need-name"'} /></td>
        <td><input class="num-in" data-i="${i}" data-k="price" value="${escapeHtml(it.price)}" placeholder="价格" /></td>
        <td><input data-i="${i}" data-k="unit" value="${escapeHtml(it.unit)}" placeholder="单位" /></td>
        <td class="ta-c flag-cell">${activityFlag(it)}</td>
      </tr>`
    )
    .join('');
  $$('input', body).forEach((inp) =>
    inp.addEventListener('input', () => {
      const i = Number(inp.dataset.i);
      const k = inp.dataset.k;
      if (k === 'include') state.actItems[i].include = inp.checked;
      else {
        state.actItems[i][k] = inp.value;
        if (k === 'price') {
          state.actItems[i].ok = /^\d+(\.\d{1,2})?$/.test(inp.value.trim());
          inp.closest('tr').classList.toggle('row-warn', !state.actItems[i].ok);
        }
      }
      renderActivityOutput();
    })
  );
  $$('input[type="checkbox"]', body).forEach((inp) =>
    inp.addEventListener('change', () => {
      state.actItems[Number(inp.dataset.i)].include = inp.checked;
      renderActivityOutput();
    })
  );
  renderActivityOutput();
}

function activityLine(it) {
  return state.actTemplate
    .replace(/\{name\}/g, it.name || '')
    .replace(/\{price\}/g, it.price || '')
    .replace(/\{unit\}/g, it.unit || '')
    .replace(/\s+/g, ' ')
    .replace(/\s+([！!，,。：:])/g, '$1')
    .trim();
}

function renderActivityOutput() {
  const picked = state.actItems.filter((it) => it.include && (it.name || '').trim());
  $('#activityOutput').value = picked.map(activityLine).join('\n');
  const need = picked.filter((it) => !it.ok).length;
  $('#activityNeedCheck').textContent = `待核对 ${need} 条`;
}

/* ---------------- 纠错记忆：把这次手改的地方记下来 ---------------- */
const memNorm = (v) => String(v || '').replace(/\s+/g, '');

async function learnActivityFixes(silent = false) {
  const pairs = [];
  state.actItems.forEach((it) => {
    const raw = it.raw || {};
    if (
      memNorm(it.name) === memNorm(raw.name) &&
      memNorm(it.price) === memNorm(raw.price) &&
      memNorm(it.unit) === memNorm(raw.unit)
    ) {
      return;
    }
    pairs.push({
      raw: { name: raw.name, price: raw.price, unit: raw.unit },
      fixed: { name: it.name, price: it.price, unit: it.unit },
    });
  });
  if (!pairs.length) {
    if (!silent) toast('这次没有改动', '', '改完名称 / 价格 / 单位再点，才会记住');
    return 0;
  }
  const res = await api('/api/ocr/learn', { method: 'POST', body: JSON.stringify({ pairs }) });
  if (!res || !res.ok) {
    toast('记住失败', 'err', res?.error || '');
    return 0;
  }
  state.actItems.forEach((it) => {
    it.raw = { name: it.name, price: it.price, unit: it.unit };
  });
  toast(`已记住 ${res.learned} 处改动`, 'ok', `下次识别出同样的原文会自动改好 · 已有 ${res.total} 条记忆`);
  return res.learned;
}

/* ---------------- 设置页：OCR 纠错记忆 ---------------- */
let memRows = [];

async function loadOcrMemory() {
  const box = $('#ocrMemList');
  if (!box) return;
  const res = await api('/api/ocr/memory');
  memRows = (res && res.items) || [];
  $('#ocrMemCount').textContent = `${memRows.length} 条`;
  if (!memRows.length) {
    box.innerHTML = '<p class="tiny">还没有记忆。在「每日活动」里手改几条再点「记住改动」（或直接复制，会自动记）。</p>';
    return;
  }
  box.innerHTML = memRows
    .map((m) => {
      const rawPrice = [m.raw_price && `${m.raw_price}`, m.raw_unit].filter(Boolean).join(' ');
      const fixPrice = [m.price, m.unit].filter(Boolean).join(' ');
      return `<div class="mem-item">
        <div class="mem-side">
          <div class="mem-name">${escapeHtml(m.raw_name || '—')}</div>
          <div class="mem-meta">${escapeHtml(rawPrice || '价格随活动变')}</div>
        </div>
        <div class="mem-arrow">→</div>
        <div class="mem-side">
          <div class="mem-name">${escapeHtml(m.name || '（清掉名称）')}</div>
          <div class="mem-meta">${escapeHtml(fixPrice || '不输出价格')}</div>
        </div>
        <div class="mem-hit">${m.hits ? `用 ${m.hits} 次` : '未用上'}</div>
        <button class="link" data-mem-del="${m.id}">删除</button>
      </div>`;
    })
    .join('');
  $$('[data-mem-del]', box).forEach((btn) =>
    btn.addEventListener('click', async () => {
      const rs = await api('/api/ocr/memory/delete', {
        method: 'POST',
        body: JSON.stringify({ ids: [Number(btn.dataset.memDel)] }),
      });
      if (rs && rs.ok) loadOcrMemory();
      else toast('删除失败', 'err');
    })
  );
}

$('#ocrMemRefresh').addEventListener('click', () => loadOcrMemory());
$('#ocrMemClear').addEventListener('click', async () => {
  if (!memRows.length) {
    toast('还没有记忆');
    return;
  }
  if (!window.confirm(`清空全部 ${memRows.length} 条纠错记忆？`)) return;
  const res = await api('/api/ocr/memory/clear', { method: 'POST', body: '{}' });
  if (res && res.ok) {
    toast('已清空纠错记忆', 'ok');
    loadOcrMemory();
  } else {
    toast('清空失败', 'err');
  }
});

$('#activityCopy').addEventListener('click', async () => {
  const text = $('#activityOutput').value.trim();
  if (!text) {
    toast('没有可复制的内容', 'err');
    return;
  }
  const ok = await copyText(text);
  toast(ok ? '已复制到剪贴板' : '复制失败，请手动选择复制', ok ? 'ok' : 'err', `${text.split('\n').length} 行`);
  await learnActivityFixes(true);
});

$('#activityMemorize').addEventListener('click', () => learnActivityFixes(false));

$('#activityTemplate').addEventListener('change', (e) => {
  state.actTemplate = e.target.value || '{name}{price}{unit}！';
  renderActivityOutput();
});

$('#activitySaveTemplate').addEventListener('click', async () => {
  state.actTemplate = $('#activityTemplate').value || '{name}{price}{unit}！';
  const res = await api('/api/config', {
    method: 'POST',
    body: JSON.stringify({ activity: { template: state.actTemplate } }),
  });
  if (res) toast('已保存输出格式', 'ok', state.actTemplate);
});

/* ---------------- 自建商品：搜不到时自己补一件（不进档案表） ---------------- */
function quickAddHtml(scope, prefill = {}) {
  return `
  <form class="quick-add" data-scope="${scope}" autocomplete="off">
    <div class="qa-grid">
      <label class="qa-field">商品名称
        <input name="name" maxlength="60" required value="${escapeHtml(prefill.name || '')}" placeholder="比如：散装花生">
      </label>
      <label class="qa-field">条码（可空）
        <input name="barcode" maxlength="40" value="${escapeHtml(prefill.barcode || '')}" placeholder="没有就空着">
      </label>
      <label class="qa-field">零售价
        <input name="price" type="number" step="0.01" min="0" placeholder="0.00">
      </label>
    </div>
    <div class="qa-actions">
      <button type="submit" class="primary small">保存并选中</button>
      <button type="button" class="ghost small" data-qa-cancel>取消</button>
    </div>
    <p class="tiny">自建商品只存在本机库里，不写回商品档案表格，换表也在。</p>
  </form>`;
}

async function saveQuickAdd(form) {
  const scope = form.dataset.scope;
  const fd = new FormData(form);
  const payload = {
    name: String(fd.get('name') || '').trim(),
    barcode: String(fd.get('barcode') || '').trim(),
    price: String(fd.get('price') || '').trim(),
  };
  if (!payload.name) {
    toast('先填商品名称', 'err');
    form.querySelector('input[name="name"]')?.focus();
    return;
  }
  const btn = form.querySelector('button[type="submit"]');
  btn.disabled = true;
  btn.textContent = '保存中…';
  const res = await api('/api/products/custom', { method: 'POST', body: JSON.stringify(payload) });
  btn.disabled = false;
  btn.textContent = '保存并选中';
  if (!res || !res.ok) {
    toast('没能加进商品库', 'err', res?.error || '');
    return;
  }
  const item = res.item;
  toast(`已加进商品库：${item.name}`, 'ok', '不写回档案表 · 换表也在');
  if (scope === 'sales') {
    $('#salesSearch').value = item.name;
    await doSalesSearch(item.name);
    pickByItem(item, 'sales');
  } else if (scope === 'return') {
    $('#returnSearch').value = item.name;
    await doReturnSearch(item.name);
    pickByItem(item, 'return');
  } else {
    form.remove();
    await loadCustomProducts();
  }
}

function bindQuickAdd(box) {
  const form = box.querySelector('form.quick-add');
  if (!form) return;
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    saveQuickAdd(form);
  });
  form.querySelector('[data-qa-cancel]')?.addEventListener('click', () => {
    const scope = form.dataset.scope;
    if (scope === 'sales') renderSalesResults();
    else if (scope === 'return') renderReturnResults();
    else {
      form.remove();
      loadCustomProducts();
    }
  });
}

/* 空结果里放一个「把这段字加进商品库」的按钮，点开就地填表 */
function bindEmptyQuickAdd(box, scope) {
  const btn = box.querySelector('[data-quick-add]');
  if (!btn) return;
  btn.addEventListener('click', () => {
    const q = btn.dataset.q || '';
    const digits = /^[\d\s-]{4,}$/.test(q);
    box.innerHTML = quickAddHtml(scope, { name: digits ? '' : q, barcode: digits ? q.trim() : '' });
    const form = box.querySelector('form.quick-add');
    bindQuickAdd(box);
    (form.querySelector('input[name="name"]:not([value=""])') || form.querySelector('input[name="name"]'))?.focus();
  });
}

/* 存完自动选中刚加的那件（先在当前表内结果里找，再找「不在本表」那批） */
function pickByItem(item, scope) {
  const same = (a) => a && a.name === item.name && (a.barcode || '') === (item.barcode || '');
  if (scope === 'sales') {
    let i = state.results.findIndex(same);
    if (i >= 0) return chooseSalesProduct(i, false);
    i = state.extra.findIndex(same);
    if (i >= 0) return chooseSalesProduct(i, true);
  } else {
    const i = state.rResults.findIndex(same);
    if (i >= 0) chooseReturnProduct(i);
  }
}

async function loadCustomProducts() {
  const body = $('#customTable tbody');
  if (!body) return;
  const res = await api('/api/products/custom');
  const items = res?.items || [];
  const pill = $('#customCount');
  if (pill) pill.textContent = `${items.length} 条`;
  body.innerHTML = items.length
    ? items
        .map(
          (it) => `<tr>
        <td>${escapeHtml(it.name)}</td>
        <td>${escapeHtml(it.barcode || '—')}</td>
        <td class="num">${it.price == null ? '—' : formatMoney(it.price)}</td>
        <td class="tiny">${escapeHtml(it.created_at || '')}</td>
        <td class="ta-r"><button class="ghost small" data-del-custom="${it.id}">删除</button></td>
      </tr>`
        )
        .join('')
    : '<tr><td colspan="5" class="empty small">还没有自建商品；在销售或退货页搜不到商品时，直接在那里加</td></tr>';
  $$('[data-del-custom]', body).forEach((b) =>
    b.addEventListener('click', async () => {
      const name = b.closest('tr')?.querySelector('td')?.textContent || '这条';
      if (!window.confirm(`从自建商品里删掉「${name}」？`)) return;
      const r = await api(`/api/products/custom/${b.dataset.delCustom}`, { method: 'DELETE' });
      if (r?.ok) {
        toast('已从自建商品里删掉', '', name);
        await loadCustomProducts();
      } else {
        toast('删除失败', 'err', r?.error || '');
      }
    })
  );
}

$('#addCustomBtn')?.addEventListener('click', () => {
  const slot = $('#customAddSlot');
  if (!slot) return;
  if (slot.querySelector('form.quick-add')) {
    slot.querySelector('input[name="name"]')?.focus();
    return;
  }
  slot.innerHTML = quickAddHtml('products');
  bindQuickAdd(slot);
  slot.querySelector('input[name="name"]')?.focus();
});

/* ---------------- 商品资料 ---------------- */
let productTimer = null;
$('#productSearch').addEventListener('input', (e) => {
  clearTimeout(productTimer);
  const q = e.target.value.trim();
  if (!q) {
    $('#productTable tbody').innerHTML = '<tr><td colspan="4" class="empty small">输入关键词查询</td></tr>';
    return;
  }
  productTimer = setTimeout(async () => {
    const res = await api(`/api/products?q=${encodeURIComponent(q)}&limit=60`);
    const rows = (res?.items || []).map(
      (it) => `<tr>
        <td>${escapeHtml(it.name)}${it.custom ? ' <span class="badge warn">自建</span>' : ''}</td>
        <td>${escapeHtml(it.barcode || '—')}</td>
        <td class="num">${it.price == null ? '—' : formatMoney(it.price)}</td>
        <td>${
          it.custom
            ? '<span class="tiny">自建商品（不在档案表）</span>'
            : (it.in_tables || []).map((k) => `<span class="badge ok">${escapeHtml(shortLabel(k))}</span>`).join(' ') ||
              '<span class="tiny">不在销售表</span>'
        }</td>
      </tr>`
    );
    $('#productTable tbody').innerHTML =
      rows.join('') || '<tr><td colspan="4" class="empty small">没有匹配的商品</td></tr>';
  }, 140);
});

$('#reimportBtn').addEventListener('click', async () => {
  $('#reimportBtn').disabled = true;
  $('#reimportBtn').textContent = '重建中…';
  const res = await api('/api/products/import', { method: 'POST', body: JSON.stringify({}) });
  $('#reimportBtn').disabled = false;
  $('#reimportBtn').textContent = '按商品档案重建库';
  if (res?.ok) {
    toast(`建库完成，共 ${res.imported} 条商品`, 'ok', res.source);
    await loadState();
  } else {
    toast('建库失败', 'err', res?.error || '');
  }
});

function buildTablePick() {
  const box = $('#tablePick');
  if (!state.data) return;
  box.innerHTML = (state.data.tables || [])
    .filter((t) => t.enabled)
    .map((t) => `<button class="seg ${state.tablePick === t.key ? 'active' : ''}" data-t="${t.key}">${escapeHtml(shortLabel(t.key))}</button>`)
    .join('');
  $$('button', box).forEach((b) =>
    b.addEventListener('click', () => {
      state.tablePick = b.dataset.t;
      buildTablePick();
      loadSheetRows();
    })
  );
  if (!state.tablePick && state.data.tables.length) state.tablePick = state.data.tables[0].key;
}

async function loadSheetRows() {
  if (!state.data) return;
  buildTablePick();
  if (!state.tablePick) return;
  const res = await api(`/api/table/${state.tablePick}/rows?date=${state.date}`);
  const rows = res?.rows || [];
  if (res?.error) {
    $('#sheetTable tbody').innerHTML = `<tr><td colspan="4" class="empty small">${escapeHtml(res.error)}</td></tr>`;
    return;
  }
  $('#sheetTable tbody').innerHTML =
    rows
      .map(
        (r, i) => `<tr>
        <td class="idx" title="Excel 里的第 ${r.row} 行（第 1 行是表头）">${i + 1}</td>
        <td>${escapeHtml(r.name)}</td>
        <td>${escapeHtml(r.barcode || '—')}</td>
        <td class="num">${r.today == null ? '' : r.today}</td>
      </tr>`
      )
      .join('') || '<tr><td colspan="4" class="empty small">该表暂无数据</td></tr>';
}

/* ---------------- 设置：退货原因 / 区域列表 ---------------- */
const LIST_META = {
  reasons: { chips: '#chipsReasons', newInput: '#newReason', addBtn: '#addReason', count: '#reasonCount', label: '退货原因' },
  regions: { chips: '#chipsRegions', newInput: '#newRegion', addBtn: '#addRegion', count: '#regionCount', label: '退货区域' },
};

function renderListEditors() {
  const r = state.data?.returns || {};
  state.lists.reasons = [...(r.reasons || [])];
  state.lists.regions = [...(r.regions || [])];
  drawChips('reasons');
  drawChips('regions');
}

function drawChips(kind) {
  const meta = LIST_META[kind];
  const box = $(meta.chips);
  if (!box) return;
  const list = state.lists[kind];
  box.innerHTML =
    list
      .map(
        (x, i) => `<span class="chip">${escapeHtml(x)}<button class="chip-x" data-kind="${kind}" data-i="${i}" title="删除「${escapeHtml(x)}」">×</button></span>`
      )
      .join('') || '<span class="tiny">还没有选项，至少加一项</span>';
  $(meta.count).textContent = `${list.length} 项`;
  $$('.chip-x', box).forEach((b) =>
    b.addEventListener('click', () => removeListItem(b.dataset.kind, Number(b.dataset.i)))
  );
}

async function persistList(kind) {
  const res = await api('/api/config', {
    method: 'POST',
    body: JSON.stringify({ returns: { [kind]: state.lists[kind] } }),
  });
  if (!res || res.error) {
    toast('列表保存失败', 'err', res?.error || '');
    return false;
  }
  await loadState();
  toast(`${LIST_META[kind].label}已保存`, 'ok', state.lists[kind].join(' · '));
  return true;
}

async function addListItem(kind) {
  const meta = LIST_META[kind];
  const inp = $(meta.newInput);
  const v = inp.value.trim();
  if (!v) {
    inp.focus();
    return;
  }
  if (state.lists[kind].includes(v)) {
    toast(`「${v}」已经在列表里`, 'err');
    inp.select();
    return;
  }
  state.lists[kind].push(v);
  inp.value = '';
  await persistList(kind);
  inp.focus();
}

async function removeListItem(kind, i) {
  if (state.lists[kind].length <= 1) {
    toast('至少要保留一项', 'err', '否则「每日退货」里会没有可选内容');
    return;
  }
  state.lists[kind].splice(i, 1);
  await persistList(kind);
}

Object.entries(LIST_META).forEach(([kind, meta]) => {
  $(meta.addBtn).addEventListener('click', () => addListItem(kind));
  $(meta.newInput).addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      addListItem(kind);
    }
  });
});

$('#fillKnownRegions').addEventListener('click', async () => {
  const known = state.data?.returns?.known_regions || [];
  const add = known.filter((x) => x && !state.lists.regions.includes(x));
  if (!add.length) {
    toast('没有新的历史区域', '', known.length ? `已收录 ${known.length} 个` : '退货表里还没有区域记录');
    return;
  }
  state.lists.regions.push(...add);
  await persistList('regions');
});

/* ---------------- 设置 ---------------- */
function fillSettings() {
  const cfg = state.data?.config;
  if (!cfg) return;
  $('#cfgProducts').value = cfg.products.path;
  $('#cfgProductsSheet').value = cfg.products.sheet;
  $('#cfgProductsHeader').value = cfg.products.header_row;
  $('#cfgProductsBarcode').value = cfg.products.barcode_col;
  $('#cfgProductsName').value = cfg.products.name_col;
  $('#cfgProductsPrice').value = cfg.products.price_col;
  $('#cfgOtherPath').value = cfg.tables.other.path;
  $('#cfgOtherSheet').value = cfg.tables.other.sheet_pattern;
  $('#cfgCigPath').value = cfg.tables.cigarette.path;
  $('#cfgCigSheet').value = cfg.tables.cigarette.sheet_pattern;
  $('#cfgReturnTpl').value = cfg.returns.template;
  $('#cfgReturnDir').value = cfg.returns.output_dir;
  $('#cfgReturnName').value = cfg.returns.filename;
  $('#cfgSign').value = String(cfg.tables.other.qty_sign ?? -1);
  $('#cfgActivityTemplate').value = (cfg.activity && cfg.activity.template) || '{name}{price}{unit}！';
  $('#cfgMonth').value = state.data.month;
  renderListEditors();
  syncFieldTitles();
}

function syncFieldTitles() {
  $$('#view-settings .field input').forEach((el) => {
    el.title = el.value ? el.value : (el.placeholder || '');
  });
}

$('#view-settings').addEventListener('input', (e) => {
  if (e.target && e.target.tagName === 'INPUT') e.target.title = e.target.value;
});

async function saveSettings() {
  const sign = parseInt($('#cfgSign').value, 10) || -1;
  const patch = {
    products: {
      path: $('#cfgProducts').value.trim(),
      sheet: $('#cfgProductsSheet').value.trim(),
      header_row: parseInt($('#cfgProductsHeader').value, 10) || 1,
      barcode_col: $('#cfgProductsBarcode').value.trim() || 'B',
      name_col: $('#cfgProductsName').value.trim() || 'C',
      price_col: $('#cfgProductsPrice').value.trim() || 'D',
    },
    tables: {
      other: { path: $('#cfgOtherPath').value.trim(), sheet_pattern: $('#cfgOtherSheet').value.trim(), qty_sign: sign },
      cigarette: { path: $('#cfgCigPath').value.trim(), sheet_pattern: $('#cfgCigSheet').value.trim(), qty_sign: sign },
    },
    returns: {
      template: $('#cfgReturnTpl').value.trim(),
      output_dir: $('#cfgReturnDir').value.trim(),
      filename: $('#cfgReturnName').value.trim(),
      reasons: state.lists.reasons,
      regions: state.lists.regions,
    },
    activity: { template: $('#cfgActivityTemplate').value.trim() || '{name}{price}{unit}！' },
  };
  const res = await api('/api/config', { method: 'POST', body: JSON.stringify(patch) });
  if (res) {
    state.actTemplate = res.activity?.template || state.actTemplate;
    toast('设置已保存', 'ok');
    await loadState();
  }
}

$('#saveSettings').addEventListener('click', saveSettings);

/* 路径字段：调后端弹系统对话框选文件 / 文件夹（浏览器拿不到本地完整路径） */
$$('#view-settings .pick').forEach((btn) =>
  btn.addEventListener('click', async () => {
    const input = $('#' + btn.dataset.target);
    if (!input) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '…';
    try {
      const res = await api('/api/pick', {
        method: 'POST',
        body: JSON.stringify({
          kind: btn.dataset.pick || 'file',
          title: btn.dataset.title || '选择文件',
          start: input.value.trim(),
        }),
      });
      if (!res) return;
      if (res.cancelled) return;
      if (!res.ok) {
        toast('没有选出路径', 'err', res.error || '');
        return;
      }
      input.value = res.path;
      input.title = res.path;
      await saveSettings();
      toast('已选择并保存', 'ok', res.path);
    } catch (e) {
      toast('没有选出路径', 'err', String((e && e.message) || e));
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  })
);

$$('[data-make-month]').forEach((btn) =>
  btn.addEventListener('click', async () => {
    const month = parseInt($('#cfgMonth').value, 10);
    if (!month) return;
    btn.disabled = true;
    const res = await api('/api/month-sheet', {
      method: 'POST',
      body: JSON.stringify({ table: btn.dataset.makeMonth, month }),
    });
    btn.disabled = false;
    if (res?.ok) {
      toast(`已生成表页「${res.sheet}」`, 'ok', `来源：${res.source} · 已结转上期库存`);
      await loadState();
    } else {
      toast('生成失败', 'err', res?.error || '');
    }
  })
);

$('#revealData').addEventListener('click', () => api('/api/reveal', { method: 'POST', body: JSON.stringify({ kind: 'data' }) }));
$('#revealBackup').addEventListener('click', () =>
  api('/api/reveal', { method: 'POST', body: JSON.stringify({ kind: 'backup' }) })
);
$('#revealDesktop').addEventListener('click', () =>
  api('/api/reveal', { method: 'POST', body: JSON.stringify({ kind: 'desktop' }) })
);

/* ---------------- 首次引导 ---------------- */
const OB_STEPS = [
  {
    key: 'products', kind: 'file', name: '商品档案', tag: '必需',
    desc: '商品库只认这一张表：条码、名称、售价都从它读。选完就能按它建库，搜索框才有东西可搜。',
    build: (p) => ({ products: { path: p } }), get: (c) => (c.products && c.products.path) || '',
  },
  {
    key: 'other', kind: 'file', name: '其他物品库存销量表',
    desc: '记销售、记入库都往这张表里写，写进「今天」对应的那一列。',
    build: (p) => ({ tables: { other: { path: p } } }), get: (c) => (c.tables && c.tables.other && c.tables.other.path) || '',
  },
  {
    key: 'cigarette', kind: 'file', name: '香烟每日销售记录表',
    desc: '香烟单独一张表，按月分表页，比如「12月香烟每日销售汇总表」。',
    build: (p) => ({ tables: { cigarette: { path: p } } }), get: (c) => (c.tables && c.tables.cigarette && c.tables.cigarette.path) || '',
  },
  {
    key: 'template', kind: 'file', name: '退货明细模板',
    desc: '每天新建的退货明细照它的样式来：表头、区域行、合计行都抄。拿以前某一天的表当模板就行，比如 12.01退货明细.xlsx。',
    build: (p) => ({ returns: { template: p } }), get: (c) => (c.returns && c.returns.template) || '',
  },
  {
    key: 'outdir', kind: 'dir', name: '退货明细输出目录',
    desc: '每天生成的「月.日退货明细.xlsx」存到这个文件夹，选表格所在这层目录就行。',
    build: (p) => ({ returns: { output_dir: p } }), get: (c) => (c.returns && c.returns.output_dir) || '',
  },
];

let obIndex = 0;
let obSaving = false;

function obCfg() {
  return state.data && state.data.config;
}

function obPad(n) {
  return String(n).padStart(2, '0');
}

function renderOnboard() {
  const cfg = obCfg();
  if (!cfg) return;
  const total = OB_STEPS.length;
  const finish = obIndex >= total;
  const cur = finish ? null : OB_STEPS[obIndex];

  $('#obDots').innerHTML = OB_STEPS.map((s, i) => {
    const cls = i < obIndex ? 'done' : (i === obIndex ? 'cur' : '');
    return `<i class="ob-dot ${cls}" title="${escapeHtml(s.name)}"></i>`;
  }).join('');
  $('#obStep').textContent = finish ? '收尾' : `${obPad(obIndex + 1)} / ${obPad(total)}`;

  if (finish) {
    $('#obTitle').textContent = '这几张表认下来了';
    $('#obDesc').textContent = '下面是现在记着的路径。哪一项选错了，点那一行就能改；也可以直接开始使用，以后在「设置 → 表格路径」里改。';
    $('#obSlot').hidden = true;
    $('#obPickWrap').hidden = true;
    $('#obSum').hidden = false;
    $('#obSum').innerHTML = OB_STEPS.map((s, i) => {
      const p = s.get(cfg) || '';
      return `<button class="ob-sum-row${p ? ' done' : ''}" data-ob-jump="${i}">
        <span class="ob-sum-k">${escapeHtml(s.name)}</span>
        <span class="ob-sum-v">${escapeHtml(p || '未选择')}</span>
      </button>`;
    }).join('');
    $('#obPrev').hidden = false;
    $('#obSkip').hidden = true;
    $('#obNext').textContent = '开始使用';
    $('#obTip').textContent = '开始使用后会接着走一遍「使用指引」，五个页面各干什么一目了然。';
  } else {
    const val = cur.get(cfg) || '';
    $('#obTitle').innerHTML = `${escapeHtml(cur.name)}${cur.tag ? `<span class="ob-tag">${cur.tag}</span>` : ''}`;
    $('#obDesc').textContent = cur.desc;
    $('#obSlot').hidden = false;
    $('#obPickWrap').hidden = false;
    $('#obSum').hidden = true;
    $('#obVal').textContent = val || '还没选，点下面的按钮挑一个';
    $('#obVal').classList.toggle('empty', !val);
    $('#obVal').title = val || '';
    const isDir = cur.kind === 'dir';
    $('#obPick').textContent = isDir ? (val ? '换一个文件夹…' : '选择文件夹…') : (val ? '换一个文件…' : '选择文件…');
    $('#obPickTip').textContent = isDir
      ? '会弹出系统的文件夹选择框，选完自动进下一项。'
      : '会弹出系统的文件选择框，选完自动进下一项。';
    $('#obPrev').hidden = obIndex === 0;
    $('#obSkip').hidden = false;
    $('#obNext').textContent = '下一步';
    $('#obTip').textContent = obIndex === 0
      ? '商品档案是必需项；其余四项可以跳过，之后在「设置 → 表格路径」里补。'
      : '这一项没准备好也可以先跳过，随时能在设置里补。';
  }

  const count = (state.data && state.data.products && state.data.products.count) || 0;
  const chosen = !!(cfg.products && cfg.products.path);
  $('#obBuild').hidden = !(finish && chosen && count === 0);
}

function gotoOb(i) {
  obIndex = Math.max(0, Math.min(OB_STEPS.length, i));
  renderOnboard();
}

function openOnboard() {
  const cfg = obCfg() || {};
  const firstUnset = OB_STEPS.findIndex((s) => !(s.get(cfg) || ''));
  obIndex = firstUnset < 0 ? OB_STEPS.length : firstUnset;
  renderOnboard();
  $('#onboard').hidden = false;
  document.body.classList.add('ob-open');
  if (canAnimate()) {
    G.fromTo('.ob-card', { y: 14, opacity: 0 }, { y: 0, opacity: 1, duration: .32, ease: 'power2.out', clearProps: 'transform,opacity' });
    setTimeout(() => G.set('.ob-card', { clearProps: 'transform,opacity' }), 900);
  }
  $('#obPick').focus();
}

async function closeOnboard(withTour) {
  $('#onboard').hidden = true;
  document.body.classList.remove('ob-open');
  const res = await api('/api/config', { method: 'POST', body: JSON.stringify({ ui: { onboarded: true } }) });
  if (res && !res.error && state.data) state.data.config = res;
  if (withTour) setTimeout(() => maybeTour(), 240);
}

function maybeOnboard() {
  const cfg = obCfg();
  if (!cfg) return false;
  const seen = !!(cfg.ui && cfg.ui.onboarded);
  if (seen) return false;
  openOnboard();
  return true;
}

$('#obPick').addEventListener('click', async () => {
  const cur = OB_STEPS[obIndex];
  if (!cur || obSaving) return;
  const btn = $('#obPick');
  const label = btn.textContent;
  obSaving = true;
  btn.disabled = true;
  btn.textContent = '等你选…';
  try {
    const cfg = obCfg() || {};
    const res = await api('/api/pick', {
      method: 'POST',
      body: JSON.stringify({
        kind: cur.kind,
        title: cur.kind === 'dir' ? '选择退货明细输出目录' : `选择${cur.name}`,
        start: cur.get(cfg) || '',
      }),
    });
    if (!res || res.error) {
      toast('没能打开选择框', 'err', (res && res.error) || '');
      return;
    }
    if (res.cancelled || !res.path) return;
    const saved = await api('/api/config', { method: 'POST', body: JSON.stringify(cur.build(res.path)) });
    if (!saved || saved.error) {
      toast('路径没存上', 'err', (saved && saved.error) || '');
      return;
    }
    if (state.data) state.data.config = saved;
    fillSettings();
    toast(`已记下：${cur.name}`, 'ok', res.path);
    gotoOb(obIndex + 1);
  } finally {
    obSaving = false;
    btn.disabled = false;
    btn.textContent = label;
  }
});

$('#obNext').addEventListener('click', () => {
  if (obIndex >= OB_STEPS.length) {
    closeOnboard(true);
    return;
  }
  gotoOb(obIndex + 1);
});

$('#obPrev').addEventListener('click', () => gotoOb(obIndex - 1));
$('#obSkip').addEventListener('click', () => gotoOb(obIndex + 1));

$('#obSum').addEventListener('click', (e) => {
  const row = e.target.closest('[data-ob-jump]');
  if (!row) return;
  gotoOb(parseInt(row.dataset.obJump, 10) || 0);
});

$('#obBuildBtn').addEventListener('click', async () => {
  const btn = $('#obBuildBtn');
  btn.disabled = true;
  btn.textContent = '正在读表…';
  try {
    const res = await api('/api/products/import', { method: 'POST', body: JSON.stringify({}) });
    if (!res || !res.ok) {
      toast('建库失败', 'err', (res && res.error) || '');
      return;
    }
    toast('商品库已建好', '', `导入 ${res.imported} 条 · ${res.source}`);
    await loadState();
    renderOnboard();
  } finally {
    btn.disabled = false;
    btn.textContent = '按商品档案建库';
  }
});

$('#obLater').addEventListener('click', () => closeOnboard(false));
$('#openOnboard').addEventListener('click', () => openOnboard());

// 键盘：←/→ 翻项，Esc 关掉
document.addEventListener('keydown', (e) => {
  if ($('#onboard').hidden) return;
  if (e.key === 'ArrowRight') { e.preventDefault(); gotoOb(obIndex + 1); }
  else if (e.key === 'ArrowLeft') { e.preventDefault(); gotoOb(obIndex - 1); }
  else if (e.key === 'Escape') { e.preventDefault(); closeOnboard(false); }
});

/* ---------------- 使用指引（逐页走流程） ---------------- */
const TOUR_STEPS = [
  { view: 'sales', sel: '.sidebar', title: '左边这五个，就是一天的全部动作',
    body: '01 每日销售 · 02 每日退货 · 03 每日活动 · 04 商品资料 · 05 设置。红条标着当前在哪一页，点一下就能切。' },
  { view: 'sales', sel: '#salesMode', title: '先定这次是「记销售」还是「记入库」',
    body: '同一个搜索框，两个模式写进同一张表的不同列：销售记负数、入库记正数。左边的日期决定写进哪一天。' },
  { view: 'sales', sel: '#salesSearch', title: '搜商品：名称、条码，或条码后四位',
    body: '打两三个字就出候选，回车选定第一条。条码记不全就只打最后四位，比如 2120。' },
  { view: 'sales', sel: '.search-panel', title: '选定后在这一块填数量',
    body: '数量回车 → 进「待导出」清单，不会立刻往表里写。单价、写进哪张表哪一列都会自动带出来。' },
  { view: 'sales', sel: '.status-panel', title: '这里随时知道今天填到哪了',
    body: '两张表各有多少行、今天那一列填了没有、这一批录了几条，都在这儿。' },
  { view: 'sales', title: '核对完，再一起写进表',
    body: '「待导出」里可以逐条删；点「写入表格」时一次性写进去，写前自动备份。同一天同一商品会累加，不会覆盖。' },
  { view: 'returns', sel: '#returnSearch', title: '退货：一样的搜法',
    body: '选定商品后填数量、单价，再选原因和区域，金额自己算。' },
  { view: 'returns', sel: '.grid-entry > aside', title: '右边就是当天退货表的内容',
    body: '区域列会按区域自动分段合并；没在设置里登记的区域排最后，合计金额在底下。' },
  { view: 'returns', title: '攒一批，再写一次',
    body: '每条点「加入待导出」；攒够点「写入退货明细」——当天表只建一次，再写就续在后面，区域也会重新排序。' },
  { view: 'activity', sel: '#activityDrop', title: '活动海报：拖进来或点着选',
    body: '可以多张。点「开始识别」后，黄底价签会被单独切出来放大再认，避免把「超低价」这类促销语当成商品。' },
  { view: 'activity', sel: '#activityTable', title: '逐行核对，第 5 列告诉你要不要动手',
    body: '「记」= 套用过纠错记忆，「省」= 名称里已经带了价格。手改过的行点「记住改动」，下次同样的原文自动改好。' },
  { view: 'activity', sel: '#activityCopy', title: '复制出来的就是最终文案',
    body: '按 {name}{price}{unit}！ 拼好，粘贴到群里就是一条条；格式在设置 → 录入规则里改。' },
  { view: 'products', sel: '#productSearch', title: '底档：六万多条随查',
    body: '名称、条码都能模糊搜，还会标出这个商品在哪张表里。下面「表内商品」用来看今天哪些行已经有数。' },
  { view: 'products', sel: '#reimportBtn', title: '档案更新后，重建一次库',
    body: '你改了商品档案就点这里重导一次，搜索才跟着变；只读原表，不改它。' },
];

let tourIdx = 0;
let tourRaf = 0;

function tourCfg() {
  return state.data && state.data.config;
}

function tourPosition() {
  const step = TOUR_STEPS[tourIdx];
  if (!step) return;
  const hole = $('#tourHole');
  const card = $('#tourCard');
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const cw = card.offsetWidth;
  const ch = card.offsetHeight;
  const target = step.sel ? document.querySelector(step.sel) : null;
  let rect = null;
  if (target) {
    const r = target.getBoundingClientRect();
    if (r.width > 2 && r.height > 2) rect = r;
  }

  $('#tour').classList.toggle('dim', !rect);
  $('#tour').style.background = rect ? '' : 'rgba(27, 26, 23, .58)';

  if (!rect) {
    hole.hidden = true;
    card.style.left = Math.round(Math.max(12, (vw - cw) / 2)) + 'px';
    card.style.top = Math.round(Math.max(16, (vh - ch) / 2)) + 'px';
    return;
  }

  const pad = 6;
  const top = Math.max(4, rect.top - pad);
  const left = Math.max(4, rect.left - pad);
  const w = Math.min(vw - left - 4, rect.width + pad * 2);
  const h = Math.min(vh - top - 4, rect.height + pad * 2);
  hole.hidden = false;
  hole.style.top = `${top}px`;
  hole.style.left = `${left}px`;
  hole.style.width = `${w}px`;
  hole.style.height = `${h}px`;

  const gap = 14;
  let x;
  let y;
  if (vh - (top + h) >= ch + gap) {
    y = top + h + gap;
    x = left + w / 2 - cw / 2;
  } else if (top >= ch + gap) {
    y = top - gap - ch;
    x = left + w / 2 - cw / 2;
  } else if (vw - (left + w) >= cw + gap) {
    x = left + w + gap;
    y = top + h / 2 - ch / 2;
  } else if (left >= cw + gap) {
    x = left - gap - cw;
    y = top + h / 2 - ch / 2;
  } else {
    x = (vw - cw) / 2;
    y = vh - ch - 16;
  }
  x = Math.min(Math.max(12, x), Math.max(12, vw - cw - 12));
  y = Math.min(Math.max(12, y), Math.max(12, vh - ch - 12));
  card.style.left = `${Math.round(x)}px`;
  card.style.top = `${Math.round(y)}px`;
}

function tourScroll() {
  if (tourRaf) return;
  tourRaf = requestAnimationFrame(() => {
    tourRaf = 0;
    tourPosition();
  });
}

function tourGoto(i) {
  tourIdx = Math.max(0, Math.min(TOUR_STEPS.length - 1, i));
  const step = TOUR_STEPS[tourIdx];
  $('#tourStep').textContent = `${String(tourIdx + 1).padStart(2, '0')} / ${String(TOUR_STEPS.length).padStart(2, '0')}`;
  $('#tourTitle').textContent = step.title;
  $('#tourBody').textContent = step.body;
  $('#tourPrev').disabled = tourIdx === 0;
  $('#tourNext').textContent = tourIdx === TOUR_STEPS.length - 1 ? '知道了' : '下一步';

  const anchor = () => {
    const target = step.sel ? document.querySelector(step.sel) : null;
    if (target) target.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'auto' });
    requestAnimationFrame(tourPosition);
    setTimeout(tourPosition, 280);
  };
  if (step.view && state.view !== step.view) {
    switchView(step.view);
    setTimeout(anchor, 70);
  } else {
    anchor();
  }
}

function startTour() {
  if (!TOUR_STEPS.length) return;
  $('#tour').hidden = false;
  document.body.classList.add('tour-open');
  tourGoto(0);
  window.addEventListener('resize', tourScroll);
  window.addEventListener('scroll', tourScroll, true);
}

async function stopTour() {
  $('#tour').hidden = true;
  $('#tourHole').hidden = true;
  document.body.classList.remove('tour-open');
  window.removeEventListener('resize', tourScroll);
  window.removeEventListener('scroll', tourScroll, true);
  const res = await api('/api/config', { method: 'POST', body: JSON.stringify({ ui: { tour_done: true } }) });
  if (res && !res.error && state.data) state.data.config = res;
}

function maybeTour() {
  const cfg = tourCfg();
  if (!cfg) return false;
  if (cfg.ui && cfg.ui.tour_done) return false;
  startTour();
  return true;
}

$('#tourNext').addEventListener('click', () => {
  if (tourIdx >= TOUR_STEPS.length - 1) stopTour();
  else tourGoto(tourIdx + 1);
});
$('#tourPrev').addEventListener('click', () => tourGoto(tourIdx - 1));
$('#tourSkip').addEventListener('click', () => stopTour());
$('#openTour').addEventListener('click', () => startTour());

/* ---------------- 启动 ---------------- */
async function boot() {
  $('#salesDate').value = state.date;
  $('#returnDate').value = state.date;
  await Promise.all([loadState(), ensureGsap()]);
  document.documentElement.dataset.motion = canAnimate() ? `gsap-${G.version}` : 'off';
  renderSession();
  renderSalesResults();
  placeNavInd(false);
  requestAnimationFrame(() => placeNavInd(false));
  animateView($('#view-sales'));
  window.addEventListener('resize', () => placeNavInd(false));
  $('#salesSearch').focus();
  if (!maybeOnboard()) maybeTour();
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (!$('#tour').hidden) { stopTour(); return; }
      if (!$('#onboard').hidden) { closeOnboard(false); return; }
      if (!$('#salesComposer').hidden) resetSalesComposer();
      if (!$('#returnComposer').hidden) resetReturnComposer();
    }
    if (!$('#tour').hidden) {
      if (e.key === 'ArrowRight') { e.preventDefault(); $('#tourNext').click(); }
      if (e.key === 'ArrowLeft') { e.preventDefault(); $('#tourPrev').click(); }
    }
  });
}

boot();
