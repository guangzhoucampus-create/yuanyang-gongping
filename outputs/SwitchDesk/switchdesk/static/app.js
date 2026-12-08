'use strict';
const $ = id => document.getElementById(id);
let token = location.hash.slice(1) || sessionStorage.getItem('switchdesk-token') || '';
if (token) sessionStorage.setItem('switchdesk-token', token);
history.replaceState(null, '', location.pathname);
let state = null, settingsSignature = '', settingsDirty = false, displaySignature = '', displayDirty = false, toastTimer, refreshing = false;
const busy = new Set(); let seenIncoming = '';
let uploading = false;
const labels = {queued:'等待发送',hashing:'正在校验',sending:'正在发送',receiving:'正在接收',complete:'已完成',failed:'传输失败',cancelled:'已取消',retried:'已重新发送'};
function text(id, value) { $(id).textContent = value; }
function toast(message, error=false) {
  const el = $('toast'); el.textContent = message; el.classList.remove('hidden'); el.classList.toggle('error',error);
  clearTimeout(toastTimer); toastTimer = setTimeout(()=>el.classList.add('hidden'), error?8500:4500);
}
async function api(path, data, method='POST') {
  const options = {method, headers:{'X-SwitchDesk-UI':token}};
  if (method !== 'GET') {options.headers['Content-Type']='application/json'; options.body=JSON.stringify(data || {});}
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '操作未完成');
  return result;
}
async function act(path, data, message) {
  try { const result = await api(path,data); if(message) toast(message); await refresh(); return result; }
  catch(error) {toast(error.message,true); throw error;}
}
function click(id, fn) {
  $(id).addEventListener('click',async()=>{
    if ($(id).disabled) return;
    $(id).disabled=true; busy.add(id);
    try {await fn();} catch(error) { /* act presents the error */ }
    finally {busy.delete(id); $(id).disabled=false; if(state) render(state);}
  });
}
function page(name) {
  for(const p of ['desk','transfers','settings']) {
    $('page-'+p).classList.toggle('hidden',p!==name);
    document.querySelector(`[data-page="${p}"]`).classList.toggle('active',p===name);
  }
  text('page-label',{desk:'工作台',transfers:'传输记录',settings:'设备与设置'}[name]);
  if(name==='settings' && state && !settingsDirty) fillSettings(state);
}
document.querySelectorAll('[data-page]').forEach(el=>el.addEventListener('click',()=>page(el.dataset.page)));
document.querySelectorAll('[data-goto]').forEach(el=>el.addEventListener('click',()=>page(el.dataset.goto)));
if(localStorage.getItem('switchdesk-theme')==='dark')document.body.classList.add('dark');
$('theme').addEventListener('click',()=>{document.body.classList.toggle('dark');localStorage.setItem('switchdesk-theme',document.body.classList.contains('dark')?'dark':'light');});
function connectDialog() {if(!$('connect-dialog').open)$('connect-dialog').showModal();api('/api/discover').then(refresh).catch(error=>toast(error.message,true));}
$('open-manual').onclick=()=>{connectDialog();document.querySelector('.manual-pair').open=true;document.querySelector('.manual-pair').scrollIntoView({behavior:'smooth',block:'start'});};
$('pair-button').onclick=connectDialog;$('connect-top').onclick=connectDialog;
$('close-connect').onclick=()=>$('connect-dialog').close();
click('discover',()=>act('/api/discover',{},'正在重新寻找同一局域网的设备'));
click('accept-pair',async()=>{const offer=state?.easy_pair?.incoming;if(!offer)return;await act('/api/pair-accept',{request_id:offer.request_id,safety_code:offer.safety_code},'已接受，请在发起端完成确认。');});
click('reject-pair',async()=>{const offer=state?.easy_pair?.incoming;if(offer)await act('/api/pair-reject',{request_id:offer.request_id});});
click('generate-code',()=>act('/api/pair-code',{},'配对码已生成，请在另一台电脑输入'));
$('pair-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=event.submitter;button.disabled=true;
  try {await act('/api/pair',{address:$('peer-address').value,code:$('peer-code').value},'已建立连接，请核对两端安全码');}
  catch(error) {} finally {button.disabled=false;}
});
click('confirm-pair',async()=>{
  await act('/api/confirm',{safety_code:state.safety_code},'本机已确认。另一台也确认后即可使用。');
  $('connect-dialog').close();
});
async function unpairCurrent() {
  if(!state?.peer || busy.has('unpair-current'))return;
  if(!confirm('解除与“'+state.peer.name+'”的本机配对？键鼠共享将停止。即使对端离线也可解除；重新配对前，请在另一台电脑也解除旧配对。'))return;
  busy.add('unpair-current');
  try {
    await act('/api/unpair',{},'本机已解除配对。请在另一台电脑也解除旧配对，再重新连接。');
    $('peer-address').value='';$('peer-code').value='';seenIncoming='';
    api('/api/discover').then(refresh).catch(()=>{});
  } finally {busy.delete('unpair-current');}
}
click('unpair',unpairCurrent);
click('connect-unpair',unpairCurrent);
click('switch',async()=>{
  if($('switch-share').checked)await act('/api/control',{source:'local',switch:true},'已请求切屏并启用本机键鼠转发。紧急返回：Ctrl + Alt + Shift + Backspace');
  else {const result=await act('/api/switch');toast(result.message || '切屏指令已发送，请确认实际画面。');}
});
click('control-local',()=>act('/api/control',{source:'local',switch:true},'正在转发本机键鼠。紧急返回：Ctrl + Alt + Shift + Backspace'));
click('control-peer',()=>act('/api/control',{source:'peer',switch:true},'已请求使用对端键鼠控制本机。'));
click('confirm-control',()=>act('/api/control-confirm',{},'键鼠共享已确认，可继续使用。'));
click('stop',()=>act('/api/stop',{},'已退出键鼠共享，两端恢复各自操作。'));
click('diagnostics',async()=>{const result=await act('/api/diagnostics');toast('诊断报告已保存：'+result.path);});
click('clipboard-send',()=>{$('text-dialog').showModal();$('text-content').focus();});
$('close-text').onclick=()=>$('text-dialog').close();
$('text-form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;try{await act('/api/text',{text:$('text-content').value},'文字已送达对端');$('text-content').value='';$('text-dialog').close();}catch(error){}finally{button.disabled=false;}};
for(const id of ['open-received','open-received-2'])click(id,()=>act('/api/open-received'));
$('show-display').onclick=()=>{page('desk');$('display-form').scrollIntoView({behavior:'smooth',block:'center'});};
click('scan',async()=>{await act('/api/displays',{},'检测完成');if(state){if(!displayDirty)fillDisplay(state);else populateDisplays(state,$('setting-display').value);}});
$('close-identify').onclick=()=>$('identify-dialog').close();
click('match-input',async()=>{
  const result=await act('/api/identify-input',{display:$('setting-display').value,alternate_input:$('setting-alternate').checked});
  if(result.identified){displayDirty=false;await refresh();if(state)fillDisplay(state);toast(result.message);return;}
  text('identify-message',result.reported?'已读取显示器支持的接口。请选择这台电脑接入的插口：':result.message);
  const choices=$('identify-candidates');choices.replaceChildren();
  for(const candidate of result.candidates){
    const button=element('button','button secondary',candidate.label);button.type='button';
    button.onclick=async()=>{for(const item of choices.querySelectorAll('button'))item.disabled=true;try{await act('/api/confirm-input',{token:result.token,value:candidate.value},'本机接口已保存，请先测试画面切换');displayDirty=false;await refresh();if(state)fillDisplay(state);$('identify-dialog').close();}catch(error){for(const item of choices.querySelectorAll('button'))item.disabled=false;}};
    choices.append(button);
  }
  $('identify-dialog').showModal();
});
click('read-input',async()=>{
  const result=await act('/api/read-input',{display:$('setting-display').value,alternate_input:$('setting-alternate').checked});
  const value=String(result.value);
  $('setting-input').value=['15','16','17','18','21','27'].includes(value)?value:'custom';
  $('custom-input').value=value;inputCustom();displayDirty=true;toast(`读到当前接口 ${value}。请点击“保存接口”。`);
});
function inputCustom() {$('custom-input-label').classList.toggle('hidden',$('setting-input').value!=='custom');}
$('setting-input').addEventListener('change',inputCustom);
$('settings-form').addEventListener('input',()=>{settingsDirty=true;});
$('display-form').addEventListener('input',()=>{displayDirty=true;});
function displayData() {
  return {display:$('setting-display').value,input:Number($('setting-input').value==='custom'?$('custom-input').value:$('setting-input').value),alternate_input:$('setting-alternate').checked};
}
$('display-form').addEventListener('submit',async e=>{
  e.preventDefault();const button=e.submitter;button.disabled=true;
  try {await act('/api/settings',displayData(),'本机接口已保存');displayDirty=false;if(state)fillDisplay(state);}catch(error){}finally{button.disabled=false;}
});
$('settings-form').addEventListener('submit',async e=>{
  e.preventDefault();const button=e.submitter;button.disabled=true;
  try {await act('/api/settings',{receive_dir:$('setting-directory').value,clipboard:$('setting-clipboard').checked},'设置已保存');settingsDirty=false;if(state)fillSettings(state);}catch(error){}finally{button.disabled=false;}
});
click('test-local',async()=>{
  if(!confirm('将保存首页接口配置，并向显示器发送切换到本机输入的指令，继续？'))return;
  await act('/api/settings',displayData());displayDirty=false;
  const result=await act('/api/switch-local');toast(result.message || '指令已发送，请以显示器实际画面为准。');
});
function populateDisplays(s,preferred) {
  const select=$('setting-display');select.replaceChildren();
  const items=s.display.items || [];
  if(!items.length) {const opt=document.createElement('option');opt.value='';opt.textContent='未检测到可控制的显示器';select.append(opt);}
  for(const item of items) {const opt=document.createElement('option');opt.value=item.id;opt.textContent=item.name;select.append(opt);}
  if(preferred && !items.some(item=>item.id===preferred)) {const opt=document.createElement('option');opt.value=preferred;opt.textContent='已保存的显示器 '+preferred+'（待重新检测）';select.append(opt);}
  select.value=preferred || (items.length===1?items[0].id:'');
}
function fillDisplay(s) {
  populateDisplays(s,s.settings.display);
  const value=String(s.settings.input);
  $('setting-input').value=['0','15','16','17','18','21','27'].includes(value)?value:'custom';
  $('custom-input').value=s.settings.input || '';
  $('setting-alternate').checked=s.settings.alternate_input;
  inputCustom();displaySignature=JSON.stringify([s.settings.display,s.settings.input,s.settings.alternate_input,s.display]);
}
function fillSettings(s) {
  $('setting-directory').value=s.settings.receive_dir;
  $('setting-clipboard').checked=s.settings.clipboard;
  settingsSignature=JSON.stringify([s.settings.receive_dir,s.settings.clipboard]);
}
function renderNearby(s) {
  const discovery=s.discovery || {devices:[]};
  $('paired-connection').classList.toggle('hidden',!s.peer);
  text('paired-connection-name',s.peer?`已配对：${s.peer.name} · 上次地址 ${s.peer.host}`:'');
  $('connect-unpair').disabled=!s.peer || busy.has('unpair-current');
  const signature=JSON.stringify([discovery.devices?.map(({id,name,host,platform,available})=>({id,name,host,platform,available})),s.peer?.id,s.easy_pair?.outgoing?.status,s.easy_pair?.incoming?.status]);
  const list=$('nearby-devices');
  if(list.dataset.signature!==signature){
    list.dataset.signature=signature;list.replaceChildren();
    if(!discovery.devices?.length)list.append(element('p','empty-state','尚未发现设备。请在另一台电脑启动新版鸳鸯共屏。'));
    for(const device of discovery.devices || []){
      const row=element('div','nearby-device'),details=element('div','');
      details.append(element('strong','',device.name),element('small','',`${device.platform==='Darwin'?'Mac':device.platform} · ${device.host} · ${device.available?'可以配对':'已有连接'}`));
      const paired=device.id===s.peer?.id;
      const button=element('button',paired?'button danger-outline small':'button secondary small',paired?'解除配对':'配对');
      button.disabled=paired?busy.has('unpair-current'):Boolean(s.peer) || !device.available || s.easy_pair?.outgoing?.status==='pending' || s.easy_pair?.incoming?.status==='pending';
      button.onclick=async()=>{if(paired){try{await unpairCurrent();}catch(error){}return;}button.disabled=true;try{await act('/api/pair-request',{id:device.id},'请求已发送，请在另一台电脑上接受。');}catch(error){button.disabled=false;}};
      row.append(element('span','device-icon',device.platform==='Darwin'?'M':'W'),details,button);list.append(row);
    }
  }
  text('discovery-note',discovery.error || '自动发现使用局域网 UDP 45872；未出现时可重新搜索，或展开手动连接。');
  const incoming=s.easy_pair?.incoming,outgoing=s.easy_pair?.outgoing;
  const showIncoming=incoming && (incoming.status==='pending' || (incoming.status==='accepted' && s.peer?.id===incoming.identity.id));
  $('incoming-pair').classList.toggle('hidden',!showIncoming);
  if(showIncoming){
    text('incoming-title',incoming.status==='pending'?`${incoming.identity.name} 请求配对`:'已接受配对，等待另一端完成');text('incoming-code',incoming.safety_code);
    $('accept-pair').disabled=incoming.status!=='pending' || busy.has('accept-pair');$('reject-pair').classList.toggle('hidden',incoming.status!=='pending');
    if(incoming.status==='pending' && seenIncoming!==incoming.request_id){seenIncoming=incoming.request_id;connectDialog();}
  }
  const showOutgoing=outgoing && outgoing.status!=='accepted';$('outgoing-pair').classList.toggle('hidden',!showOutgoing);
  if(showOutgoing){text('outgoing-title',`配对 ${outgoing.identity.name}`);text('outgoing-code',outgoing.safety_code);text('outgoing-note',outgoing.status==='pending'?'请切到另一台电脑，在同样安全码的请求上点击接受。':outgoing.error || {rejected:'对方已拒绝，可重新点击配对。',expired:'请求已过期，可重新点击配对。',failed:'请求失败，请重试。',cancelled:'配对已取消。'}[outgoing.status] || outgoing.status);}
}
function bytes(n){if(n<1024)return n+' B';if(n<1024**2)return (n/1024).toFixed(1)+' KB';if(n<1024**3)return (n/1024**2).toFixed(1)+' MB';return(n/1024**3).toFixed(2)+' GB';}
function transferList(s) {
  const seen=new Set(),result=[];
  for(const task of [...s.tasks,...s.history]){if(!seen.has(task.id)){seen.add(task.id);result.push(task);}}
  return result.sort((a,b)=>b.created-a.created);
}
function element(tag,cls,value){const el=document.createElement(tag);if(cls)el.className=cls;if(value!==undefined)el.textContent=value;return el;}
function renderTransfers(s) {
  const tasks=transferList(s);text('transfer-count',tasks.filter(x=>['queued','sending','hashing','receiving'].includes(x.status)).length);
  const signature=JSON.stringify(tasks);
  if($('history-list').dataset.signature===signature)return;
  $('history-list').dataset.signature=signature;
  const recent=$('recent-list'),history=$('history-list');recent.replaceChildren();history.replaceChildren();
  if(!tasks.length){recent.append(element('div','empty-state','还没有传输记录'));history.append(element('div','empty-state','还没有传输记录。连接设备后，选择或拖入文件即可发送。'));return;}
  for(const task of tasks.slice(0,3)) {
    const row=element('div','file-item'), icon=element('span','file-item-icon',task.direction==='send'?'↗':'↙'),content=element('div','file-item-content');
    content.append(element('strong','',task.name),element('small','',`${task.direction==='send'?'发送':'接收'} · ${bytes(task.size)}`));
    const status=element('span','file-status'+(task.status==='failed'?' failed':''),labels[task.status]||task.status);
    if(task.error)status.title=task.error;row.append(icon,content,status);recent.append(row);
  }
  for(const task of tasks) {
    const row=element('div','history-row'),name=element('span','',task.name);
    name.append(element('small','',new Date(task.created*1000).toLocaleString('zh-CN')));
    const status=element('div',''),label=element('span','file-status'+(task.status==='failed'?' failed':''),labels[task.status]||task.status);status.append(label);
    if(task.error)status.append(element('small','',task.error));
    if(['sending','receiving','hashing','queued'].includes(task.status)){
      const pct=task.size?Math.min(100,Math.floor(task.done/task.size*100)):0;
      const progress=element('progress','');progress.max=100;progress.value=pct;progress.setAttribute('aria-label',`传输进度 ${pct}%`);status.append(progress);
      status.append(element('small','',`${bytes(task.done)} / ${bytes(task.size)}`));
    }
    if((['queued','sending','hashing'].includes(task.status) && task.direction==='send') || task.status==='failed') {
      const actions=element('div','history-actions'),button=element('button','inline-link',task.status==='failed'?'重试':'取消');
      button.onclick=()=>act(task.status==='failed'?'/api/retry':'/api/cancel',{id:task.id}).catch(()=>{});actions.append(button);status.append(actions);
    }
    row.append(name,element('span','',task.direction==='send'?'↗ 发送':'↙ 接收'),element('span','',bytes(task.size)),status);history.append(row);
  }
}
function render(s) {
  const peer=s.peer,verified=peer?.verified,online=s.online && verified;
  text('local-name',s.identity.name);text('local-platform',s.identity.platform==='Darwin'?'macOS':s.identity.platform);
  text('peer-name',peer?.name || '还未连接设备');text('peer-platform',peer?(peer.platform==='Darwin'?'macOS':peer.platform):'在另一台电脑上启动鸳鸯共屏');
  text('header-status',!peer?'等待连接':!verified?'等待安全核验':online?'设备已连接':'等待对端上线');
  $('header-dot').classList.toggle('muted',!online);text('link-status',online?'加密直连':peer?'待两端确认':'等待配对');
  text('monitor-symbol',s.identity.platform==='Darwin'?'M':'W');text('target-symbol',!peer?'?':peer.platform==='Darwin'?'M':'W');
  text('switch-label',peer?`切到 ${peer.name}`:'连接另一台电脑');
  const configured=Boolean(s.settings.display && s.settings.input);
  const peerMissing=s.remote?.display_configured===false;
  $('switch').disabled=!online || !configured || peerMissing || busy.has('switch');
  if(online && !configured)text('switch-label','先在首页保存本机接口');
  else if(online && peerMissing)text('switch-label','请在对端首页设置接口');$('control-local').disabled=!online || busy.has('control-local');$('control-peer').disabled=!online || busy.has('control-peer');
  $('clipboard-send').disabled=false;
  $('text-form').querySelector('button[type=submit]').disabled=!online;
  renderTextInbox(s.texts || []);
  $('control-confirm-panel').classList.toggle('hidden',!s.control_confirmation);text('control-seconds',String(s.control_remaining || 0));
  const mode={local:'各自操作',sending:'本机 → 对端',receiving:'对端 → 本机'}[s.mode];text('input-mode',mode);$('stop').textContent=s.mode==='receiving'?'停止共享 · 释放对端键鼠':'停止共享 · 恢复本机键鼠';
  $('control-local').classList.toggle('selected',s.mode==='sending');$('control-peer').classList.toggle('selected',s.mode==='receiving');
  $('stop').disabled=s.mode==='local';
  text('permission-note',s.input.error || (!s.input.accessibility || !s.input.listen?'网络键鼠需要辅助功能与输入监控权限，请前往设置查看。':'先切屏，再共享。来源电脑会暂停本机键鼠操作；目标端须在 20 秒内确认，超时自动释放。'));
  text('display-status',configured?'显示器输入已配置 · 切屏仍需实际验证':'首次使用，请配置两端显示器输入');
  $('display-dot').classList.toggle('muted',!configured);
  text('display-config-tag',configured?'本机接口已保存':'等待自动识别');
  const invalidInput=configured && s.settings.input>255;
  const mismatch=invalidInput || (configured && s.display.current_input && s.display.current_input!==s.settings.input);
  const warning=$('display-warning');warning.classList.toggle('hidden',configured && !peerMissing && !mismatch);
  warning.textContent=invalidInput?'之前保存的接口信息不可靠，请点击“自动识别本机接口”重新设置。':!configured?'当前画面是本机时，点击“自动识别本机接口”即可。':peerMissing?'对端还未设置接口。请在对端首页读取并保存，否则无法切回。':mismatch?`上次检测到输入 ${s.display.current_input}，已保存的是 ${s.settings.input}。如果当前显示本机，请读取当前接口并重新保存。`:'';
  text('runtime-notice',s.error || '');$('runtime-notice').classList.toggle('hidden',!s.error);
  const notice=$('connection-notice');notice.classList.toggle('hidden',!peer || (verified && online));
  if(peer)notice.textContent=!verified?'已建立初始连接。请在两端核对相同的安全码后确认，功能才会开放。':'对端尚未就绪。请确认另一台电脑已启动双栖、完成安全码确认，且防火墙允许局域网端口。';
  text('pair-code',s.pairing.code || '— — — — — —');
  text('pair-code-note',s.pairing.code?`剩余 ${Math.max(0,Math.ceil(s.pairing.expires-Date.now()/1000))} 秒 · 最多尝试 5 次`:'有效期 2 分钟，最多尝试 5 次。');
  $('safety-panel').classList.toggle('hidden',!peer || verified);text('safety-code',s.safety_code);
  $('generate-code').disabled=Boolean(peer);
  $('pair-form').querySelector('button').disabled=Boolean(peer);
  text('pair-message',verified?'本机已确认安全码；请确保另一台也已确认。':peer?'请核对安全码后，在两台电脑分别确认。':'请勿把配对码分享给不信任的人。');
  const traces=s.switch_trace || [];
  text('switch-trace',traces.map(t=>`${t.route}：${t.error || (t.verified?'已读回确认':t.observed_input!=null?'读回输入 '+t.observed_input+'，与目标不符':'指令已发送，未读回确认')}`).join('；'));
  $('switch-trace').classList.toggle('hidden',!traces.length);
  text('scan-message',s.display.message || '尚未检测');
  renderLocalAddresses(s);
  text('settings-peer',peer?`${peer.name} · ${peer.host}:${peer.port} · ${verified?'本机已核验':'待核验'}`:'尚未配对');
  text('action-status',s.action || '');
  const permissions=$('permission-status');permissions.replaceChildren();
  for(const [label,ok] of [['辅助功能 / 输入注入',s.input.accessibility],['系统输入监听',s.input.listen]])permissions.append(element('span','',`${ok?'✓':'○'} ${label}${ok?' · 已就绪':' · 待授权'}`));
  permissions.append(element('span','',`显示器切换 · ${configured?'已配置，待实测':'待配置'}`));
  if(!settingsDirty && settingsSignature!==JSON.stringify([s.settings.receive_dir,s.settings.clipboard]))fillSettings(s);
  if(!displayDirty && displaySignature!==JSON.stringify([s.settings.display,s.settings.input,s.settings.alternate_input,s.display]))fillDisplay(s);
  renderNearby(s);
  renderTransfers(s);
}
async function refresh() {
  if(refreshing)return;refreshing=true;
  try {state=await api('/api/state',undefined,'GET');render(state);}catch(error){text('header-status','控制台连接中断');$('header-dot').classList.add('muted');}
  finally{refreshing=false;}
}
function chooseFiles(){if(!state?.online){toast('请先连接设备，并在两端确认安全码。',true);return;}$('file-picker').click();}
$('drop-zone').onclick=chooseFiles;
$('drop-zone').onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();chooseFiles();}};
for(const name of ['dragenter','dragover'])$('drop-zone').addEventListener(name,e=>{e.preventDefault();$('drop-zone').classList.add('dragover');});
for(const name of ['dragleave','drop'])$('drop-zone').addEventListener(name,e=>{e.preventDefault();$('drop-zone').classList.remove('dragover');});
$('drop-zone').addEventListener('drop',e=>{
  const items=Array.from(e.dataTransfer.items || []);
  if(items.some(item=>item.webkitGetAsEntry?.()?.isDirectory)){toast('文件夹请使用“发送文件夹 ZIP”入口。',true);return;}
  uploadFiles(Array.from(e.dataTransfer.files));
});
$('file-picker').addEventListener('change',e=>{uploadFiles(Array.from(e.target.files));e.target.value='';});
function uploadOne(file) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();xhr.open('POST','/api/upload?name='+encodeURIComponent(file.name));xhr.setRequestHeader('X-SwitchDesk-UI',token);
    xhr.upload.onprogress=e=>{if(e.lengthComputable)text('upload-progress',`准备发送 ${file.name} · ${Math.round(e.loaded/e.total*100)}%`);};
    xhr.onload=()=>{try{const result=JSON.parse(xhr.responseText);if(xhr.status!==200)reject(new Error(result.error));else resolve(result);}catch(error){reject(error);}};
    xhr.onerror=()=>reject(new Error('文件暂存失败，请检查应用是否运行'));xhr.send(file);
  });
}
async function uploadFiles(files) {
  if(uploading){toast('请等待当前文件暂存完成。');return;}
  if(!state?.online){toast('请先连接设备，并在两端确认安全码。',true);return;}
  uploading=true;$('upload-progress').classList.remove('hidden');
  try {for(const file of files){if(file.size>10*1024**3)throw new Error('单个文件最大 10 GB');await uploadOne(file);await refresh();}toast('已加入发送队列，可在传输记录查看进度。');}
  catch(error){toast(error.message,true);}finally{uploading=false;$('upload-progress').classList.add('hidden');}
}
$('folder-send').onclick=()=>{if(!state?.online){toast('请先连接设备。',true);return;}$('folder-dialog').showModal();};
$('close-folder').onclick=()=>$('folder-dialog').close();
$('folder-form').addEventListener('submit',async e=>{
  e.preventDefault();const button=e.submitter;button.disabled=true;button.textContent='正在打包…';
  try{await act('/api/send-folder',{path:$('folder-path').value},'文件夹已打包并加入发送队列');$('folder-dialog').close();}catch(error){}finally{button.disabled=false;button.textContent='打包并发送 →';}
});
if(!token)toast('请使用启动窗口显示的完整控制台链接。',true);
refresh().then(()=>api('/api/displays').then(refresh).catch(error=>toast('显示器检测：'+error.message,true)));
setInterval(refresh,1300);

let addressSignature='';
async function copyAddress(value) {
  try {await navigator.clipboard.writeText(value);}
  catch(error) {
    const field=document.createElement('textarea');field.value=value;field.setAttribute('readonly','');field.style.position='fixed';field.style.opacity='0';document.querySelector('.manual-content').append(field);field.select();
    const copied=document.execCommand('copy');field.remove();if(!copied)throw new Error('复制失败，请选中地址手动复制。');
  }
  toast('本机地址已复制，请粘贴到另一台电脑。');
}
function renderLocalAddresses(s) {
  const signature=JSON.stringify([s.addresses,s.peer_port]);if(signature===addressSignature)return;addressSignature=signature;
  const list=$('local-addresses');list.replaceChildren();
  if(!s.addresses.length){list.append(element('p','hint','未检测到局域网地址，请连接 Wi-Fi 或有线网络。'));return;}
  for(const ip of s.addresses){const address=`${ip}:${s.peer_port}`;const row=element('div','local-address-row');const code=element('code','',address);const button=element('button','button secondary small','复制地址');button.type='button';button.setAttribute('aria-label','复制本机地址 '+address);button.onclick=()=>copyAddress(address).catch(error=>toast(error.message,true));row.append(code,button);list.append(row);}
}

let textSignature='';
function renderTextInbox(messages){
  const signature=JSON.stringify(messages);if(signature===textSignature)return;textSignature=signature;
  const inbox=$('text-inbox');inbox.replaceChildren();
  for(const message of messages){const row=element('div','received-text');row.append(element('strong','','收到的文字'));row.append(element('pre','',message.text));const button=element('button','button secondary small','复制文字');button.type='button';button.onclick=async()=>{try{await navigator.clipboard.writeText(message.text);toast('文字已复制');}catch(error){const area=row.querySelector('pre');const range=document.createRange();range.selectNodeContents(area);const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);if(document.execCommand('copy'))toast('文字已复制');else toast('请选中文字手动复制',true);}};row.append(button);inbox.append(row);}
}

$('close-legal').onclick=()=>$('legal-dialog').close();
async function openLegal(kind){
  if(!['terms','privacy','third-party'].includes(kind))return;
  text('legal-title',kind==='terms'?'用户协议':kind==='privacy'?'隐私协议':'第三方许可证');
  text('legal-content','正在读取…');
  if(!$('legal-dialog').open)$('legal-dialog').showModal();
  try{const response=await fetch('/'+kind+'.html');if(!response.ok)throw new Error('协议暂时无法读取');const document=new DOMParser().parseFromString(await response.text(),'text/html');const content=document.querySelector('.legal-main');if(!content)throw new Error('协议内容缺失');$('legal-content').replaceChildren(...Array.from(content.childNodes));$('legal-dialog').scrollTop=0;}
  catch(error){text('legal-content',error.message);}
}
for(const link of document.querySelectorAll('[data-legal]'))link.onclick=event=>{event.preventDefault();openLegal(link.dataset.legal);};
$('legal-content').onclick=event=>{const link=event.target.closest('a');if(!link)return;const name=link.getAttribute('href');if(['terms.html','privacy.html','third-party.html'].includes(name)){event.preventDefault();openLegal(name.split('.')[0]);}};
