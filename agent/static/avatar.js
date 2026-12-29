(function () {
  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle'; // idle | listening | thinking | speaking
      this.analyser = null;
      this.freqData = null;

      this.img = new Image();
      this.imgReady = false;
      this.img.onload = () => { this.imgReady = true; };
      this.img.src = opts.imageUrl || '/static/sara_avatar.jpg';

      this.blinkTimer = 0;
      this.nextBlink = 2.6 + Math.random() * 2.5;
      this.blinkAmount = 0;
      this.mouthOpen = 0;
      this.mouthRound = 0;
      this.energySmooth = 0;
      this.lastTs = performance.now();
      this.rafId = null;
    }

    setState(state) {
      this.state = state || 'idle';
    }

    setAnalyser(analyser) {
      this.analyser = analyser || null;
      this.freqData = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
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
        const phase = (this.blinkTimer - this.nextBlink) / 0.16;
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
      let targetRound = 0;
      let targetEnergy = 0;
      if (this.state === 'speaking') {
        if (this.analyser && this.freqData) {
          this.analyser.getByteFrequencyData(this.freqData);
          const n = this.freqData.length;
          let low = 0, mid = 0, high = 0;
          const b1 = Math.max(1, Math.floor(n * 0.25));
          const b2 = Math.max(b1 + 1, Math.floor(n * 0.65));
          for (let i = 0; i < b1; i++) low += this.freqData[i];
          for (let i = b1; i < b2; i++) mid += this.freqData[i];
          for (let i = b2; i < n; i++) high += this.freqData[i];
          low /= b1 * 255;
          mid /= Math.max(1, b2 - b1) * 255;
          high /= Math.max(1, n - b2) * 255;
          targetEnergy = Math.min(1, low * 0.9 + mid * 1.1);
          targetOpen = Math.min(1, (low * 0.55 + mid * 0.95) * 1.35);
          targetRound = Math.min(1, low * 0.8 - high * 0.35 + 0.2);
        } else {
          targetOpen = 0.25 + Math.abs(Math.sin(t * 11)) * 0.45;
          targetRound = 0.3 + Math.abs(Math.cos(t * 7)) * 0.3;
          targetEnergy = targetOpen;
        }
      }
      const lerpSpeed = targetOpen > this.mouthOpen ? 19 : 13;
      this.mouthOpen += (targetOpen - this.mouthOpen) * Math.min(1, dt * lerpSpeed);
      this.mouthRound += (targetRound - this.mouthRound) * Math.min(1, dt * 10);
      this.energySmooth += (targetEnergy - this.energySmooth) * Math.min(1, dt * 10);
    }

    draw(t) {
      const ctx = this.ctx;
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

      if (!this.imgReady) {
        ctx.fillStyle = '#8b949e';
        ctx.font = `${Math.round(w * 0.04)}px sans-serif`;
        ctx.textAlign = 'center';
        ctx.fillText('Caricamento avatar...', w * 0.5, h * 0.5);
        return;
      }

      // Preserve 1:1 aspect ratio cleanly ("cover" crop centered on face) -> NEVER squished!
      const side = Math.max(w, h) * 1.04;
      const drawX = (w - side) * 0.5;
      const drawY = (h - side) * 0.42;

      const breathY = Math.sin(t * 2.0) * (side * 0.004) - this.energySmooth * (side * 0.006);
      const swayX = Math.sin(t * 0.85) * (side * 0.003);
      const tilt = Math.sin(t * 0.75) * 0.012 + (this.state === 'thinking' ? 0.025 : 0) + this.energySmooth * Math.sin(t * 5.0) * 0.008;

      ctx.save();
      if (this.transparent) {
        // Rounded vignette mask for OBS transparent stage
        ctx.beginPath();
        ctx.ellipse(w * 0.5, h * 0.5, w * 0.46, h * 0.48, 0, 0, Math.PI * 2);
        ctx.clip();
      }

      ctx.translate(w * 0.5 + swayX, h * 0.5 + breathY);
      ctx.rotate(tilt);
      ctx.translate(-w * 0.5, -h * 0.5);

      // Draw photorealistic portrait
      ctx.drawImage(this.img, drawX, drawY, side, side);

      // Subtle speaking / state studio rim glow
      if (this.state !== 'idle') {
        const glow = ctx.createRadialGradient(w * 0.5, h * 0.45, side * 0.22, w * 0.5, h * 0.48, side * 0.54);
        glow.addColorStop(0, 'transparent');
        glow.addColorStop(1, accent + (this.state === 'speaking' ? '44' : '28'));
        ctx.fillStyle = glow;
        ctx.fillRect(drawX, drawY, side, side);
      }

      // Natural blinking on calibrated eye coordinates
      if (this.blinkAmount > 0.03) {
        const eyes = [
          { x: drawX + side * 0.425, y: drawY + side * 0.342 },
          { x: drawX + side * 0.573, y: drawY + side * 0.342 },
        ];
        const ew = side * 0.034;
        const eh = side * 0.015;
        for (const eye of eyes) {
          ctx.save();
          ctx.beginPath();
          ctx.ellipse(eye.x, eye.y, ew, eh, 0, 0, Math.PI * 2);
          ctx.clip();
          const lidH = eh * 2.1 * this.blinkAmount;
          const lidGrad = ctx.createLinearGradient(0, eye.y - eh, 0, eye.y - eh + lidH);
          lidGrad.addColorStop(0, '#c6937b');
          lidGrad.addColorStop(1, '#a9745e');
          ctx.fillStyle = lidGrad;
          ctx.fillRect(eye.x - ew, eye.y - eh, ew * 2, lidH);
          ctx.strokeStyle = '#241412';
          ctx.lineWidth = Math.max(1.5, side * 0.004);
          ctx.beginPath();
          ctx.moveTo(eye.x - ew, eye.y - eh + lidH);
          ctx.quadraticCurveTo(eye.x, eye.y - eh + lidH + eh * 0.2, eye.x + ew, eye.y - eh + lidH);
          ctx.stroke();
          ctx.restore();
        }
      }

      // Photorealistic jaw-drop lip-sync on calibrated mouth coordinates (0.500, 0.495)
      if (this.mouthOpen > 0.02) {
        const mx = drawX + side * 0.500;
        const my = drawY + side * 0.495;
        const mw = side * (0.064 - this.mouthRound * 0.012);
        const openPx = this.mouthOpen * side * 0.032;

        // 1. Shift her real lower lip & chin slice downward smoothly
        const iw = this.img.naturalWidth;
        const ih = this.img.naturalHeight;
        const sx = iw * 0.415;
        const sy = ih * 0.496;
        const sw = iw * 0.170;
        const sh = ih * 0.088;
        const dx = drawX + side * 0.415;
        const dy = drawY + side * 0.496 + openPx;
        const dw = side * 0.170;
        const dh = side * 0.088;

        ctx.save();
        ctx.beginPath();
        ctx.ellipse(mx, my + side * 0.042 + openPx * 0.5, dw * 0.48, dh * 0.52, 0, 0, Math.PI * 2);
        ctx.clip();
        ctx.drawImage(this.img, sx, sy, sw, sh, dx, dy, dw, dh);
        ctx.restore();

        // 2. Mouth cavity + subtle upper teeth
        ctx.save();
        ctx.beginPath();
        ctx.moveTo(mx - mw, my);
        ctx.quadraticCurveTo(mx, my - openPx * 0.15, mx + mw, my);
        ctx.quadraticCurveTo(mx, my + openPx * 1.45, mx - mw, my);
        ctx.closePath();
        const cavGrad = ctx.createLinearGradient(0, my, 0, my + openPx * 1.3);
        cavGrad.addColorStop(0, '#2a0910');
        cavGrad.addColorStop(1, '#4a1420');
        ctx.fillStyle = cavGrad;
        ctx.fill();

        if (openPx > side * 0.007) {
          ctx.clip();
          ctx.fillStyle = 'rgba(246, 240, 234, 0.92)';
          ctx.beginPath();
          ctx.ellipse(mx, my + openPx * 0.22, mw * 0.62, Math.min(openPx * 0.32, side * 0.008), 0, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      ctx.restore();
    }
  }

  window.NexxxtHumanoidAvatar = NexxxtHumanoidAvatar;
})();
