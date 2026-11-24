'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const canvas = $('canvas'), ctx = canvas.getContext('2d');
  let image = null, imageHash = '', regions = [], drag = null, latest = null, regionSequence = 1;
  const digest = async bytes => {
    const hash = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
  };
  const number = (v, name) => { const n=Number(v); if(!Number.isFinite(n)) throw Error(name+' 必须是有效数字'); return n; };
  const status = (s,bad=false) => { $('status').textContent=s; $('status').classList.toggle('error',bad); };
  function invalidate(){ latest=null; $('output').value=''; $('download').disabled=true; $('copy').disabled=true; const save=$('saveWorkbench'); if(save)save.disabled=true; }
  function draw(){
    if(!image)return; ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,0,0);
    regions.forEach((r,i)=>{const [a,b,c,d]=r.bbox,x=a*canvas.width,y=b*canvas.height,w=(c-a)*canvas.width,h=(d-b)*canvas.height;
      ctx.save();ctx.strokeStyle='#ff3838';ctx.lineWidth=Math.max(2,canvas.width/500);ctx.fillStyle='rgba(255,56,56,.10)';ctx.fillRect(x,y,w,h);ctx.strokeRect(x,y,w,h);
      ctx.font=`bold ${Math.max(12,canvas.width/55)}px sans-serif`;ctx.fillStyle='#fff';ctx.strokeStyle='#111';ctx.lineWidth=3;const label=`${i+1}. ${r.id}`;ctx.strokeText(label,x+4,Math.max(16,y-5));ctx.fillText(label,x+4,Math.max(16,y-5));ctx.restore();});
    if(drag){const x=Math.min(drag.x,drag.cx),y=Math.min(drag.y,drag.cy),w=Math.abs(drag.cx-drag.x),h=Math.abs(drag.cy-drag.y);ctx.save();ctx.setLineDash([7,5]);ctx.strokeStyle='#ffe600';ctx.lineWidth=2;ctx.strokeRect(x,y,w,h);ctx.restore();}
  }
  function render(){
    const root=$('regions');root.replaceChildren();
    if(!regions.length){const p=document.createElement('div');p.className='small';p.textContent='还没有画框。请直接在上方截图中用手指拖出一个矩形。';root.append(p);return;}
    regions.forEach((r,i)=>{
      const card=document.createElement('div');card.className='roi';
      const head=document.createElement('div');head.className='roi-head';
      const title=document.createElement('strong');title.textContent=`已画第 ${i+1} 个框`;
      const del=document.createElement('button');del.className='danger';del.type='button';del.textContent='删除这个框';del.onclick=()=>{regions.splice(i,1);invalidate();render();draw();};head.append(title,del);card.append(head);
      const grid=document.createElement('div');grid.className='grid';
      const field=(label,control)=>{const w=document.createElement('div');w.className='field';const l=document.createElement('label');l.textContent=label;w.append(l,control);grid.append(w);};
      const input=(value,change,placeholder='')=>{const e=document.createElement('input');e.value=value;e.placeholder=placeholder;e.oninput=()=>{change(e.value);invalidate();};return e;};
      const targetInput=input(r.target,v=>r.target=v,'例如：厨师的右手、锅铲、杯子');targetInput.setAttribute('list','targetSuggestions');field('框里是什么？（必填）',targetInput);
      const motionInput=input(r.expected_motion,v=>r.expected_motion=v,'例如：拿起、搅拌、倾斜、放下');motionInput.setAttribute('list','motionSuggestions');field('要观察什么动作？（必填）',motionInput);
      const role=document.createElement('select');
      [['hand_action','手部或身体动作'],['object_interaction','道具或工具交互'],['actor_action','人物整体动作']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;role.append(o);});
      role.value=r.role;role.onchange=()=>{r.role=role.value;invalidate();};field('这主要是哪一类？',role);
      const more=document.createElement('details');more.className='advanced';const summary=document.createElement('summary');summary.textContent='时间范围和其他设置（通常可保持默认）';more.append(summary);
      const advancedGrid=document.createElement('div');advancedGrid.className='grid';
      const addTime=(label,key)=>{const w=document.createElement('div');w.className='field';const l=document.createElement('label');l.textContent=label;const e=document.createElement('input');e.type='number';e.min='0';e.step='.01';e.value=r.time_window[key];e.oninput=()=>{r.time_window[key]=e.value;invalidate();};w.append(l,e);advancedGrid.append(w);};
      addTime('动作大约从第几秒开始', 'start_seconds');addTime('动作大约到第几秒结束','end_seconds');more.append(advancedGrid);
      const note=document.createElement('input');note.value=r.notes;note.placeholder='补充说明（可不填）';note.oninput=()=>{r.notes=note.value;invalidate();};const noteWrap=document.createElement('div');noteWrap.className='field';const noteLabel=document.createElement('label');noteLabel.textContent='备注（可选）';noteWrap.append(noteLabel,note);more.append(noteWrap);
      const coords=document.createElement('div');coords.className='small';coords.textContent='区域编号：'+r.id+' · 坐标由系统自动记录';more.append(coords);
      card.append(grid,more);root.append(card);
    });
  }
  function addBox(box,timeWindow,notes=''){
    const n=regionSequence++,duration=Math.max(.1,Number($('duration').value)||10);
    const start=Math.min(Number(timeWindow&&timeWindow.start_seconds!==undefined?timeWindow.start_seconds:$('frameTime').value)||0,Math.max(0,duration-.1));
    const end=Math.min(duration,Math.max(start+.1,Number(timeWindow&&timeWindow.end_seconds!==undefined?timeWindow.end_seconds:start+1.5)));
    regions.push({id:'roi_'+String(n).padStart(2,'0'),role:'hand_action',target:'',bbox:box,time_window:{start_seconds:start,end_seconds:end},expected_motion:'',notes:notes||''});
    invalidate();render();draw();
  }
  async function loadFrameBlob(blob,fileName,frameTime){
    // Clear prior image/ROIs first: a failed load or frame switch must never
    // leave stale geometry paired with a different byte hash.
    image=null;imageHash='';regions=[];drag=null;invalidate();render();
    canvas.classList.add('hidden');$('empty').classList.remove('hidden');$('addRegion').disabled=true;
    $('frameHash').value='';$('frameInfo').textContent='正在校验所选证据帧…';
    if(!blob)throw Error('没有可加载的帧图片');
    const type=blob.type||'image/jpeg';if(!/^image\/(jpeg|png|webp)$/.test(type))throw Error('仅支持 JPG、PNG 或 WebP');
    if(blob.size>15*1024*1024)throw Error('标注帧图片不能超过 15 MB');
    const bytes=await blob.arrayBuffer();const candidateHash=await digest(bytes);
    const url=URL.createObjectURL(new Blob([bytes],{type}));
    try{await new Promise((resolve,reject)=>{const img=new Image();img.onload=()=>{image=img;imageHash=candidateHash;canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;canvas.classList.remove('hidden');$('empty').classList.add('hidden');$('addRegion').disabled=false;$('frameHash').value=candidateHash;$('frameInfo').textContent=`画面已通过核验 · ${img.naturalWidth} × ${img.naturalHeight}`;if(Number.isFinite(Number(frameTime)))$('frameTime').value=Number(frameTime).toFixed(3);draw();resolve();};img.onerror=()=>reject(new Error('图片解码失败'));img.src=url;});}
    catch(e){image=null;imageHash='';$('frameHash').value='';$('frameInfo').textContent='图片未能通过解码校验。';throw e;}
    finally{URL.revokeObjectURL(url);}
    return {sha256:imageHash,width:image.naturalWidth,height:image.naturalHeight};
  }
  function lock(){
    $('build').disabled=true;$('addRegion').disabled=true;$('clearRegions').disabled=true;
    canvas.style.pointerEvents='none';
    document.querySelectorAll('#regions input,#regions select,#regions button').forEach(el=>{el.disabled=true;});
  }
  function showManifest(raw){
    if(!raw||typeof raw!=='object'||Array.isArray(raw))throw Error('已有 manifest 格式无效');
    latest=raw;$('output').value=JSON.stringify(raw,null,2);$('download').disabled=false;$('copy').disabled=false;
    if($('saveWorkbench'))$('saveWorkbench').disabled=true;
    lock();status('当前镜头已有标注，页面已切换为只读。可以下载或复制记录，本入口不允许覆盖。');
  }
  $('frameFile').addEventListener('change',async ev=>{
    try{const file=ev.target.files&&ev.target.files[0];if(!file)return;const m=file.name.match(/_t(\d{6})/);await loadFrameBlob(file,file.name,m?Number(m[1])/1000:Number($('frameTime').value)||0);}
    catch(e){status(e.message||String(e),true);}
  });
  const point=e=>{const r=canvas.getBoundingClientRect();return{x:(e.clientX-r.left)*canvas.width/r.width,y:(e.clientY-r.top)*canvas.height/r.height};};
  canvas.addEventListener('pointerdown',e=>{if(!image)return;canvas.setPointerCapture(e.pointerId);const p=point(e);drag={x:p.x,y:p.y,cx:p.x,cy:p.y};draw();});
  canvas.addEventListener('pointermove',e=>{if(!drag)return;const p=point(e);drag.cx=p.x;drag.cy=p.y;draw();});
  canvas.addEventListener('pointerup',e=>{if(!drag)return;const p=point(e);drag.cx=p.x;drag.cy=p.y;const d=drag;drag=null;const x0=Math.max(0,Math.min(d.x,d.cx)),y0=Math.max(0,Math.min(d.y,d.cy)),x1=Math.min(canvas.width,Math.max(d.x,d.cx)),y1=Math.min(canvas.height,Math.max(d.y,d.cy));if((x1-x0)/canvas.width>=.025&&(y1-y0)/canvas.height>=.025)addBox([x0/canvas.width,y0/canvas.height,x1/canvas.width,y1/canvas.height]);else draw();});
  canvas.addEventListener('pointercancel',()=>{if(drag){drag=null;draw();}});
  $('addRegion').onclick=()=>addBox([.35,.3,.7,.75]);$('clearRegions').onclick=()=>{regions=[];invalidate();render();draw();};
  function build(){
    if(!image||!imageHash)throw Error('请先加载正确的标注帧');const project=$('project').value.trim(),shot=$('shot').value.trim();
    const idRx=/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;if(!idRx.test(project)||!idRx.test(shot))throw Error('项目 ID / 镜头 ID 格式无效');
    const videoHash=$('videoHash').value.trim().toLowerCase();if(!/^[0-9a-f]{64}$/.test(videoHash))throw Error('请填写源视频 64 位 SHA256');
    const duration=number($('duration').value,'视频时长'),frameTime=number($('frameTime').value,'帧时间');if(duration<=0||duration>3600||frameTime<0||frameTime>duration)throw Error('视频时长或帧时间超出范围');
    if(!regions.length)throw Error('至少需要一个动作区域');const shotNumber=Math.trunc(number($('shotNumber').value,'镜头序号'));if(shotNumber<1||shotNumber>1000)throw Error('镜头序号无效');
    const fingerprint=$('fingerprint').value.trim().toLowerCase();if(fingerprint&&!/^[0-9a-f]{64}$/.test(fingerprint))throw Error('分镜指纹必须为 64 位 SHA256');const seen=new Set();
    const clean=regions.map(r=>{if(!idRx.test(r.id)||seen.has(r.id))throw Error('区域 ID 无效或重复');seen.add(r.id);if(!r.target.trim()||!r.expected_motion.trim())throw Error(`第 ${regions.indexOf(r)+1} 个框还没填写：框里是什么、要观察什么动作`);
      const start=number(r.time_window.start_seconds,'动作窗开始'),end=number(r.time_window.end_seconds,'动作窗结束');if(start<0||start>=end||end>duration)throw Error(`${r.id} 时间窗无效或超出视频时长`);
      const [x0,y0,x1,y1]=r.bbox;if(!(x0>=0&&y0>=0&&x1<=1&&y1<=1&&x0<x1&&y0<y1&&x1-x0>=.025&&y1-y0>=.025))throw Error(`${r.id} 坐标无效`);
      return{id:r.id,role:r.role,target:r.target.trim(),bbox:r.bbox.map(Number),time_window:{start_seconds:start,end_seconds:end},expected_motion:r.expected_motion.trim(),notes:r.notes.trim()};});
    return{schema:'shot_roi_manifest.v1',project_id:project,plan_id:$('planId').value.trim(),plan_fingerprint:fingerprint,shot_id:shot,shot_number:shotNumber,coordinate_system:'normalized_xyxy_0_1',asset:{video_sha256:videoHash,video_duration_seconds:duration,frame_width:image.naturalWidth,frame_height:image.naturalHeight,frame_timestamp_seconds:frameTime,frame_sha256:imageHash},authoring:{method:'manual_canvas',author:$('author').value.trim(),created_at:new Date().toISOString()},regions:clean};
  }
  $('build').onclick=()=>{try{latest=build();$('output').value=JSON.stringify(latest,null,2);$('download').disabled=false;$('copy').disabled=false;if($('saveWorkbench'))$('saveWorkbench').disabled=false;status('检查通过。请确认画框和文字无误，再点“保存到工作台”。');}catch(e){invalidate();status(e.message||String(e),true);}};
  $('download').onclick=()=>{if(!latest)return;const blob=new Blob([JSON.stringify(latest,null,2)+'\n'],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${latest.project_id}_${latest.shot_id}_roi_manifest.json`;a.click();URL.revokeObjectURL(url);};
  $('copy').onclick=async()=>{if(!latest)return;try{await navigator.clipboard.writeText(JSON.stringify(latest,null,2));status('JSON 已复制。');}catch(_){status('剪贴板权限不可用，可直接下载 JSON。',true);}};
  ['project','shot','shotNumber','planId','fingerprint','author','videoHash','duration','frameTime'].forEach(id=>$(id).addEventListener('input',invalidate));
  window.ShotROIAnnotator={loadFrameBlob,build,showManifest,lock,addProposal:(box,timeWindow)=>addBox(box,timeWindow,'本地运动区域自动提议；请人工确认对象和动作，非语义识别结果。'),isValidated:()=>!!latest,getLatest:()=>latest};
})();
