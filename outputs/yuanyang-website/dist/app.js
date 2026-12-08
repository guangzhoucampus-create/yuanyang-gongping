const screen=document.querySelector('#demo-screen');
let activeDemo='mac',transitionTimer;
const configurations={mac:{os:'macOS',title:'创作，保持灵感。',file:'灵感与方案.pdf',status:'正在显示 Mac mini'},windows:{os:'Windows',title:'执行，专注每一步。',file:'项目进度与交付.zip',status:'正在显示 Windows 主机'}};
for(const button of document.querySelectorAll('[data-demo]'))button.addEventListener('click',()=>{
  if(activeDemo===button.dataset.demo)return;activeDemo=button.dataset.demo;clearTimeout(transitionTimer);screen.classList.add('switching');
  for(const item of document.querySelectorAll('[data-demo]')){const selected=item===button;item.classList.toggle('active',selected);item.setAttribute('aria-pressed',String(selected));}
  const state=configurations[activeDemo];screen.classList.toggle('windows',activeDemo==='windows');
  transitionTimer=setTimeout(()=>{document.querySelector('#demo-os').textContent=state.os;document.querySelector('#demo-title').textContent=state.title;document.querySelector('#demo-file').textContent=state.file;document.querySelector('#demo-status').textContent=state.status;screen.classList.remove('switching');},170);
});
