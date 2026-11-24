/* Same-origin workbench bridge; this does not call any model/provider. */
'use strict';
(async()=>{
 const q=new URLSearchParams(location.search),jid=q.get('jid'),rawIndex=q.get('index');
 if(!jid||rawIndex===null)return;
 const index=Number(rawIndex);if(!Number.isInteger(index)||index<0||index>99)throw new Error('镜头索引无效');
 const $=id=>document.getElementById(id),panel=$('workbenchPanel'),status=$('workbenchStatus'),save=$('saveWorkbench');
 const getToken=()=>{try{return localStorage.getItem('agnes_studio_token')||sessionStorage.getItem('agnes_studio_token')||''}catch(_){return ''}};
 async function request(path,options={}){
  const token=getToken();if(!token)throw new Error('未找到工作台访问令牌，请先在工作台登录');
  const headers={Authorization:'Bearer '+token,...(options.body?{'Content-Type':'application/json'}:{})};
  const requestOptions={...options};const raw=requestOptions.raw===true;delete requestOptions.raw;
  const response=await fetch(path,{...requestOptions,headers,cache:'no-store'});let body={};
  if(!response.ok){try{body=await response.json()}catch(_){}throw new Error(body.error||('HTTP '+response.status));}
  return raw?response:response.json();
 }
 try{
  panel.classList.remove('hidden');status.textContent='正在读取当前镜头的源视频身份与质检证据…';
  const ctx=await request('/api/jobs/'+encodeURIComponent(jid)+'/director-quality/roi-context/'+index);
  const values={project:ctx.project_id,shot:ctx.shot_id,shotNumber:String(ctx.shot_number),planId:ctx.plan_id||'',fingerprint:ctx.plan_fingerprint||'',videoHash:ctx.video_sha256,duration:String(ctx.duration_seconds),author:'本机人工标注'};
  Object.entries(values).forEach(([id,value])=>{const e=$(id);e.value=value;e.readOnly=true;});
  $('frameFile').parentElement.classList.add('hidden');
  const select=$('evidenceFrame'),loadButton=$('loadEvidenceFrame');select.replaceChildren();ctx.frames.forEach((frame,i)=>{const o=document.createElement('option');o.value=String(i);o.textContent=Number(frame.time_seconds).toFixed(3)+' 秒 · '+frame.file_name;select.append(o)});
  if(!ctx.frames.length)throw new Error('该镜头没有可用的认证质检帧');
  if(ctx.manifest_exists){
   const asset=ctx.existing_manifest&&ctx.existing_manifest.asset||{};
   const anchorIndex=ctx.frames.findIndex(f=>f.sha256===asset.frame_sha256&&Math.abs(f.time_seconds-Number(asset.frame_timestamp_seconds))<=0.005);
   if(anchorIndex<0)throw new Error('已保存标注的锚点帧不在当前 QA 证据集中；为防止错配，拒绝展示或修改');
   select.value=String(anchorIndex);status.textContent='发现已有标注。正在验证其原始锚点帧…';save.disabled=true;
  }else{status.textContent='当前镜头已匹配，共有 '+ctx.frames.length+' 张已核验截图。系统先自动载入第一张；需要换图时再从上方选择。';save.disabled=true;}
  async function loadSelected(){
   const f=ctx.frames[Number(select.value)];if(!f)throw new Error('证据帧选择无效');
   loadButton.disabled=true;select.disabled=true;
   try{
    status.textContent='正在加载 '+f.file_name+'…';
    const path='/api/jobs/'+encodeURIComponent(jid)+'/director-quality/evidence/'+index+'/'+encodeURIComponent(f.file_name);
    const response=await request(path,{raw:true});const blob=await response.blob();
    const digest=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
    const actual=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
    if(actual!==f.sha256)throw new Error('证据帧 SHA256 不匹配，已拒绝载入');
    const loaded=await window.ShotROIAnnotator.loadFrameBlob(blob,f.file_name,f.time_seconds);
    if(loaded.sha256!==f.sha256)throw new Error('载入后的帧哈希不匹配');
    proposalRoot.textContent='截图已更换；如需自动建议框，请重新运行分析。';
    status.textContent='截图已准备好，可以直接在画面上用手指画框。';
   }finally{loadButton.disabled=false;select.disabled=false;}
  }
  $('loadEvidenceFrame').addEventListener('click',()=>loadSelected().catch(e=>{status.textContent=e.message;status.classList.add('error')}));
  async function proposeMotionFromVerifiedEvidence(){
   const seen=new Set(),frames=[];
   ctx.frames.forEach(f=>{const key=Number(f.time_seconds).toFixed(3)+'|'+f.sha256;if(!seen.has(key)){seen.add(key);frames.push(f);}});
   frames.sort((a,b)=>Number(a.time_seconds)-Number(b.time_seconds));
   if(frames.length<3)throw new Error('当前镜头可用的核验截图不足 3 张');
   if(frames.length>40)throw new Error('核验截图数量超过本地分析上限');
   const width=192,grayFrames=[];let outHeight=0,originalSize=null;
   const workCanvas=document.createElement('canvas'),workCtx=workCanvas.getContext('2d',{willReadFrequently:true});
   for(let i=0;i<frames.length;i++){
    const f=frames[i],path='/api/jobs/'+encodeURIComponent(jid)+'/director-quality/evidence/'+index+'/'+encodeURIComponent(f.file_name);
    status.textContent='逐张核验并分析截图 '+(i+1)+' / '+frames.length+'…';
    const response=await request(path,{raw:true}),blob=await response.blob();
    const bytes=await blob.arrayBuffer(),digest=await crypto.subtle.digest('SHA-256',bytes);
    const actual=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
    if(actual!==f.sha256)throw new Error('截图 '+f.file_name+' 的 SHA256 不匹配，已停止分析');
    const url=URL.createObjectURL(blob);let img;
    try{img=await new Promise((resolve,reject)=>{const x=new Image();x.onload=()=>resolve(x);x.onerror=()=>reject(new Error('截图无法解码：'+f.file_name));x.src=url;});}
    finally{URL.revokeObjectURL(url);}
    if(originalSize&&(img.naturalWidth!==originalSize[0]||img.naturalHeight!==originalSize[1]))throw new Error('核验截图尺寸不一致');
    originalSize=[img.naturalWidth,img.naturalHeight];
    const height=Math.max(1,Math.round(width*img.naturalHeight/img.naturalWidth));
    if(outHeight&&outHeight!==height)throw new Error('核验截图缩放尺寸不一致');
    outHeight=height;workCanvas.width=width;workCanvas.height=height;workCtx.drawImage(img,0,0,width,height);
    const rgba=workCtx.getImageData(0,0,width,height).data,gray=new Int16Array(width*height);
    for(let q=0,j=0;q<gray.length;q++,j+=4)gray[q]=Math.round(.299*rgba[j]+.587*rgba[j+1]+.114*rgba[j+2]);
    grayFrames.push({time:Number(f.time_seconds),gray});
   }
   const gxCount=4,gyCount=3;
   const tiles=Array.from({length:gyCount},()=>Array.from({length:gxCount},()=>({count:0,energy:0,changed:0,spans:[]})));
   const pairPixels=width*outHeight;let eligible=0,excludedGlobal=0;
   for(let n=0;n<grayFrames.length-1;n++){
    const a=grayFrames[n],b=grayFrames[n+1],diff=new Int16Array(pairPixels),hist=new Uint32Array(511);
    for(let q=0;q<pairPixels;q++){const delta=b.gray[q]-a.gray[q];diff[q]=delta;hist[delta+255]++;}
    const half=Math.floor((pairPixels-1)/2);let total=0,offset=0;
    for(let q=0;q<hist.length;q++){total+=hist[q];if(total>half){offset=q-255;break;}}
    const residual=new Uint8Array(pairPixels);
    for(let q=0;q<pairPixels;q++)residual[q]=Math.min(255,Math.abs(diff[q]-offset));
    const active=[];
    for(let gy=0;gy<gyCount;gy++)for(let gx=0;gx<gxCount;gx++){
     const x0=Math.floor(gx*width/gxCount),x1=Math.floor((gx+1)*width/gxCount);
     const y0=Math.floor(gy*outHeight/gyCount),y1=Math.floor((gy+1)*outHeight/gyCount);
     let changed=0,energy=0,count=0;
     for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++){const value=residual[y*width+x];energy+=value;if(value>=18)changed++;count++;}
     const ratio=changed/count,mean=energy/count;
     if(ratio>=.08&&mean>=6)active.push({gx,gy,ratio,mean});
    }
    if(active.length>8){excludedGlobal++;continue;}
    const strongSingle=active.length===1&&active[0].ratio>=.15&&active[0].mean>=10;
    if(!(active.length>=2&&active.length<=8)&&!strongSingle)continue;
    eligible++;
    active.forEach(t=>{const cell=tiles[t.gy][t.gx];cell.count++;cell.energy+=t.mean;cell.changed+=t.ratio;cell.spans.push([a.time,b.time]);});
   }
   if(eligible<2)return {proposals:[],diagnostics:{frame_count:frames.length,eligible_local_pair_count:eligible,excluded_global_change_pair_count:excludedGlobal}};
   const required=Math.max(2,Math.ceil(eligible*.16)),proposals=[];
   for(let gy=0;gy<gyCount;gy++)for(let gx=0;gx<gxCount;gx++){
    const cell=tiles[gy][gx];if(cell.count<required)continue;
    const mean=cell.energy/cell.count,changed=cell.changed/cell.count,support=cell.count/eligible;
    const score=Math.min(1,.55*support+.25*Math.min(1,mean/30)+.20*Math.min(1,changed/.35));
    const spans=cell.spans;
    proposals.push({id:'motion_candidate_'+String(proposals.length+1).padStart(2,'0'),
     role_suggestion:'unclassified_motion_region',target:'请人工确认框内是什么',
     bbox:[Math.max(0,gx/gxCount-.02),Math.max(0,gy/gyCount-.02),Math.min(1,(gx+1)/gxCount+.02),Math.min(1,(gy+1)/gyCount+.02)].map(v=>Number(v.toFixed(4))),
     time_window:{start_seconds:Number(Math.min(...spans.map(x=>x[0])).toFixed(3)),end_seconds:Number(Math.max(...spans.map(x=>x[1])).toFixed(3))},
     expected_motion:'请人工描述应发生的动作',provenance:'local_pixel_motion_proposal',
     motion_score:Number(score.toFixed(3)),temporal_support_fraction:Number(support.toFixed(4)),
     mean_changed_ratio:Number(changed.toFixed(4)),mean_residual_energy:Number(mean.toFixed(3)),active_pair_count:cell.count,tile:[gx,gy]});
   }
   proposals.sort((a,b)=>b.motion_score-a.motion_score||b.active_pair_count-a.active_pair_count);
   proposals.splice(6);proposals.forEach((row,i)=>row.id='motion_candidate_'+String(i+1).padStart(2,'0'));
   return {proposals:proposals,diagnostics:{frame_count:frames.length,analysis_size:[width,outHeight],tile_grid:[gxCount,gyCount],eligible_local_pair_count:eligible,excluded_global_change_pair_count:excludedGlobal,required_temporal_hits:required}};
  }
  const scan=$('scanMotion'),proposalRoot=$('proposalResults');
  scan.disabled=!!ctx.manifest_exists;
  scan.addEventListener('click',async()=>{
   scan.disabled=true;select.disabled=true;loadButton.disabled=true;proposalRoot.textContent='正在分析本镜头的已核验证据帧…';status.textContent='本机正在统计不同时间点的局部画面变化…';
   try{
    const data=await proposeMotionFromVerifiedEvidence();
    proposalRoot.replaceChildren();
    if(!data.proposals||!data.proposals.length){proposalRoot.textContent='没有发现达到阈值的局部运动区域。你可以继续手动画框；这不等于动作一定没有发生。';}
    else{
     const intro=document.createElement('p');intro.className='hint';intro.textContent='找到 '+data.proposals.length+' 个候选区域。变化强度只表示像素变化频率，不代表识别出了人物或动作。请选最相关的框。';proposalRoot.append(intro);
     data.proposals.forEach(p=>{
      const card=document.createElement('div');card.className='roi';
      card.classList.add('proposal-card');
      const title=document.createElement('strong');title.textContent='候选框 '+p.id.replace('motion_candidate_','')+' · 变化强度 '+Math.round(p.motion_score*100)+'%';
      const map=document.createElement('div');map.className='proposal-map';map.setAttribute('aria-label','候选框在整张画面中的位置');
      const rect=document.createElement('div');rect.className='proposal-box';rect.style.left=(p.bbox[0]*100)+'%';rect.style.top=(p.bbox[1]*100)+'%';rect.style.width=((p.bbox[2]-p.bbox[0])*100)+'%';rect.style.height=((p.bbox[3]-p.bbox[1])*100)+'%';map.append(rect);
      const detail=document.createElement('div');detail.className='small';detail.textContent='约 '+p.time_window.start_seconds+'–'+p.time_window.end_seconds+' 秒 · 框的位置已在小图中标出';
      const add=document.createElement('button');add.type='button';add.className='primary';add.textContent='采用这个框';add.addEventListener('click',()=>{window.ShotROIAnnotator.addProposal(p.bbox,p.time_window);add.disabled=true;add.textContent='已加入下方标注';});
      card.append(title,map,detail,add);proposalRoot.append(card);
     });
    }
    status.textContent='运动区域提议已完成。选择合适的候选框后，填写它是什么、应该做什么动作。';
   }catch(e){proposalRoot.textContent='自动分析暂不可用：'+(e.message||String(e));status.textContent='你仍然可以直接在截图上手动画框。';}
   finally{scan.disabled=!!ctx.manifest_exists;select.disabled=!!ctx.manifest_exists;loadButton.disabled=!!ctx.manifest_exists;}
  });
  save.addEventListener('click',async()=>{
   try{
    if(ctx.manifest_exists)throw new Error('已有标注，本版禁止覆盖');
    if(!window.ShotROIAnnotator.isValidated())throw new Error('请先点“检查我的标注”，检查通过后再保存');
    const manifest=window.ShotROIAnnotator.getLatest();if(!manifest)throw new Error('没有可保存的标注内容');save.disabled=true;status.textContent='正在保存标注内容…';
    const result=await request('/api/jobs/'+encodeURIComponent(jid)+'/director-quality/roi-manifest/'+index,{method:'POST',body:JSON.stringify({manifest,expected_previous_sha256:''})});
    ctx.manifest_exists=true;window.ShotROIAnnotator.lock();save.textContent='已保存（只读）';status.textContent='保存成功。当前镜头已锁定为只读；这只是人工标注记录，不会自动改变质检结论。';
   }catch(e){status.textContent=e.message;save.disabled=!window.ShotROIAnnotator.isValidated();}
  });
  await loadSelected();
  if(ctx.manifest_exists){window.ShotROIAnnotator.showManifest(ctx.existing_manifest);select.disabled=true;loadButton.disabled=true;status.textContent='该镜头已有已保存的 ROI 标注（SHA256 '+ctx.existing_manifest_sha256+'）。原始锚点帧验证通过；已载入只读 JSON，可下载/复制；本入口禁止覆盖。';save.disabled=true;}
 }catch(e){panel.classList.remove('hidden');status.textContent='暂时无法读取当前镜头。请先在同一浏览器的工作台登录，再重新打开标注器。原因：'+(e.message||String(e));status.classList.add('error');save.disabled=true;}
})();
