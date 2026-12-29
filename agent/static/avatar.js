(function () {
  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle'; // idle | listening | thinking | speaking
      this.analyser = null;
      this.timeData = null;

      this.frames = {
        closed: this._loadImg(opts.imageUrl || '/static/sara_avatar.jpg'),
        mid: this._loadImg('/static/sara_mid.jpg'),
        open: this._loadImg('/static/sara_open.jpg'),
      };

      this.blinkTimer = 0;
      this.nextBlink = 2.6 + Math.random() * 2.5;
      this.blinkAmount = 0;
      this.mouthOpen = 0;
      this.mouthVel = 0;
      this.energySmooth = 0;
      this.thinkingSmooth = 0;
      this.lastTs = performance.now();
      this.rafId = null;
    }

    _loadImg(src) {
      const img = new Image();
      const holder = { img, ready: false };
      img.onload = () => { holder.ready = true; };
      img.src = src;
      if (img.complete && img.naturalWidth > 0) holder.ready = true;
      return holder;
    }

    setState(state) {
      this.state = state || 'idle';
    }

    setAnalyser(analyser) {
      this.analyser = analyser || null;
      this.timeData = analyser ? new Uint8Array(analyser.fftSize) : null;
    }

    start() {
      if (this.rafId) return;
      const tick = (now) => {
        const dt = Math.min(0.05, (now - this.lastTs) / 1000);
        this.lastTs = now;
        this._syncCanvasSize();
        this.update(dt, now / 1000);
        this.draw(now / 1000);
        this.rafId = requestAnimationFrame(tick);
      };
      this.rafId = requestAnimationFrame(tick);
    }

    stop() {
      if (this.rafId) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }

    _syncCanvasSize() {
      const cw = this.canvas.clientWidth;
      const ch = this.canvas.clientHeight;
      if (cw > 20 && ch > 20) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const tw = Math.round(cw * dpr);
        const th = Math.round(ch * dpr);
        if (this.canvas.width !== tw || this.canvas.height !== th) {
          this.canvas.width = tw;
          this.canvas.height = th;
        }
      }
    }

    update(dt, t) {
      this.blinkTimer += dt;
      if (this.blinkTimer >= this.nextBlink) {
        const phase = (this.blinkTimer - this.nextBlink) / 0.17;
        if (phase >= 1) {
          this.blinkAmount = 0;
          this.blinkTimer = 0;
          this.nextBlink = 2.4 + Math.random() * 3.2;
        } else {
          this.blinkAmount = Math.sin(phase * Math.PI);
        }
      } else {
        this.blinkAmount = 0;
      }

      let targetOpen = 0;
      let targetEnergy = 0;
      if (this.state === 'speaking') {
        if (this.analyser && this.timeData) {
          this.analyser.getByteTimeDomainData(this.timeData);
          let sumSq = 0;
          for (let i = 0; i < this.timeData.length; i++) {
            const s = (this.timeData[i] - 128) / 128;
            sumSq += s * s;
          }
          const rms = Math.sqrt(sumSq / this.timeData.length);
          targetEnergy = Math.min(1, rms * 5.2);
          targetOpen = rms > 0.008 ? Math.min(1.0, Math.pow(rms * 5.5, 0.80)) : 0.0;
        } else {
          targetOpen = 0.35 + Math.abs(Math.sin(t * 7.2)) * 0.45;
          targetEnergy = targetOpen;
        }
      }

      const stiffness = 175;
      const damping = 22;
      const acc = (targetOpen - this.mouthOpen) * stiffness - this.mouthVel * damping;
      this.mouthVel += acc * dt;
      this.mouthOpen = Math.max(0, Math.min(1.0, this.mouthOpen + this.mouthVel * dt));
      this.energySmooth += (targetEnergy - this.energySmooth) * Math.min(1, dt * 8);
      this.thinkingSmooth += ((this.state === 'thinking' ? 1 : 0) - this.thinkingSmooth) * Math.min(1, dt * 5);
    }

    draw(t) {
      const ctx = this.ctx;
      if (!ctx) return;
      const w = this.canvas.width;
      const h = this.canvas.height;
      ctx.clearRect(0, 0, w, h);

      const accentMap = {
        idle: '#58a6ff',
        listening: '#f85149',
        thinking: '#d29922',
        speaking: '#ff5ea8',
      };
      const accent = accentMap[this.state] || '#58a6ff';

      if (!this.transparent) {
        ctx.fillStyle = '#0b0f18';
        ctx.fillRect(0, 0, w, h);
      }

      const closed = this.frames.closed;
      if (!closed.ready || !closed.img.naturalWidth) {
        ctx.fillStyle = '#8b949e';
        ctx.font = `${Math.round(w * 0.04)}px sans-serif`;
        ctx.textAlign = 'center';
        ctx.fillText('Caricamento Sara...', w * 0.5, h * 0.5);
        return;
      }

      const side = Math.max(w, h) * 1.05;
      const drawX = (w - side) * 0.5;
      const drawY = (h - side) * 0.42;

      const breathY = Math.sin(t * 2.0) * (side * 0.004) - this.energySmooth * (side * 0.006);
      const swayX = Math.sin(t * 0.85) * (side * 0.003);
      const tilt = Math.sin(t * 0.75) * 0.010 + this.thinkingSmooth * 0.022 + this.energySmooth * Math.sin(t * 4.5) * 0.007;

      ctx.save();
      if (this.transparent) {
        ctx.beginPath();
        ctx.ellipse(w * 0.5, h * 0.5, w * 0.46, h * 0.48, 0, 0, Math.PI * 2);
        ctx.clip();
      }

      ctx.translate(w * 0.5 + swayX, h * 0.5 + breathY);
      ctx.rotate(tilt);
      ctx.translate(-w * 0.5, -h * 0.5);

      // Smooth 3-frame real-photo cross-fade (closed -> mid -> open), 0% synthetic artifacts!
      const m = this.mouthOpen;
      const midReady = this.frames.mid.ready;
      const openReady = this.frames.open.ready;

      if (m <= 0.02 || !midReady) {
        ctx.drawImage(closed.img, drawX, drawY, side, side);
      } else if (m < 0.45 || !openReady) {
        const blend = Math.min(1, m / 0.45);
        ctx.drawImage(closed.img, drawX, drawY, side, side);
        ctx.save();
        ctx.globalAlpha = blend;
        ctx.drawImage(this.frames.mid.img, drawX, drawY, side, side);
        ctx.restore();
      } else {
        const blend = Math.min(1, (m - 0.45) / 0.55);
        ctx.drawImage(this.frames.mid.img, drawX, drawY, side, side);
        ctx.save();
        ctx.globalAlpha = blend;
        ctx.drawImage(this.frames.open.img, drawX, drawY, side, side);
        ctx.restore();
      }

      // Natural blinking using real upper-eyelid skin texture
      if (this.blinkAmount > 0.03) {
        const iw = closed.img.naturalWidth;
        const ih = closed.img.naturalHeight;
        const eyes = [
          { u: 0.425, v: 0.342 },
          { u: 0.573, v: 0.342 },
        ];
        const ew = side * 0.034;
        const eh = side * 0.015;
        for (const eye of eyes) {
          const ex = drawX + side * eye.u;
          const ey = drawY + side * eye.v;
          const drop = eh * 1.9 * this.blinkAmount;
          ctx.save();
          ctx.beginPath();
          ctx.ellipse(ex, ey, ew, eh, 0, 0, Math.PI * 2);
          ctx.clip();
          ctx.drawImage(
            closed.img,
            iw * (eye.u - 0.035),
            ih * (eye.v - 0.025),
            iw * 0.070,
            ih * 0.022,
            ex - ew,
            ey - eh,
            ew * 2,
            drop + 2
          );
          ctx.restore();
        }
      }

      if (this.state !== 'idle') {
        ctx.strokeStyle = accent;
        ctx.lineWidth = Math.max(2, w * 0.012);
        ctx.globalAlpha = this.state === 'speaking' ? (0.35 + this.energySmooth * 0.45) : 0.45;
        ctx.strokeRect(2, 2, w - 4, h - 4);
        ctx.globalAlpha = 1;
      }

      ctx.restore();
    }
  }

  window.NexxxtHumanoidAvatar = NexxxtHumanoidAvatar;
})();
