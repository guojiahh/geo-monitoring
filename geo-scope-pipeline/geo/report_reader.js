/* AI 可见度阅读版（geo-visibility-reader）交互：逐题检索、品类跳转、品牌 × 平台矩阵、附件下载、章节高亮。
   所有品牌名、平台名、题数与措辞都从 #report-data 读取，不写死任何品牌。 */
(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('report-data').textContent);
  const cfg = data.config;
  const firstLabel = cfg.firstLabel || '首推率';
  const byId = id => document.getElementById(id);
  const esc = value => String(value).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const one = n => (n === null || n === undefined) ? '—' : Number(n).toFixed(1) + '%';
  const whole = n => Math.round(n) + '%';

  function table(headers, rows, className = '', focus = -1) {
    return '<table class="' + className + '"><thead><tr>' + headers.map(h => '<th scope="col">' + esc(h) + '</th>').join('') +
      '</tr></thead><tbody>' + rows.map((cells, i) => '<tr' + (i === focus ? ' class="focus"' : '') + '>' +
      cells.map(cell => '<td>' + esc(cell) + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
  }
  function bars(rows, max) {
    return rows.map(([label, value]) => '<div class="plot-row"><span>' + esc(label) + '</span><div aria-hidden="true"><b style="width:' +
      Math.min(100, 100 * value / max) + '%"></b></div><em>' + esc(value.toLocaleString('en-US')) + '</em></div>').join('');
  }

  // ── 附录：品牌表、信源、场景、产品说法 ──
  const focusIndex = data.brands.findIndex(b => b.name === cfg.focusBrand);
  if (byId('brand-table')) {
    byId('brand-table').innerHTML = table(['名次', '品牌', '综合分', '提及率', firstLabel, '有效推荐率'],
      data.brands.map(b => [b.rank, b.name, b.score.toFixed(1), one(b.mention), one(b.first), one(b.effective)]), '', focusIndex);
  }
  if (byId('source-bars') && data.sources.domains.length) {
    byId('source-bars').innerHTML = bars(data.sources.domains.slice(0, 5).map(s => [s.name, s.citations]), data.sources.domains[0].citations);
  }
  if (byId('scenario-table')) {
    byId('scenario-table').innerHTML = table([cfg.labels.scenario, '题数', '提及率', firstLabel, '提及排名'],
      data.scenarios.map(s => [s.name, s.n, one(s.mention), one(s.first), s.rank + ' / ' + data.brands.length]));
  }
  if (byId('claim-list')) {
    byId('claim-list').innerHTML = data.claims.map(f => '<article><h4>回答摘录</h4><p>' + esc(f.claim) + '</p><h4>报告核查</h4><p>' + esc(f.check) + '</p></article>').join('');
  }

  // ── 逐题检索 ──
  if (byId('q-category')) data.categories.forEach(c => byId('q-category').add(new Option(c.name, c.name)));
  let qPage = 0;
  const pageSize = 12;
  function drawQuestions() {
    if (!byId('q-category')) return;
    const category = byId('q-category').value;
    const onlyZero = byId('q-state').value === 'zero';
    const query = byId('q-search').value.trim().toLocaleLowerCase();
    const rows = data.questions.filter(q => (!category || q.category === category) && (!onlyZero || q.mention === 0) &&
      (!query || [q.id, q.text, q.category, q.scenario, q.top].some(s => String(s).toLocaleLowerCase().includes(query))));
    const pageCount = Math.ceil(rows.length / pageSize);
    qPage = Math.max(0, Math.min(qPage, pageCount - 1));
    byId('q-count').textContent = '共 ' + rows.length + ' 道题';
    byId('q-rows').innerHTML = rows.length
      ? table(['检测原题', cfg.labels.category, '提及率', firstLabel, '首推最多的受测品牌'],
        rows.slice(qPage * pageSize, (qPage + 1) * pageSize).map(q => [q.text, q.category, whole(q.mention), whole(q.first), q.top]), 'q-table')
      : '<p class="empty">没有匹配的原题，可更换关键词或' + esc(cfg.labels.category) + '。</p>';
    byId('q-page').textContent = pageCount ? (qPage + 1) + ' / ' + pageCount : '0 / 0';
    byId('q-prev').disabled = qPage === 0;
    byId('q-next').disabled = qPage + 1 >= pageCount;
  }
  for (const [id, event] of [['q-category', 'change'], ['q-state', 'change'], ['q-search', 'input']]) {
    byId(id)?.addEventListener(event, () => { qPage = 0; drawQuestions(); });
  }
  byId('q-prev')?.addEventListener('click', () => { qPage--; drawQuestions(); });
  byId('q-next')?.addEventListener('click', () => { qPage++; drawQuestions(); });

  function openLibrary({category = '', state = ''} = {}) {
    const library = byId('question-library');
    if (!library) {
      window.focusAnswerReview?.({category, state});
      return;
    }
    byId('q-search').value = '';
    byId('q-state').value = state;
    byId('q-category').value = category;
    qPage = 0;
    drawQuestions();
    library.open = true;
    library.querySelector('summary').focus({preventScroll: true});
    library.scrollIntoView({block: 'start'});
  }
  if (byId('see-gaps')) byId('see-gaps').addEventListener('click', () => openLibrary({state: 'zero'}));
  if (byId('category-table')) {
    byId('category-table').addEventListener('click', event => {
      const button = event.target.closest('button[data-category]');
      if (button) openLibrary({category: button.dataset.category});
    });
  }

  // ── 附件下载（内嵌原始报告） ──
  const attachment = byId('attachment-data');
  if (attachment && byId('download-attachment')) {
    byId('download-attachment').addEventListener('click', () => {
      const bytes = Uint8Array.from(atob(attachment.textContent.trim()), c => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], {type: attachment.dataset.mime}));
      const link = document.createElement('a');
      link.href = url;
      link.download = attachment.dataset.filename;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    });
  }

  // ── 品牌 × 平台矩阵 ──
  const matrix = data.matrix;
  const scopeControl = byId('matrix-scope');
  if (scopeControl) {
    const labels = {mention: '提及率', first: firstLabel};
    const metricButtons = document.querySelectorAll('[data-matrix-metric]');
    const expandControl = byId('matrix-expand');
    const grid = byId('matrix-table');
    const questionsLink = byId('mx-questions');
    const focus = cfg.focusBrand;
    const comparators = matrix.brands.filter(name => name !== focus);
    let metric = 'mention';
    let expanded = false;
    Object.keys(matrix.scopes).forEach(name => scopeControl.add(new Option(name, name)));
    scopeControl.value = cfg.allScope;

    // 平台名换行：四个汉字拆成 2+2，驼峰英文拆成两段（DeepSeek → Deep / Seek）。
    function headerParts(name) {
      if (/^[\u4e00-\u9fff]{4}$/.test(name)) return [name.slice(0, 2), name.slice(2)];
      const camel = name.match(/^([A-Z][a-z]+)([A-Z].+)$/);
      return camel ? [camel[1], camel[2]] : [name];
    }
    const header = grid.tHead.insertRow();
    for (const name of ['品牌', ...matrix.platforms.map(p => p.name)]) {
      const cell = document.createElement('th');
      cell.scope = 'col';
      headerParts(name).forEach(part => { const w = document.createElement('span'); w.textContent = part; cell.append(w); });
      header.append(cell);
    }
    const sorted = (scope, key) => [...comparators].sort((a, b) => scope.brands[b].weighted[key] - scope.brands[a].weighted[key]);

    function renderTable(scope) {
      const metricName = labels[metric];
      const order = sorted(scope, metric);
      const visible = [focus, ...(expanded ? order : order.slice(0, 3))];
      const tbody = grid.tBodies[0];
      tbody.replaceChildren();
      for (const name of visible) {
        const row = tbody.insertRow();
        row.dataset.brand = name;
        row.classList.toggle('mx-brand', name === focus);
        const th = document.createElement('th');
        th.scope = 'row';
        th.textContent = name;
        row.append(th);
        for (const platform of matrix.platforms) {
          const rates = scope.brands[name].platforms[platform.id];
          const value = rates[metric];
          const count = rates[metric + 'Count'];
          const cell = row.insertCell();
          cell.dataset.platform = platform.id;
          cell.dataset.count = count;
          cell.className = 'mx-shade-' + [0, 10, 25, 40, 60, 80].filter((edge, i) => i === 0 ? value > 0 : value >= edge).length;
          cell.textContent = value + '%';
          const unit = cfg.completeAnswerReview ? ' 道题' : ' 份回答';
          cell.title = name + ' · ' + platform.name + ' · ' + metricName + ' ' + value + '%（' + count + ' / ' + rates.n + unit + '）';
        }
      }
      metricButtons.forEach(b => b.setAttribute('aria-pressed', String(metric === b.dataset.matrixMetric)));
      expandControl.setAttribute('aria-expanded', String(expanded));
      expandControl.textContent = expanded ? '收起为 4 个品牌' : '展开全部 ' + matrix.brands.length + ' 个品牌';
      expandControl.hidden = matrix.brands.length <= 4;
      byId('mx-table-title').textContent = scopeControl.value + ' · 各品牌在' + cfg.platformsCn + '个平台的' + metricName;
      const note = expanded || matrix.brands.length <= 4 ? '显示全部受测品牌。' : '图中列出' + focus + '及本范围内' + metricName + '最高的三个对照品牌。';
      byId('mx-sample').textContent = (cfg.completeAnswerReview
        ? '每个平台回答 ' + scope.questions + ' 道题。'
        : '每个平台最多 ' + scope.n + ' 份回答。') + note;
    }

    function renderReading(scope) {
      const brand = scope.brands[focus];
      byId('mx-result-title').textContent = focus + ' · ' + scopeControl.value;
      byId('matrix-mention').textContent = brand.weighted.mention + '%';
      byId('matrix-first').textContent = brand.weighted.first + '%';
      // 取对头名对照品牌加权差距最大的平台，用实际计数举例。
      const peerName = sorted(scope, 'mention')[0];
      const peer = scope.brands[peerName];
      if (peer) {
        const gap = p => (peer.platforms[p.id].mentionCount - brand.platforms[p.id].mentionCount) * p.weight;
        const example = [...matrix.platforms].sort((a, b) => gap(b) - gap(a))[0];
        byId('mx-reading-text').textContent = '以' + example.name + '为例，' + brand.platforms[example.id].n + ' 份' + cfg.labels.answerNoun + '中，' +
          brand.platforms[example.id].mentionCount + ' 份提到' + focus + '，' + peer.platforms[example.id].mentionCount + ' 份提到' + peerName + '。';
      } else {
        byId('mx-reading-text').textContent = '本次检测仅包含' + focus + '。';
      }
      questionsLink.textContent = scopeControl.value === cfg.allScope
        ? '查看全部 ' + data.questions.length + ' 道' + cfg.labels.questionNoun
        : '查看本' + cfg.labels.category + ' ' + scope.questions + ' 道' + cfg.labels.questionNoun;
    }

    const render = () => { const scope = matrix.scopes[scopeControl.value]; renderTable(scope); renderReading(scope); };
    scopeControl.addEventListener('change', render);
    metricButtons.forEach(b => b.addEventListener('click', () => { metric = b.dataset.matrixMetric; renderTable(matrix.scopes[scopeControl.value]); }));
    expandControl.addEventListener('click', () => { expanded = !expanded; renderTable(matrix.scopes[scopeControl.value]); });
    questionsLink.addEventListener('click', event => {
      event.preventDefault();
      openLibrary({category: scopeControl.value === cfg.allScope ? '' : scopeControl.value});
    });
    render();
  }

  // ── 页眉章节高亮 ──
  // Gallery assigns a different base URL inside its iframe; fragments belong to this report.
  if (new URL(document.baseURI).href.split('#')[0] !== location.href.split('#')[0]) {
    document.addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const link = event.target.closest?.('a[href^="#"]');
      if (!link || (link.target && link.target !== '_self')) return;
      const fragment = link.getAttribute('href');
      const target = byId(fragment.slice(1));
      if (!target) return;
      event.preventDefault();
      if (location.hash === fragment) target.scrollIntoView({block: 'start'});
      else location.hash = fragment;
    });
  }
  const navLinks = [...document.querySelectorAll('.mast nav a')];
  const sections = [...document.querySelectorAll('main > section[id]')];
  function markCurrentSection() {
    const top = document.querySelector('.mast').getBoundingClientRect().bottom + 45;
    const current = [...sections].reverse().find(section => section.getBoundingClientRect().top <= top);
    navLinks.forEach(link => {
      if (current && link.hash === '#' + current.id) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
  }
  let pending = false;
  window.addEventListener('scroll', () => {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { markCurrentSection(); pending = false; });
  }, {passive: true});
  markCurrentSection();
  drawQuestions();
})();
