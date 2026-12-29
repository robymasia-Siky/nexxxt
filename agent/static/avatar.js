(function () {
  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle'; // idle | listening | thinking | speaking
      this.analyser = null;
      this.timeData = null;

      this.img = new Image();
      this.imgReady = false;
      this.mouthPatch = null; // { w, h, srcData, dstImg, offCanvas, offCtx }
      this.img.onload = () => {
        this.imgReady = true;
        this._prepareMouthPatch();
      };
      this.img.src = opts.imageUrl || '/static/sara_avatar.jpg';
      if (this.img.complete && this.img.naturalWidth > 0) {
        this.imgReady = true;
        this._prepareMouthPatch();
      }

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

    _prepareMouthPatch() {
      if (!this.imgReady || !this.img.naturalWidth) return;
      const pw = 140;
      const ph = 120;
      const off = document.createElement('canvas');
      off.width = pw;
      off.height = ph;
      const octx = off.getContext('2d');
      const iw = this.img.naturalWidth;
      const ih = this.img.naturalHeight;
      // Patch covers u: 0.36..0.64 (w=0.28), v: 0.45..0.64 (h=0.19)
      octx.drawImage(this.img, iw * 0.36, ih * 0.45, iw * 0.28, ih * 0.19, 0, 0, pw, ph);
      const srcImg = octx.getImageData(0, 0, pw, ph);
      const dstImg = octx.createImageData(pw, ph);
      this.mouthPatch = {
        w: pw,
        h: ph,
        src: new Uint8ClampedArray(srcImg.data),
        dstImg,
        offCanvas: off,
        offCtx: octx,
      };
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
          targetEnergy = Math.min(1, rms * 5.5);
          targetOpen = rms > 0.008 ? Math.min(1.0, Math.pow(rms * 5.4, 0.82)) : 0.0;
        } else {
          targetOpen = 0.38 + Math.abs(Math.sin(t * 7.2)) * 0.42;
          targetEnergy = targetOpen;
        }
      }

      // Smooth spring for natural syllable-to-syllable co-articulation
      const stiffness = 155;
      const damping = 21;
      const acc = (targetOpen - this.mouthOpen) * stiffness - this.mouthVel * damping;
      this.mouthVel += acc * dt;
      this.mouthOpen = Math.max(0, Math.min(1.0, this.mouthOpen + this.mouthVel * dt));
      this.energySmooth += (targetEnergy - this.energySmooth) * Math.min(1, dt * 8);
      this.thinkingSmooth += ((this.state === 'thinking' ? 1 : 0) - this.thinkingSmooth) * Math.min(1, dt * 5);
    }

    _renderWarpedMouthPatch() {
      const mp = this.mouthPatch;
      if (!mp) return;
      const { w, h, src, dstImg, offCtx } = mp;
      const dst = dstImg.data;

      // Mouth parting line inside patch: u=0.50, v=0.494 -> (0.494-0.45)/0.19 = 0.232
      const my = 0.232 * h;
      const mx = 0.50 * w;
      const dropMax = this.mouthOpen * 19.5; // expressive 0..19.5px jaw drop in 120px patch
      const liftMax = this.mouthOpen * 4.0;
      const wideMax = this.mouthOpen * 3.2; // natural cheek/corner widening on open vowels
      const halfMouthW = 0.168 * w;

      for (let py = 0; py < h; py++) {
        const ny = py / h;
        const edgeY = Math.min(1, Math.min(py / 10, (h - 1 - py) / 12));

        for (let px = 0; px < w; px++) {
          const idx = (py * w + px) * 4;
          const edgeX = Math.min(1, Math.min(px / 12, (w - 1 - px) / 12));
          const alphaEdge = Math.min(edgeX, edgeY);

          const dxNorm = (px - mx) / (0.26 * w);
          const gx = Math.exp(-dxNorm * dxNorm);

          // 2D horizontal corner widening + vertical lip/jaw displacement
          const dyCorner = (ny - 0.232) / 0.16;
          const gCorner = Math.exp(-dyCorner * dyCorner);
          const sx = px - ((px - mx) / (0.25 * w)) * wideMax * gx * gCorner;

          let sy = py;
          if (py >= my) {
            const dyNorm = (ny - 0.232) / 0.44;
            const gy = Math.exp(-dyNorm * dyNorm);
            sy = py - dropMax * gx * gy;
          } else {
            const dyNorm = (0.232 - ny) / 0.15;
            const gy = Math.exp(-dyNorm * dyNorm);
            sy = py + liftMax * gx * gy;
          }

          // Bilinear sample from source skin/lips (both X and Y)
          const sxClamped = Math.max(0, Math.min(w - 1.001, sx));
          const syClamped = Math.max(0, Math.min(h - 1.001, sy));
          const x0 = sxClamped | 0;
          const y0 = syClamped | 0;
          const fx = sxClamped - x0;
          const fy = syClamped - y0;
          const i00 = (y0 * w + x0) * 4;
          const i10 = i00 + 4;
          const i01 = ((y0 + 1) * w + x0) * 4;
          const i11 = i01 + 4;

          const w00 = (1 - fx) * (1 - fy);
          const w10 = fx * (1 - fy);
          const w01 = (1 - fx) * fy;
          const w11 = fx * fy;

          let r = src[i00] * w00 + src[i10] * w10 + src[i01] * w01 + src[i11] * w11;
          let g = src[i00 + 1] * w00 + src[i10 + 1] * w10 + src[i01 + 1] * w01 + src[i11 + 1] * w11;
          let b = src[i00 + 2] * w00 + src[i10 + 2] * w10 + src[i01 + 2] * w01 + src[i11 + 2] * w11;

          // Smooth anti-aliased mouth cavity tapering cleanly inside real lip corners
          const xFrac = (px - mx) / halfMouthW;
          const lipCurve = xFrac * xFrac < 1 ? Math.pow(1 - xFrac * xFrac, 1.5) : 0;
          const topY = my - liftMax * 0.55 * lipCurve;
          const botY = my + dropMax * 0.80 * lipCurve;
          const gapH = botY - topY;
          if (gapH > 0.6 && py >= topY - 1.5 && py <= botY + 1.5 && lipCurve > 0.02) {
            const mid = 0.5 * (topY + botY);
            const halfG = Math.max(0.4, 0.5 * gapH);
            const dist = Math.abs(py - mid) / halfG;
            const cavMix = Math.max(0, Math.min(1, (1.15 - dist) / 0.50)) * Math.min(1, (gapH - 0.5) / 2.0);
            let cr = 38, cg = 12, cb = 18;
            if (gapH > 2.8 && py < mid + halfG * 0.25) {
              const tBand = Math.max(0, 1 - Math.abs(py - (topY + halfG * 0.44)) / (halfG * 0.46));
              const tMix = tBand * 0.62 * Math.min(1, (gapH - 2.8) / 3.5);
              cr = cr * (1 - tMix) + 230 * tMix;
              cg = cg * (1 - tMix) + 220 * tMix;
              cb = cb * (1 - tMix) + 212 * tMix;
            }
            r = r * (1 - cavMix * 0.92) + cr * (cavMix * 0.92);
            g = g * (1 - cavMix * 0.92) + cg * (cavMix * 0.92);
            b = b * (1 - cavMix * 0.92) + cb * (cavMix * 0.92);
          }

          dst[idx] = r;
          dst[idx + 1] = g;
          dst[idx + 2] = b;
          dst[idx + 3] = Math.round(255 * alphaEdge);
        }
      }
      offCtx.putImageData(dstImg, 0, 0);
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

      if (!this.imgReady || !this.img.naturalWidth) {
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

      // 1. Base photorealistic portrait
      ctx.drawImage(this.img, drawX, drawY, side, side);

      // 2. Seamless per-pixel 2D Gaussian warped mouth patch (zero seams, zero black lines)
      if (this.mouthOpen > 0.015 && this.mouthPatch) {
        this._renderWarpedMouthPatch();
        ctx.drawImage(
          this.mouthPatch.offCanvas,
          drawX + side * 0.36,
          drawY + side * 0.45,
          side * 0.28,
          side * 0.19
        );
      }

      // 3. Natural blinking using real upper-eyelid skin texture
      if (this.blinkAmount > 0.03) {
        const iw = this.img.naturalWidth;
        const ih = this.img.naturalHeight;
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
            this.img,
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

      // Subtle speaking/thinking rim glow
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
