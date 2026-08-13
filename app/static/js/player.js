// 听力播放器：强制播放次数限制、禁拖拽/循环、共用音频计数、错题复盘无限回放
// 用法： const p = new ListeningPlayer(opts)
class ListeningPlayer {
  constructor(opts){
    this.textId = opts.textId;
    this.audioUrl = opts.audioUrl;
    this.maxPlay = opts.maxPlay;
    this.remaining = opts.remaining;
    this.unlimited = opts.unlimited;   // 错题复盘或已提交 -> 无限回放
    this.mode = opts.mode || 'practice';
    this.btn = opts.btnEl;
    this.info = opts.infoEl;
    this.audio = new Audio(this.audioUrl);
    this.audio.loop = false;           // 关闭循环
    this.playing = false;
    this._bind();
    this.render();
  }

  _bind(){
    this.btn.addEventListener('click', ()=>this.toggle());
    // 播放结束
    this.audio.addEventListener('ended', ()=>{ this.playing=false; this.render(); });
    // 禁止拖拽进度：监听 seeking，将其拉回（除非无限回放）
    this.audio.addEventListener('seeking', ()=>{
      if(this.unlimited) return;
      // 允许从头播放，但禁止任意跳转（此处简单拦截：只允许自然播放）
      if(Math.abs(this.audio.currentTime - this._allowedTime) > 1.2){
        this.audio.currentTime = this._allowedTime || 0;
      }
    });
    this.audio.addEventListener('timeupdate', ()=>{ this._allowedTime = this.audio.currentTime; });
  }

  async toggle(){
    if(this.playing){
      this.audio.pause();          // 暂停不计入次数
      this.playing=false;
      this.render();
      return;
    }
    // 开始一次新的有效播放
    if(!this.unlimited && this.remaining<=0){
      toast('播放次数已用完'); this.render(); return;
    }
    // 从头播放（正规听力：不允许中途拖拽续播）
    if(this.audio.ended || this.audio.currentTime===0 || !this._counted){
      // 消耗一次播放（服务端计数，防前端绕过）
      if(!this.unlimited){
        const {status,data}=await api(`/student/api/practice/${this.textId}/play?mode=${this.mode}`,{method:'POST'});
        if(status===429 || data.code===2){ toast('播放次数已用完'); this.remaining=0; this.render(); return; }
        this.remaining = data.data.remaining;
        this.unlimited = data.data.unlimited;
      }
      this.audio.currentTime=0;
      this._counted=true;
    }
    try{ await this.audio.play(); this.playing=true; }
    catch(e){ toast('音频加载失败'); }
    this.render();
  }

  // 提交作答后解锁无限回放
  unlock(){ this.unlimited=true; this.render(); }

  render(){
    const locked = !this.unlimited && this.remaining<=0 && !this.playing;
    this.btn.disabled = locked;
    this.btn.textContent = this.playing ? '⏸' : '▶';
    if(this.unlimited){
      this.info.innerHTML = `<b>可无限回放</b><div class="muted">复盘/已提交模式</div>`;
    }else{
      this.info.innerHTML = `<b>剩余播放次数：${this.remaining} / ${this.maxPlay}</b>
        <div class="muted">${locked?'次数已用完，播放器已锁定':'仅完整播放计入次数，暂停不计'}</div>`;
    }
  }
}
