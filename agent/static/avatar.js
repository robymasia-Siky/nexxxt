(function () {
  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle'; // idle | listening | thinking | speaking
      this.mood = 'neutral'; // neutral | laugh | flirty
      this.moodSmooth = { laugh: 0, flirty: 0 };
      this.analyser = null;
      this.timeData = null;

      this.frames = {
        closed: this._loadImg(opts.imageUrl || '/static/sara_avatar.jpg'),
        mid: this._loadImg(opts.midUrl || '/static/sara_mid.jpg'),
        open: this._loadImg(opts.openUrl || '/static/sara_open.jpg'),
      };
      this.hasDistinctOpen = (opts.openUrl || '/static/sara_open.jpg') !== (opts.midUrl || '/static/sara_mid.jpg');
      this.eyeCoords = Array.isArray(opts.eyes) && opts.eyes.length === 2
        ? opts.eyes
        : [{ u: 0.425, v: 0.342 }, { u: 0.573, v: 0.342 }];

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
      if (this.state === 'idle') {
        this.mood = 'neutral';
      }
    }

    setMood(mood) {
      this.mood = (mood === 'laugh' || mood === 'flirty') ? mood : 'neutral';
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
          targetEnergy = Math.min(1, rms * 5.0);
          targetOpen = rms > 0.010 ? Math.min(1.0, Math.pow(rms * 5.2, 0.78)) : 0.0;
        } else {
          targetOpen = 0.35 + Math.abs(Math.sin(t * 6.5)) * 0.45;
          targetEnergy = targetOpen;
        }
      }

      // Asymmetric organic envelope: responsive opening, smooth natural closing (no jitter)
      const rate = targetOpen > this.mouthOpen ? 15.0 : 8.5;
      this.mouthOpen += (targetOpen - this.mouthOpen) * Math.min(1, dt * rate);
      this.mouthOpen = Math.max(0, Math.min(1.0, this.mouthOpen));
      this.energySmooth += (targetEnergy - this.energySmooth) * Math.min(1, dt * 6.5);
      this.thinkingSmooth += ((this.state === 'thinking' ? 1 : 0) - this.thinkingSmooth) * Math.min(1, dt * 5);
      this.moodSmooth.laugh += ((this.mood === 'laugh' ? 1 : 0) - this.moodSmooth.laugh) * Math.min(1, dt * 4);
      this.moodSmooth.flirty += ((this.mood === 'flirty' ? 1 : 0) - this.moodSmooth.flirty) * Math.min(1, dt * 4);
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
        speaking: this.mood === 'flirty' ? '#ff3d9a' : (this.mood === 'laugh' ? '#3fb950' : '#ff5ea8'),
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

      const breathY = Math.sin(t * 1.9) * (side * 0.005) + this.energySmooth * Math.sin(t * 3.8) * (side * 0.008);
      const swayX = Math.sin(t * 0.85) * (side * 0.004) + this.energySmooth * Math.cos(t * 2.1) * (side * 0.005);
      const flirtyTilt = this.moodSmooth.flirty * 0.032;
      const laughBounce = this.moodSmooth.laugh * Math.sin(t * 8.5) * (side * 0.005);
      const tilt = Math.sin(t * 0.75) * 0.012 + this.thinkingSmooth * 0.022 + flirtyTilt + this.energySmooth * Math.sin(t * 2.7) * 0.014;

      ctx.save();
      if (this.transparent) {
        ctx.beginPath();
        ctx.ellipse(w * 0.5, h * 0.5, w * 0.46, h * 0.48, 0, 0, Math.PI * 2);
        ctx.clip();
      }

      ctx.translate(w * 0.5 + swayX, h * 0.5 + breathY + laughBounce);
      ctx.rotate(tilt);
      ctx.translate(-w * 0.5, -h * 0.5);

      const smoothstep = (x) => {
        const c = Math.max(0, Math.min(1, x));
        return c * c * (3 - 2 * c);
      };

      // Mood biases real mouth frame smoothly without clipping or jitter
      const m = Math.min(
        1.0,
        this.mouthOpen + this.moodSmooth.laugh * 0.28 + (this.moodSmooth.flirty * (this.mouthOpen < 0.25 ? 0.22 : 0))
      );
      const midReady = this.frames.mid.ready;
      const openReady = this.hasDistinctOpen && this.frames.open.ready;

      if (m <= 0.02 || !midReady) {
        ctx.drawImage(closed.img, drawX, drawY, side, side);
      } else if (!openReady) {
        const blend = smoothstep(m);
        ctx.drawImage(closed.img, drawX, drawY, side, side);
        ctx.save();
        ctx.globalAlpha = blend;
        ctx.drawImage(this.frames.mid.img, drawX, drawY, side, side);
        ctx.restore();
      } else if (m < 0.45) {
        const blend = smoothstep(m / 0.45);
        ctx.drawImage(closed.img, drawX, drawY, side, side);
        ctx.save();
        ctx.globalAlpha = blend;
        ctx.drawImage(this.frames.mid.img, drawX, drawY, side, side);
        ctx.restore();
      } else {
        const blend = smoothstep((m - 0.45) / 0.55);
        ctx.drawImage(this.frames.mid.img, drawX, drawY, side, side);
        ctx.save();
        ctx.globalAlpha = blend;
        ctx.drawImage(this.frames.open.img, drawX, drawY, side, side);
        ctx.restore();
      }

      // Natural blinking + flirty half-lidded / seductive wink using real upper-eyelid skin texture
      const flirtyLid = this.moodSmooth.flirty * 0.28;
      const effectiveBlinkL = Math.max(this.blinkAmount, flirtyLid);
      const effectiveBlinkR = Math.max(this.blinkAmount, flirtyLid * 0.85);
      if (effectiveBlinkL > 0.03 || effectiveBlinkR > 0.03) {
        const iw = closed.img.naturalWidth;
        const ih = closed.img.naturalHeight;
        const eyes = [
          { u: this.eyeCoords[0].u, v: this.eyeCoords[0].v, amt: effectiveBlinkL },
          { u: this.eyeCoords[1].u, v: this.eyeCoords[1].v, amt: effectiveBlinkR },
        ];
        const ew = side * 0.034;
        const eh = side * 0.015;
        for (const eye of eyes) {
          if (eye.amt <= 0.03) continue;
          const ex = drawX + side * eye.u;
          const ey = drawY + side * eye.v;
          const drop = eh * 1.9 * eye.amt;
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

  function detectSpeechMood(rawText) {
    const t = String(rawText || '').toLowerCase();
    if (!t.trim()) return 'neutral';
    if (/(?:😂|🤣|😄|😆|😊|\bahah|\bhaha|\blol\b|\bdivertente|\bridere|\bsorrido|\bfantastico|\bbellissimo|\beviva|\bgrande|\bfelice|\bcomplimenti)/.test(t)) {
      return 'laugh';
    }
    if (/(?:😉|😘|😏|🔥|❤️|💋|\bsexy|\bsensuale|\btesoro|\bamore|\bbello|\bbacio|\bpiacere|\bstasera|\baffascinante|\bmisterios|\bdesider|\bseduc)/.test(t)) {
      return 'flirty';
    }
    return 'neutral';
  }

  window.NexxxtHumanoidAvatar = NexxxtHumanoidAvatar;
  window.detectSpeechMood = detectSpeechMood;
})();
