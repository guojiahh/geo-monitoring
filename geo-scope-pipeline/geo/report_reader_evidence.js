(() => {
  'use strict';
  const host = document.getElementById('answer-review');
  if (!host) return;
  const data = JSON.parse(document.getElementById('answer-review-data').textContent);
  const $ = name => document.getElementById(name);
  const stacked=host.dataset.arLayout==='stacked';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safeURL = value => { try { const u = new URL(value); return ['http:','https:'].includes(u.protocol) ? u.href : null; } catch { return null; } };
  const literalRE = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const aliases = data.aliases.filter(Boolean);
  const aliasRE = aliases.length ? new RegExp('('+aliases.map(literalRE).join('|')+')','g') : null;
  function textWithBrand(text) {
    return aliasRE ? String(text).split(aliasRE).map(s => aliases.includes(s) ? '<mark>'+esc(s)+'</mark>' : esc(s)).join('') : esc(text);
  }
  // Recognize only a small safe Markdown vocabulary; source HTML is always escaped.
  function inline(text, depth=0) {
    if (depth > 4) return textWithBrand(text);
    const pattern = /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^\n]+?)\*\*|`([^`\n]+)`/g;
    let out='', last=0, match;
    while ((match = pattern.exec(text))) {
      out += textWithBrand(text.slice(last,match.index));
      if (match[1]) {
        const url=safeURL(match[2]);
        out += url ? '<a target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+inline(match[1],depth+1)+'</a>' : textWithBrand(match[0]);
      } else if (match[3]) out += '<strong>'+inline(match[3],depth+1)+'</strong>';
      else out += '<code>'+esc(match[4])+'</code>';
      last=pattern.lastIndex;
    }
    return out+textWithBrand(text.slice(last));
  }
  function markdown(text) {
    const lines=String(text || '').replace(/\r\n?/g,'\n').split('\n');
    let out='', paragraph=[], list=null, code=null, table=[];
    const flushP=()=>{if(paragraph.length){out+='<p>'+paragraph.map(s=>inline(s)).join('<br>')+'</p>';paragraph=[];}};
    const flushL=()=>{if(list){out+='</'+list+'>';list=null;}};
    const cells=line=>line.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(s=>s.trim());
    const flushT=()=>{if(!table.length)return; const header=table.length>1 && cells(table[1]).every(c=>/^:?-{2,}:?$/.test(c));
      out+='<div class="ar-answer-table"><table>'+(header?'<thead><tr>'+cells(table[0]).map(s=>'<th>'+inline(s)+'</th>').join('')+'</tr></thead>':'')+'<tbody>'+(header?table.slice(2):table).map(r=>'<tr>'+cells(r).map(s=>'<td>'+inline(s)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';table=[];};
    for(const line of lines){
      if(code!==null){if(/^\s*```/.test(line)){out+='<pre><code>'+esc(code.join('\n'))+'</code></pre>';code=null;}else code.push(line);continue;}
      if(/^\s*```/.test(line)){flushP();flushL();flushT();code=[];continue;}
      if(/^\s*\|.*\|\s*$/.test(line)){flushP();flushL();table.push(line);continue;}flushT();
      if(!line.trim()){flushP();flushL();continue;}
      const h=line.match(/^\s*(#{1,6})\s+(.+)$/);if(h){flushP();flushL();out+='<h4>'+inline(h[2])+'</h4>';continue;}
      if(/^\s*(?:---+|\*\*\*+)\s*$/.test(line)){flushP();flushL();out+='<hr>';continue;}
      const li=line.match(/^\s*(?:([-*+])|\d+[.)、])\s+(.+)$/);if(li){flushP();const tag=li[1]?'ul':'ol';if(list!==tag){flushL();out+='<'+tag+'>';list=tag;}out+='<li>'+inline(li[2])+'</li>';continue;}
      if(/^\s*>\s?/.test(line)){flushP();flushL();out+='<blockquote>'+inline(line.replace(/^\s*>\s?/,''))+'</blockquote>';continue;}
      flushL();paragraph.push(line);
    }
    flushP();flushL();flushT();if(code!==null)out+='<pre><code>'+esc(code.join('\n'))+'</code></pre>';return out;
  }
  const natural=data.questions.filter(q=>['L1','L2','L3'].includes(q.tier));
  const named=data.questions.filter(q=>!['L1','L2','L3'].includes(q.tier));
  const qs=new Map(data.questions.map(q=>[q.id,q]));
  const platforms=data.platforms;
  const pnames=new Map(platforms.map(p=>[p.id,p.name]));
  const answerMap=new Map(data.answers.map(a=>[a.question_id+'\u0000'+a.platform_tag,a]));
  const answer=(q,p)=>answerMap.get(q+'\u0000'+p);
  const tracks=[...new Set(natural.map(q=>q.track))];
  const groupSizes=[...new Set(tracks.map(track=>natural.filter(q=>q.track===track).length))];
  const groupCountNote=groupSizes.length===1?'每词组'+groupSizes[0]+'题':'各词组题数见表';
  const evaluation=new Set(data.evaluationIds);
  const cognitionSummaries=data.cognitionSummaries;
  const brandSummaries=data.brandSummaries;
  const naturalNote='各平台栏显示“提到品牌的题数 / 总题数”，'+groupCountNote+'。提及率只统计'+natural.length+'道自然题。表中“—”表示该平台未提到品牌，点击可读原答。';
  const brandNote=brandSummaries?'点开一题即可切换平台查看原答。':cognitionSummaries
    ? '评价题展示有效推荐值。认知结论汇总同题各平台的回答。'
    : data.evaluationIds.length+'道评价与比较题显示0—1推荐值，未评分不记0；'+data.cognitionIds.length+'道品牌与产品认知题只作认知观察。点名题不进入任何自然指标。';
  const state={mode:natural.length?'natural':'brand',query:'',zero:false,open:new Set(),focusPid:null,dialogQid:null,dialogPid:null,dialogBrand:'',trigger:null};
  const shortId=q=>q.id;
  const match=q=>{
    if(!state.query)return true;
    const summary=(brandSummaries||cognitionSummaries)?.[q.id];
    const summaryTerms=summary?[summary.title,summary.text]:[];
    const searchable=[q.text,q.id,q.track,...summaryTerms,...platforms.map(p=>answer(q.id,p.id).answer_text)];
    return searchable.join(' ').toLocaleLowerCase().includes(state.query.toLocaleLowerCase());
  };
  const zero=q=>platforms.every(p=>!answer(q.id,p.id).mentioned);
  const questionVisible=q=>match(q)&&(!state.zero||zero(q));
  const head=(withRate=true)=>'<caption class="ar-sr">'+(withRate?'自然题按词组和平台对照，数字为提到品牌的题数与总题数':'品牌点名题各平台推荐值与完整回答')+'</caption><colgroup><col class="ar-qcol">'+platforms.map(()=>'<col>').join('')+(withRate?'<col class="ar-ratecol">':'<col class="ar-ratecol">')+'</colgroup><thead><tr><th scope="col">'+(withRate?'词组 / 原题':'品牌点名原题')+'</th>'+platforms.map(p=>'<th scope="col">'+esc(p.name)+(withRate?'<small>权重'+(100*p.weight).toFixed(0)+'%</small>':'')+'</th>').join('')+'<th scope="col">'+(withRate?'提及率':'有效均值')+'</th></tr></thead>';
  function weighted(qids){if(!qids.length)return 0;const total=platforms.reduce((s,p)=>s+p.weight,0)||1;return 100*platforms.reduce((s,p)=>s+p.weight*qids.filter(q=>answer(q.id,p.id).mentioned).length/qids.length,0)/total;}
  function countButton(group,p,items){const count=items.filter(q=>answer(q.id,p.id).mentioned).length;const active=state.open.has(group)&&state.focusPid===p.id;return '<td'+(active?' class="ar-focus-cell"':'')+'><button type="button" class="ar-count" data-ar-count data-topic="'+esc(group)+'" data-pid="'+esc(p.id)+'" data-hit="'+Boolean(count)+'" aria-expanded="'+active+'" aria-label="'+esc(group+'，'+p.name+'，'+items.length+' 道题中有 '+count+' 道提到品牌，展开原题')+'"><b>'+count+'</b> / '+items.length+'</button></td>';}
  function naturalRow(q){return '<tr class="ar-qrow" data-ar-question="'+esc(q.id)+'"><th scope="row"><span class="ar-qid">'+esc(shortId(q))+'</span>'+esc(q.text)+'</th>'+platforms.map(p=>{const a=answer(q.id,p.id);return '<td'+(state.focusPid===p.id?' class="ar-focus-cell"':'')+'><button type="button" class="ar-answer" data-ar-answer data-qid="'+esc(q.id)+'" data-pid="'+esc(p.id)+'" data-hit="'+Boolean(a.mentioned)+'" aria-label="'+esc(p.name+'，'+q.text+'，'+(a.mentioned?'已提及':'未提及')+'，读完整回答')+'">'+(a.mentioned?'✓ 提及':'—')+'</button></td>';}).join('')+'<td class="ar-rate">'+weighted([q]).toFixed(1)+'%</td></tr>';}
  const emptyRow=label=>'<tbody><tr><td class="ar-empty" colspan="'+(platforms.length+2)+'">没有符合条件的'+label+'。</td></tr></tbody>';
  function renderNatural(){let html=head();let visibleGroups=0;for(const [index,group] of tracks.entries()){const items=natural.filter(q=>q.track===group);const visible=items.filter(questionVisible);if((state.query||state.zero)&&!visible.length)continue;visibleGroups++;const open=state.open.has(group)||Boolean(state.query)||state.zero;html+='<tbody class="ar-group"><tr class="ar-summary"><th scope="row"><button type="button" class="ar-group-toggle" data-ar-topic="'+esc(group)+'" aria-expanded="'+open+'" aria-controls="ar-group-'+index+'">'+esc(group)+'<small>'+items.length+'题</small></button></th>'+platforms.map(p=>countButton(group,p,items)).join('')+'<td class="ar-rate">'+weighted(items).toFixed(2)+'%</td></tr></tbody><tbody id="ar-group-'+index+'"'+(open?'':' hidden')+'>'+(open?visible.map(naturalRow).join(''):'')+'</tbody>';}
    if(stacked&&!visibleGroups)html+=emptyRow('自然题');
    html+='<tfoot><tr><th scope="row">自然题合计 · '+natural.length+'题</th>'+platforms.map(p=>countButton('全部自然题',p,natural)).join('')+'<td class="ar-rate">'+weighted(natural).toFixed(2)+'%</td></tr></tfoot>';
    $('ar-matrix').innerHTML=html;}
  function brandRow(q){
    const scored=platforms.map(p=>answer(q.id,p.id).recommend_value).filter(v=>typeof v==='number');
    const isEvaluation=evaluation.has(q.id);
    const cells=platforms.map(p=>{
      const value=answer(q.id,p.id).recommend_value;
      const hasScore=isEvaluation&&typeof value==='number';
      const label=hasScore?value.toFixed(2):isEvaluation?'未评分':'读原答';
      return `<td><button type="button" class="ar-brand-score" data-ar-answer data-qid="${esc(q.id)}" data-pid="${esc(p.id)}" data-scored="${hasScore}" aria-label="${esc(p.name+'，'+q.text+'，查看完整回答')}">${label}<small>${hasScore?'读原答':''}</small></button></td>`;
    }).join('');
    let takeaway='认知观察';
    if(isEvaluation&&scored.length){
      const average=scored.reduce((a,b)=>a+b,0)/scored.length;
      takeaway=`${average.toFixed(3)}<small class="ar-note">${platforms.length} 个平台中，${scored.length} 个给出评分</small>`;
    }
    return `<tr class="ar-brand-row" data-ar-question="${esc(q.id)}"><th scope="row"><span class="ar-qid">${esc(shortId(q))}</span>${esc(q.text)}</th>${cells}<td class="ar-rate">${takeaway}</td></tr>`;
  }
  function brandRows(title, items){
    if(!items.length)return '';
    return `<tbody><tr class="ar-brand-divider"><th colspan="${platforms.length+2}" scope="rowgroup">${title}</th></tr>${items.map(brandRow).join('')}</tbody>`;
  }
  function renderBrandSummaries(){
    const rows=named.filter(match).map(q=>{
      const {title,text,platformId}=brandSummaries[q.id];
      const buttonLabel=`查看 ${platforms.length} 个平台的回答`;
      return `<tr role="row" data-ar-question="${esc(q.id)}">
        <th role="rowheader" scope="row"><span class="ar-qid">${esc(q.id)}</span>${esc(q.text)}</th>
        <td role="cell"><strong class="ar-brand-summary-label" aria-hidden="true">结论</strong>${esc(text)}</td>
        <td role="cell"><button class="ar-cognition-open" type="button" data-ar-answer data-qid="${esc(q.id)}"
          data-pid="${esc(platformId)}" aria-label="${esc(buttonLabel+'（'+title+'）')}">${buttonLabel}</button></td>
      </tr>`;
    });
    $('ar-brand-summary-rows').innerHTML=rows.join('')||'<tr role="row"><td role="cell" class="ar-empty" colspan="3">没有符合条件的点名题。</td></tr>';
  }
  function renderBrand(){
    if(brandSummaries){renderBrandSummaries();return;}
    const opinions=data.evaluationIds.map(id=>qs.get(id)).filter(match);
    const cognition=data.cognitionIds.map(id=>qs.get(id)).filter(match);
    let html=head(false)+brandRows('评价与比较 · 仅看推荐值',opinions);
    if(!cognitionSummaries){
      html+=brandRows('品牌与产品认知 · 不计推荐值',cognition);
      if(stacked&&!opinions.length&&!cognition.length)html+=emptyRow('点名题');
      $('ar-brand-matrix').innerHTML=html;
      return;
    }
    $('ar-brand-matrix').innerHTML=html;
    $('ar-brand-evaluations').hidden=!opinions.length;
    $('ar-cognition').hidden=!cognition.length;
    $('ar-brand-empty').hidden=Boolean(opinions.length||cognition.length);
    $('ar-cognition-list').innerHTML=cognition.map(q=>{
      const summary=cognitionSummaries[q.id];
      return `<li class="ar-cognition-row" data-ar-question="${esc(q.id)}">
        <h5><span class="ar-qid">${esc(q.id)}</span>${esc(summary.title)}</h5>
        <p class="ar-cognition-text">${esc(summary.text)}</p>
        <button type="button" class="ar-cognition-open" data-ar-answer data-qid="${esc(q.id)}" data-pid="${esc(summary.platformId)}" aria-label="${esc('查看'+summary.title+'的原题和 '+platforms.length+' 个平台的回答')}">查看 ${platforms.length} 个平台的回答 <span aria-hidden="true">↗</span></button>
      </li>`;
    }).join('');
  }
  function renderStacked(){
    if(natural.length){
      $('ar-natural-note').textContent=naturalNote;
      renderNatural();
    }
    if(named.length){
      $('ar-brand-note').textContent=brandNote;
      renderBrand();
    }
    let status='';
    if(state.query){
      const naturalMatches=natural.filter(questionVisible).length;
      const namedMatches=named.filter(match).length;
      const scopeCounts=[];
      if(natural.length)scopeCounts.push('自然题 '+naturalMatches+' 道');
      if(named.length)scopeCounts.push('点名题 '+namedMatches+' 道');
      status='检索命中 '+(naturalMatches+namedMatches)+' 道题（'+scopeCounts.join('，')+'）。';
    }else if(state.zero){
      const shown=natural.filter(questionVisible).length;
      status='当前仅展开'+platforms.length+'个平台均未提及的 '+shown+' 道自然题。';
    }
    if(status&&natural.length)status+=' 词组统计仍按各组完整题单计算。';
    $('ar-search-count').textContent=status;
  }
  function render(){
    if(stacked){
      renderStacked();
      return;
    }
    const isNatural=state.mode==='natural';$('ar-natural-panel').hidden=!isNatural;$('ar-brand-panel').hidden=isNatural;host.querySelectorAll('.ar-tab').forEach(t=>{const active=t.dataset.mode===state.mode;t.setAttribute('aria-selected',String(active));t.tabIndex=active?0:-1;});
    $('ar-mode-note').textContent=isNatural?naturalNote:'品牌题单独观察：'+brandNote;
    const items=isNatural?natural:named;const shown=items.filter(isNatural?questionVisible:match).length;
    $('ar-search-count').textContent=(state.query?'检索命中 '+shown+' 道题。':'')+(state.zero?'当前仅展开'+platforms.length+'个平台均未提及的 '+shown+' 道自然题。':'')+((state.query||state.zero)&&isNatural?' 词组统计仍按各组完整题单计算。':'');
    if(isNatural)renderNatural();else renderBrand();}
  function showMode(mode){if((mode==='natural'&&!natural.length)||(mode==='brand'&&!named.length))return;state.mode=mode;state.zero=false;render();}
  function renderAnswer(){const q=qs.get(state.dialogQid),a=answer(q.id,state.dialogPid),brand=evaluation.has(q.id),cognition=!['L1','L2','L3'].includes(q.tier)&&!brand;
    const single=Boolean(state.dialogBrand);
    const summarized=Boolean(brandSummaries?.[q.id]);
    const platformName=pnames.get(state.dialogPid);
    $('ar-dialog-question').textContent=q.text;
    $('ar-dialog-meta').textContent=single?'典型回答 · '+state.dialogBrand:
      (summarized?'品牌点名题':cognition?'品牌认知题':brand?'品牌评价题':'自然题 · '+q.track)+' · '+shortId(q);
    $('ar-answer-platforms').hidden=single;
    $('ar-answer-platforms').innerHTML=single?'':platforms.map(p=>'<button type="button" data-ar-platform data-pid="'+esc(p.id)+'" aria-pressed="'+(p.id===state.dialogPid)+'">'+esc(p.name)+'</button>').join('');
    $('ar-answer-status').textContent=single||summarized?platformName:platformName+' · '+(cognition?'认知观察，不计推荐值':brand?(typeof a.recommend_value==='number'?'推荐值 '+a.recommend_value.toFixed(3)+' / 1':'未取得有效评分，不记0'):(a.mentioned?'已提及'+data.brand:'未提及'+data.brand))+' · '+a.id;
    const evidence=$('ar-score-evidence');
    const showScoreEvidence=brand&&!summarized&&Boolean(a.evidence_quote);
    evidence.hidden=!showScoreEvidence;
    evidence.innerHTML=showScoreEvidence?'<strong>评分依据 · 原文节选</strong><blockquote>'+inline(a.evidence_quote)+'</blockquote>':'';
    $('ar-answer-body').dataset.answerId=a.id;$('ar-answer-body').innerHTML=markdown(a.answer_text);
    const citations=(a.citations||[]).filter(c=>safeURL(c.url));$('ar-answer-sources').innerHTML=citations.length?'<h4>该回答附带的来源</h4><ol>'+citations.map(c=>'<li><a target="_blank" rel="noopener noreferrer" href="'+esc(safeURL(c.url))+'">'+esc(c.title||c.url)+'</a></li>').join('')+'</ol>':'<p>该回答未返回可点击的引用来源。</p>';
    $('ar-dialog').scrollTop=0;}
  function openAnswer(qid,pid,dialogBrand=''){if(!qs.has(qid)||!pnames.has(pid))return;state.dialogQid=qid;state.dialogPid=pid;state.dialogBrand=dialogBrand;state.trigger=document.activeElement;renderAnswer();if(!$('ar-dialog').open)$('ar-dialog').showModal();$('ar-close').focus({preventScroll:true});}
  function closeAnswer(){$('ar-dialog').close();}
  host.addEventListener('click',e=>{const button=e.target.closest('button');if(!button)return;if(button.matches('.ar-tab')){showMode(button.dataset.mode);return;}if(button.hasAttribute('data-ar-topic')){const group=button.dataset.arTopic;state.open.has(group)?state.open.delete(group):state.open.add(group);state.focusPid=null;renderNatural();return;}if(button.hasAttribute('data-ar-count')){const group=button.dataset.topic;if(group==='全部自然题')tracks.forEach(t=>state.open.add(t));else state.open.add(group);state.focusPid=button.dataset.pid;renderNatural();return;}if(button.hasAttribute('data-ar-answer')){openAnswer(button.dataset.qid,button.dataset.pid);return;}if(button.hasAttribute('data-ar-platform')){state.dialogPid=button.dataset.pid;renderAnswer();host.querySelector('[data-ar-platform][data-pid="'+state.dialogPid+'"]').focus({preventScroll:true});return;}if(button.id==='ar-close')closeAnswer();});
  host.querySelector('.ar-tabs')?.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const modes=[...(natural.length?['natural']:[]),...(named.length?['brand']:[])];const current=modes.indexOf(state.mode);const step=e.key==='ArrowLeft'?-1:1;const mode=e.key==='Home'?modes[0]:e.key==='End'?modes[modes.length-1]:modes[(current+step+modes.length)%modes.length];showMode(mode);host.querySelector('.ar-tab[data-mode="'+mode+'"]').focus();});
  $('ar-search').addEventListener('input',e=>{state.query=e.target.value.trim();if(stacked)state.zero=false;render();});
  $('ar-dialog').addEventListener('click',e=>{if(e.target===$('ar-dialog')){const r=$('ar-dialog').getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeAnswer();}});
  $('ar-dialog').addEventListener('close',()=>{state.trigger?.focus({preventScroll:true});});
  window.openAnswerReview=openAnswer;
  window.focusAnswerReview=({category,state:filterState}={})=>{state.mode=natural.length?'natural':'brand';state.query='';$('ar-search').value='';state.zero=natural.length>0&&filterState==='zero';state.open.clear();if(category&&tracks.includes(category))state.open.add(category);else tracks.forEach(t=>state.open.add(t));state.focusPid=null;render();host.scrollIntoView({block:'start'});};
  document.addEventListener('click',e=>{const trigger=e.target.closest('[data-answer-review-open]');if(trigger){e.preventDefault();openAnswer(trigger.dataset.qid,trigger.dataset.pid,trigger.dataset.reviewBrand);}});
  render();
})();
