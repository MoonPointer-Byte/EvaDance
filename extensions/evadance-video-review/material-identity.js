/* Row-bound page evidence is separate from official XMP identity. */
(function(root) {
  "use strict";
  const ROW = 'tr,[role="row"],.flex-table-row';
  const CELL = 'td,th,[role="cell"],[role="gridcell"],[role="columnheader"],.flex-table-col';
  const CHECKED = 'input[type="checkbox"]:checked,[role="checkbox"][aria-checked="true"],.ant-checkbox-checked,.arco-checkbox-checked,.semi-checkbox-checked,.el-checkbox.is-checked,.t-checkbox.t-is-checked';
  function canonical(url) {
    try { const u = new URL(url); if (!/^https?:$/.test(u.protocol) || u.username || u.password) return null; u.hash=''; return u.href; } catch { return null; }
  }
  function key(r) { return r.asset_key || (r.local_id ? `page:xmp:${r.local_id}` : `page:unresolved:${canonical(r.video_url) || r.original_filename || ''}`); }
  function forUrls(records, urls) {
    const wanted = new Set(urls.map(canonical));
    return records.filter(r => r.platform === 'xmp' && r.url_status === 'ready' && wanted.has(canonical(r.video_url)));
  }
  function entries(records, urls, ordinary) {
    const materials = forUrls(records, urls), covered = new Set(materials.map(r => canonical(r.video_url)));
    return [...materials.map(r => ({...r,url:r.video_url,name:r.original_filename,reportName:r.original_filename})), ...urls.filter(u=>!covered.has(canonical(u))).map(ordinary)];
  }
  function selected(el) { return el?.matches(CHECKED) || !!el?.querySelector(CHECKED); }
  function text(el) { return String(el?.textContent || '').trim(); }
  function cells(row) { return [...row.querySelectorAll(CELL)].filter(c=>c.closest(ROW)===row); }
  function columns(row) {
    const list=cells(row), labels=list.map(c=>text(c).replace(/\s+/g,'').toLowerCase());
    const id=labels.findIndex(t=>['localid','素材localid'].includes(t));
    const name=labels.findIndex(t=>['名称','素材名称','文件名','materialname'].includes(t));
    return id>=0 && name>=0 ? {list,id,name} : null;
  }
  function headerFor(row) {
    const table=row.closest('table,[role="table"],[role="grid"],.flex-table');
    const wrapper=row.closest('.el-table,.ant-table,.arco-table,.semi-table,.vxe-table,.flex-table-wrapper,.flex-table');
    const scopes=[table,wrapper].filter(Boolean);
    // Split header/body tables: accept one labelled header in a bounded local wrapper.
    let parent=table?.parentElement || row.parentElement;
    for(let i=0;parent && i<3 && parent!==row.ownerDocument.body;i++,parent=parent.parentElement) scopes.push(parent);
    for(const scope of scopes) {
      const heads=[...scope.querySelectorAll(ROW)].map(columns).filter(Boolean);
      if(heads.length===1) return heads[0];
      if(heads.length>1) return null;
    }
    return null;
  }
  function coverCandidate(raw,name,base) {
    try {
      const u=new URL(raw,base);
      // Evidence currently covers this CDN only. Do not generalize to arbitrary hosts.
      if(u.protocol!=='https:' || u.hostname!=='xmp-material-cns.mobvista.com' || u.port || u.username || u.password) return null;
      const m=u.pathname.match(/^\/video_cover(?:_multi)?\/([a-f0-9]{32})\//i);
      if(!m) return null;
      const ext=String(name).match(/\.(mp4|mov|mkv|webm|m4v|avi)$/i)?.[1]?.toLowerCase() || 'mp4';
      return {video_url:`${u.origin}/video/${m[1].slice(0,2).toLowerCase()}/${m[1].toLowerCase()}.${ext}`,cover_url:u.href,candidate_md5:m[1].toLowerCase(),url_source:'cover_candidate'};
    } catch {return null;}
  }
  function filename(cell) {
    const titles=[cell,...cell.querySelectorAll('[title]')].map(n=>n.getAttribute('title')).filter(v=>v && !/^https?:/i.test(v));
    const media=titles.filter(v=>/\.(mp4|mov|mkv|webm|m4v|avi)$/i.test(v));
    if(new Set(media).size===1) return media[0].trim();
    return text(cell);
  }
  function rowItem(row,head,index,base) {
    const list=cells(row), errors=[];
    if(list.length!==head.list.length) return {platform:'xmp',local_id:null,original_filename:null,video_url:null,url_status:'incomplete',metadata_source:'xmp_page',error:'选中行列数与表头不一致，请刷新页面重新抓取',capture_key:`unreadable:${index}`};
    const lid=text(list[head.id]), name=filename(list[head.name]);
    const local_id=/^[1-9]\d{0,19}$/.test(lid) ? lid : null;
    if(!local_id) errors.push('无法读取真实 Local ID');
    if(!name || name.length>500) errors.push('无法读取完整原始文件名');
    const urls=new Map();
    for(const n of row.querySelectorAll('video,source,a[href],[data-video-url],[data-file-url]')) {
      if(n.closest(ROW)!==row) continue;
      const raw=n.currentSrc || n.getAttribute('data-video-url') || n.getAttribute('data-file-url') || n.getAttribute('src') || n.getAttribute('href');
      let u;try {u=canonical(new URL(raw,base).href);}catch {continue;}
      if(u && /\.(mp4|mov|mkv|webm|m4v|avi)(\?|$)/i.test(u)) urls.set(u,{video_url:u,url_source:'row_url'});
    }
    if(!urls.size) for(const img of list[head.name].querySelectorAll('img')) {
      const candidate=coverCandidate(img.currentSrc || img.getAttribute('src') || img.getAttribute('data-src'),name,base);
      if(candidate) urls.set(candidate.video_url,candidate);
    }
    if(urls.size>1) errors.push('同一行存在多个视频候选，不能唯一关联');
    const candidate=urls.size===1 ? [...urls.values()][0] : {};
    return {platform:'xmp',workspace_id:null,local_id,material_id:null,original_filename:name || null,
      video_url:null,...candidate,url:candidate.video_url || null,name:name || '',
      source_page_url:base,url_status:errors.length ? 'incomplete' : candidate.video_url ? 'unverified' : 'missing',
      metadata_source:'xmp_page',identity_status:'page_observed',error:errors.join('；') || null};
  }
  function capture(doc) {
    const base=doc.location?.href || doc.baseURI, items=new Map();
    let recognized=[...doc.querySelectorAll(ROW)].some(columns), checked=0;
    const rows=new Set([...doc.querySelectorAll(CHECKED)].map(c=>c.closest(ROW)).filter(Boolean));
    for(const row of rows) {
      if(columns(row)) continue; // select-all header is not a material
      if(row.hidden || row.getAttribute('aria-hidden')==='true') continue;
      const head=headerFor(row);
      if(!head) continue;
      recognized=true; checked++;
      const item=rowItem(row,head,checked,base), id=item.local_id || item.capture_key || `unidentified:${checked}`;
      const old=items.get(id);
      if(old && (old.original_filename!==item.original_filename || old.video_url!==item.video_url)) items.set(id,{...old,url_status:'incomplete',error:'相同 Local ID 的页面信息冲突，请刷新后重试'});
      else if(!old) items.set(id,item);
    }
    // On XMP, unknown structure fails closed instead of collecting unrelated players.
    try {recognized ||= new URL(base).hostname==='xmp.mobvista.com';}catch{}
    const match=text(doc.body).match(/已(?:选(?:择)?|勾选)\s*[:：]?\s*(\d+)\s*(?:个|项|条)/);
    const reported=match ? Number(match[1]) : null, visible=items.size;
    const unreadable=[...rows].filter(r=>!columns(r) && !r.hidden && r.getAttribute('aria-hidden')!=='true' && !headerFor(r)).length;
    const complete=!(reported!=null && reported>visible) && !unreadable;
    return {recognized,items:[...items.values()],selectionInfo:{recognized,visible,reported,checked,unreadable,complete,
      message:!complete ? `页面已选${reported ?? visible+unreadable}个，当前仅能读取${visible}个；已阻止提交，请加载全部选中行后重新抓取。` : `已抓取${visible}个素材；${reported==null ? '页面未提供总选中数，请确认没有跨页或未加载的选中项。' : '数量与当前页面一致。'}`}};
  }

  const visible = el => !!el?.isConnected && !el.hidden && el.getAttribute('aria-hidden')!=='true'
    && el.ownerDocument.defaultView.getComputedStyle(el).visibility!=='hidden' && el.getClientRects().length>0;
  function previewIdentity(dialog) {
    const fields={};
    for(const group of dialog.querySelectorAll('.el-form-item')) {
      const label=text(group.querySelector('.el-form-item__label')).replace(/\s/g,'').toLowerCase();
      if(label) fields[label]=text(group.querySelector('.el-form-item__content'));
    }
    return {local_id:fields.localid,folder_name:fields['文件夹'] || null};
  }
  function previewURL(dialog,item) {
    if(!visible(dialog) || text(dialog.querySelector('.base-drawer-title'))!=='素材详情') return null;
    const identity=previewIdentity(dialog);
    if(identity.local_id!==item.local_id) return null;
    const videos=[...dialog.querySelectorAll('video')];
    if(videos.length!==1) return null;
    const v=videos[0], src=canonical(v.getAttribute('src') || v.querySelector('source')?.getAttribute('src'));
    const current=canonical(v.currentSrc);
    // A fresh DOM src is enough; do not wait for media bytes. A stale currentSrc is rejected.
    if(!src || (current && current!==src)) return null;
    let u;try{u=new URL(src);}catch{return null;}
    if(u.protocol!=='https:' || u.hostname!=='xmp-material-cns.mobvista.com' || u.port || !/^\/video\/[a-f0-9]{2}\/[a-f0-9]{32}\.(mp4|mov|mkv|webm|m4v|avi)$/i.test(u.pathname)) return null;
    // A thumbnail/poster hash is a *candidate*, not authoritative media
    // identity. XMP may use distinct assets for cover and video. The actual
    // drawer Local ID, fresh media src and known CDN path establish page binding.
    const cover=coverCandidate(v.getAttribute('poster'),item.original_filename,src);
    const coverDiffers=Boolean(item.candidate_md5 && (!cover || cover.candidate_md5!==item.candidate_md5 || !u.pathname.includes('/'+item.candidate_md5+'.')));
    return {...item,...identity,video_url:src,url:src,url_source:'preview_player',url_status:'unverified',
      preview_evidence:{local_id:identity.local_id,video_src:src,source_page_url:item.source_page_url,observed_at:new Date().toISOString(),binding:current?'fresh_drawer_local_id_current_src':'fresh_drawer_local_id_src',cover_candidate_mismatch:coverDiffers},error:null};
  }
  let capturing=false;
  async function captureWithPreviews(doc, {onProgress=()=>{}, timeout=5000,localIds=null}={}) {
    const result=capture(doc);
    if(!result.recognized || !result.selectionInfo.complete) return result;
    if(capturing) throw new Error('正在抓取，请等待本次完成');
    // Element Plus may retain a drawer node during/after its exit transition.
    // getClientRects() alone remains nonempty even if the drawer has translated
    // completely off-screen. Treat only *onscreen, actually visible* dialogs as
    // active; do not remove or forcibly hide XMP-owned DOM nodes.
    const activeDialog=el=>{
      if(!visible(el)) return false;
      const view=el.ownerDocument.defaultView;
      const rect=el.getBoundingClientRect();
      if(rect.width<=0 || rect.height<=0) return false;
      // XMP/Element Plus can fade or inert the *overlay parent* while the
      // drawer child keeps a viewport-sized rectangle and opacity: 1.
      // CSS opacity is not inherited, so checking the drawer alone is wrong.
      for(let node=el;node && node.nodeType===1;node=node.parentElement) {
        if(node.hidden || node.inert || node.getAttribute('aria-hidden')==='true') return false;
        const style=view.getComputedStyle(node);
        if(style.display==='none' || style.visibility==='hidden' ||
          Number(style.opacity)<=0.01) return false;
      }
      const w=view.innerWidth || el.ownerDocument.documentElement.clientWidth;
      const h=view.innerHeight || el.ownerDocument.documentElement.clientHeight;
      return rect.left<w && rect.right>0 && rect.top<h && rect.bottom>0;
    };
    const dialogs=()=>[...doc.querySelectorAll('[role="dialog"],.el-drawer')].filter(activeDialog);
    if(dialogs().length) {
      for(const item of result.items) if(item.url_source!=='row_url') item.error='已有预览或对话框打开，已保留其状态；请关闭后重试或查询官方元数据';
      return result;
    }
    capturing=true;
    // Keep checking the live selection, ID, name and header, but do not rescan
    // every table/header and URL on each 80 ms player poll on large XMP pages.
    const selectedRows=()=>[...new Set([...doc.querySelectorAll(CHECKED)].map(c=>c.closest(ROW)).filter(Boolean))]
      .filter(row=>!columns(row) && !row.hidden && row.getAttribute('aria-hidden')!=='true');
    const bindings=new Map(selectedRows().map(row=>[row,headerFor(row)]));
    const signature=()=>{
      const identities=[];
      for(const row of selectedRows()) {
        const head=bindings.get(row), list=cells(row);
        if(!head || !row.isConnected || !head.list.every(c=>c.isConnected)) return null;
        const liveHead=columns(head.list[0].closest(ROW));
        if(!liveHead || liveHead.id!==head.id || liveHead.name!==head.name || list.length!==head.list.length) return null;
        identities.push([text(list[head.id]),filename(list[head.name])]);
      }
      return JSON.stringify(identities.sort());
    };
    const original=JSON.stringify(result.items.map(x=>[x.local_id,x.original_filename]).sort()), page=doc.location.href;
    const previewStarted=Date.now(), timings=[];
    let interrupted=false;
    const interrupt=e=>{if(e.isTrusted) interrupted=true;};
    doc.addEventListener('pointerdown',interrupt,true);doc.addEventListener('keydown',interrupt,true);
    const unchanged=()=>!interrupted && signature()===original && doc.location.href===page;
    const wait=ms=>new Promise(r=>setTimeout(r,ms));
    try {
      for(let i=0;i<result.items.length;i++) {
        const item=result.items[i];
        if(!unchanged()) {result.selectionInfo.complete=false;result.selectionInfo.message='抓取期间页面或选择发生变化，已停止；请重新抓取';break;}
        if((localIds && !localIds.includes(item.local_id)) || item.url_source==='row_url' || !item.local_id || item.url_status==='incomplete') continue;
        onProgress(i+1,result.items.length);
        const itemStarted=Date.now();
        const rows=[...bindings].filter(([row,h])=>h && row.isConnected && selected(row) && text(cells(row)[h.id])===item.local_id).map(([row])=>row);
        const targets=rows.length===1 ? [...rows[0].querySelectorAll('.base-thumbnail')].filter(visible) : [];
        if(targets.length!==1 || dialogs().length) {item.error='未能唯一定位素材预览，保留候选地址等待官方查询';continue;}
        let resolved=null, attempts=0, closeClickMs=0, lastReason='播放器链接未加载', allClosed=true;
        for(let attempt=0;attempt<2 && unchanged();attempt++) {
          if(dialogs().length) {lastReason='上一个预览窗口未关闭，已停止自动操作';allClosed=false;break;}
          attempts++;
          // XMP can reuse the same <video> element between drawers. Capture
          // its *prior src*, not only its node identity, before our own click.
          const before=new Map([...doc.querySelectorAll('video')].map(v=>[v,canonical(v.getAttribute('src') || v.querySelector('source')?.getAttribute('src'))]));
          let owned=null;
          try {
            targets[0].click();
            const deadline=Date.now()+timeout;
            while(Date.now()<deadline && unchanged()) {
              const open=dialogs();
              const drawers=open.filter(d=>d.matches('.base-drawer') && text(d.querySelector('.base-drawer-title'))==='素材详情');
              if(drawers.length===1 && open.length===1) {
                const dialog=drawers[0], identity=previewIdentity(dialog);
                if(identity.local_id && identity.local_id!==item.local_id) {
                  lastReason='预览 Local ID 与选中素材不一致';
                  break;
                }
                if(identity.local_id===item.local_id) {
                  // We started with no visible dialogs and clicked this exact
                  // row. Own its matching drawer even if video never loads;
                  // otherwise a timeout leaves it open and blocks all later IDs.
                  owned=dialog;
                  const videos=[...dialog.querySelectorAll('video')];
                  if(videos.length===1) {
                    const v=videos[0];
                    const src=canonical(v.getAttribute('src') || v.querySelector('source')?.getAttribute('src'));
                    const fresh=!before.has(v) || (src && before.get(v)!==src);
                    if(fresh) {
                      try{v.pause();}catch{}
                      resolved=previewURL(dialog,item);
                      if(resolved) break;
                      lastReason='播放器 URL 仍在切换或暂不可读取';
                    } else lastReason='预览播放器复用了旧视频地址，等待新地址';
                  } else lastReason='预览弹窗没有唯一视频播放器';
                }
              } else if(open.length>1) {lastReason='同时出现多个弹窗，不能唯一确认预览';break;}
              await wait(80);
            }
          } finally {
            if(owned && unchanged() && previewIdentity(owned).local_id===item.local_id) {
              const close=owned.querySelector('.base-drawer-close');
              if(close) {
                const closeStarted=Date.now();
                close.click();
                closeClickMs+=Date.now()-closeStarted;
                // Slow XMP exit animations may take longer than 2s when the page
                // is loaded. Wait for the owned drawer to become truly inactive;
                // never force-remove page-owned DOM.
                const closeDeadline=Date.now()+4500;
                while(activeDialog(owned) && Date.now()<closeDeadline) await wait(75);
              } else lastReason='预览没有可用的关闭按钮';
            }
          }
          if(dialogs().length) {
            allClosed=false;
            const blocking=dialogs().map(d=>({
              local_id:previewIdentity(d).local_id || null,
              title:text(d.querySelector('.base-drawer-title')).slice(0,40),
              class_name:String(d.className || '').slice(0,90),
              ancestor_opacity:(()=>{let n=d,min=1;while(n && n.nodeType===1){min=Math.min(min,Number(doc.defaultView.getComputedStyle(n).opacity)||0);n=n.parentElement;}return min;})()
            }));
            lastReason=`预览关闭后仍有${blocking.length}个活动弹窗（Local ID：${blocking.map(x=>x.local_id || '未知').join(',')}），已停止后续自动预览`;
            item.preview_blocking=blocking;
            break;
          }
          if(resolved) break;
          // Only retry after a verified safe close; never act on someone
          // else's dialog or continue after the user changed selection.
          if(attempt===0) await wait(100);
        }
        if(resolved && unchanged()) {
          resolved.preview_evidence.elapsed_ms=Date.now()-itemStarted;
          resolved.preview_evidence.attempts=attempts;
          result.items[i]=resolved;
        } else {
          // Drop inferred cover URL on failure. It remains only a candidate
          // in the row evidence and must never become a paid audit input.
          Object.assign(item,{video_url:null,url:null,url_status:'incomplete',
            error:lastReason || '未能确认预览播放器和素材身份；请重试此条'});
        }
        timings.push({local_id:item.local_id,elapsed_ms:Date.now()-itemStarted,attempts,
          resolved:result.items[i].url_source==='preview_player',
          closed:allClosed && !dialogs().length,error:allClosed && resolved ? null : lastReason,
          blocking:item.preview_blocking || []});
        if(dialogs().length) {for(const rest of result.items.slice(i+1)) rest.error=lastReason;break;}
      }
      if(!unchanged()) {result.selectionInfo.complete=false;result.selectionInfo.message='抓取期间页面或选择发生变化，已停止；请重新抓取';}
      return result;
    } finally {
      result.selectionInfo.preview_timings=timings;
      result.selectionInfo.preview_elapsed_ms=Date.now()-previewStarted;
      capturing=false;doc.removeEventListener('pointerdown',interrupt,true);doc.removeEventListener('keydown',interrupt,true);
    }
  }
  const api={canonical,key,forUrls,entries,capture,coverCandidate,previewIdentity,previewURL,captureWithPreviews};root.MaterialIdentity=api;
  if(typeof module!=='undefined') module.exports=api;
})(globalThis);
