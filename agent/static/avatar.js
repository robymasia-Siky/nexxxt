(function () {
  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle'; // idle | listening | thinking | speaking
      this.analyser = null;
      this.freqData = null;

      this.blinkTimer = 0;
      this.nextBlink = 2.6 + Math.random() * 2.5;
      this.blinkAmount = 0;
      this.mouthOpen = 0;
      this.mouthRound = 0;
      this.energySmooth = 0;
      this.gazeX = 0;
      this.gazeY = 0;
      this.targetGazeX = 0;
      this.targetGazeY = 0;
      this.gazeTimer = 0;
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

    update(dt, t) {
      // Natural blinking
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

      // Subtle gaze drift
      this.gazeTimer += dt;
      if (this.state === 'thinking') {
        this.targetGazeX = 0.35;
        this.targetGazeY = -0.28;
      } else if (this.gazeTimer > 2.2) {
        this.gazeTimer = 0;
        this.targetGazeX = (Math.random() - 0.5) * 0.22;
        this.targetGazeY = (Math.random() - 0.5) * 0.14;
      }
      this.gazeX += (this.targetGazeX - this.gazeX) * Math.min(1, dt * 4);
      this.gazeY += (this.targetGazeY - this.gazeY) * Math.min(1, dt * 4);

      // Audio-driven lip-sync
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
          targetRound = Math.min(1, (low * 0.8 - high * 0.4 + 0.25));
        } else {
          targetOpen = 0.25 + Math.abs(Math.sin(t * 11)) * 0.45;
          targetRound = 0.3 + Math.abs(Math.cos(t * 7)) * 0.3;
          targetEnergy = targetOpen;
        }
      }
      const lerpSpeed = targetOpen > this.mouthOpen ? 18 : 12;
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
        const bgGrad = ctx.createRadialGradient(w * 0.5, h * 0.42, w * 0.08, w * 0.5, h * 0.5, w * 0.72);
        bgGrad.addColorStop(0, '#161f33');
        bgGrad.addColorStop(1, '#090d16');
        ctx.fillStyle = bgGrad;
        ctx.fillRect(0, 0, w, h);
      }

      const cx = w * 0.5;
      const cy = h * 0.47;
      const scale = Math.min(w, h) / 320;
      const breath = Math.sin(t * 2.1) * 2.2 * scale;
      const headBobY = Math.sin(t * 2.1 - 0.5) * 2.0 * scale - this.energySmooth * 3.5 * scale;
      const headTilt = Math.sin(t * 0.9) * 0.025 + (this.state === 'thinking' ? 0.06 : 0) + this.energySmooth * Math.sin(t * 5.2) * 0.02;

      // Ambient studio rim aura
      ctx.save();
      const aura = ctx.createRadialGradient(cx, cy, 20 * scale, cx, cy, 145 * scale);
      aura.addColorStop(0, accent + '38');
      aura.addColorStop(0.6, accent + '12');
      aura.addColorStop(1, 'transparent');
      ctx.fillStyle = aura;
      ctx.beginPath();
      ctx.arc(cx, cy, 145 * scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(scale, scale);

      // Shoulders / Bust
      ctx.save();
      ctx.translate(0, breath);
      const jacketGrad = ctx.createLinearGradient(-95, 70, 95, 175);
      jacketGrad.addColorStop(0, '#1f293d');
      jacketGrad.addColorStop(0.5, '#121826');
      jacketGrad.addColorStop(1, '#0b0f18');
      ctx.fillStyle = jacketGrad;
      ctx.beginPath();
      ctx.moveTo(-105, 170);
      ctx.quadraticCurveTo(-92, 92, -34, 80);
      ctx.lineTo(34, 80);
      ctx.quadraticCurveTo(92, 92, 105, 170);
      ctx.closePath();
      ctx.fill();

      // Collar glowing trim
      ctx.strokeStyle = accent;
      ctx.lineWidth = 2;
      ctx.globalAlpha = 0.7;
      ctx.beginPath();
      ctx.moveTo(-34, 82);
      ctx.quadraticCurveTo(0, 118, 34, 82);
      ctx.stroke();
      ctx.globalAlpha = 1;

      // Neck
      const neckGrad = ctx.createLinearGradient(0, 42, 0, 98);
      neckGrad.addColorStop(0, '#d9a48c');
      neckGrad.addColorStop(1, '#f0c0a8');
      ctx.fillStyle = neckGrad;
      ctx.beginPath();
      ctx.moveTo(-20, 45);
      ctx.lineTo(20, 45);
      ctx.lineTo(24, 92);
      ctx.quadraticCurveTo(0, 104, -24, 92);
      ctx.closePath();
      ctx.fill();
      ctx.restore();

      // Head group
      ctx.save();
      ctx.translate(0, headBobY);
      ctx.rotate(headTilt);

      // Back Hair
      const hairBack = ctx.createLinearGradient(-75, -105, 75, 110);
      hairBack.addColorStop(0, '#1b1426');
      hairBack.addColorStop(0.5, '#2b1b3d');
      hairBack.addColorStop(1, '#120d1b');
      ctx.fillStyle = hairBack;
      ctx.beginPath();
      ctx.moveTo(-66, -15);
      ctx.quadraticCurveTo(-82, 55, -62, 118);
      ctx.quadraticCurveTo(-30, 125, -24, 92);
      ctx.lineTo(24, 92);
      ctx.quadraticCurveTo(30, 125, 62, 118);
      ctx.quadraticCurveTo(82, 55, 66, -15);
      ctx.quadraticCurveTo(66, -98, 0, -102);
      ctx.quadraticCurveTo(-66, -98, -66, -15);
      ctx.fill();

      // Face contour
      const skinGrad = ctx.createRadialGradient(-10, -18, 12, 0, 0, 82);
      skinGrad.addColorStop(0, '#fbe0d2');
      skinGrad.addColorStop(0.65, '#efc1ab');
      skinGrad.addColorStop(1, '#d69c84');
      ctx.fillStyle = skinGrad;
      ctx.beginPath();
      ctx.moveTo(-52, -22);
      ctx.bezierCurveTo(-54, 28, -32, 66, 0, 72);
      ctx.bezierCurveTo(32, 66, 54, 28, 52, -22);
      ctx.bezierCurveTo(50, -68, 28, -84, 0, -84);
      ctx.bezierCurveTo(-28, -84, -50, -68, -52, -22);
      ctx.fill();

      // Soft cheek blush
      ctx.fillStyle = 'rgba(236, 110, 130, 0.18)';
      ctx.beginPath();
      ctx.ellipse(-28, 16, 13, 7, 0, 0, Math.PI * 2);
      ctx.ellipse(28, 16, 13, 7, 0, 0, Math.PI * 2);
      ctx.fill();

      // Eyes
      const eyeOpen = Math.max(0.06, 1 - this.blinkAmount);
      for (const side of [-1, 1]) {
        const ex = side * 22;
        const ey = -8;
        ctx.save();
        ctx.translate(ex, ey);
        ctx.scale(1, eyeOpen);

        // Sclera
        ctx.fillStyle = '#fcfcff';
        ctx.beginPath();
        ctx.ellipse(0, 0, 12.5, 7.8, side * -0.06, 0, Math.PI * 2);
        ctx.fill();

        // Iris
        const gx = this.gazeX * 4;
        const gy = this.gazeY * 2.5;
        const irisGrad = ctx.createRadialGradient(gx, gy - 1, 1, gx, gy, 6.2);
        irisGrad.addColorStop(0, '#74d7ff');
        irisGrad.addColorStop(0.55, '#2563eb');
        irisGrad.addColorStop(1, '#10224a');
        ctx.fillStyle = irisGrad;
        ctx.beginPath();
        ctx.arc(gx, gy, 6.0, 0, Math.PI * 2);
        ctx.fill();

        // Pupil + specular highlight
        ctx.fillStyle = '#090b12';
        ctx.beginPath();
        ctx.arc(gx, gy, 2.7, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = '#ffffff';
        ctx.beginPath();
        ctx.arc(gx - 2.1, gy - 2.1, 1.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        // Upper eyelashes
        ctx.strokeStyle = '#1b1124';
        ctx.lineWidth = 2.4;
        ctx.lineCap = 'round';
        ctx.beginPath();
        const lidY = ey - 6.5 * eyeOpen + (1 - eyeOpen) * 4;
        ctx.moveTo(ex - 13, ey + 1);
        ctx.quadraticCurveTo(ex, lidY - 2, ex + 13, ey + 0.5);
        ctx.stroke();

        // Eyebrows (expressive!)
        const browRaise = (this.state === 'listening' ? -3 : 0) + (this.state === 'speaking' ? -this.energySmooth * 3.5 : 0);
        ctx.strokeStyle = '#241732';
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.moveTo(ex - 12, ey - 16 + browRaise);
        ctx.quadraticCurveTo(ex, ey - 20 + browRaise, ex + 12, ey - 15 + browRaise);
        ctx.stroke();
      }

      // Nose (subtle shadow + highlight)
      ctx.strokeStyle = 'rgba(175, 115, 95, 0.5)';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(0, -4);
      ctx.quadraticCurveTo(3, 14, 0, 18);
      ctx.quadraticCurveTo(-3, 20, -5, 18);
      ctx.stroke();

      // Mouth & Lip-sync
      const mx = 0;
      const my = 36;
      const openPx = this.mouthOpen * 12.5;
      const halfW = 13.5 - this.mouthRound * 3.5;

      if (openPx > 1.0) {
        // Interior mouth cavity
        ctx.fillStyle = '#47131e';
        ctx.beginPath();
        ctx.moveTo(mx - halfW, my);
        ctx.quadraticCurveTo(mx, my - 2.5, mx + halfW, my);
        ctx.quadraticCurveTo(mx, my + openPx * 1.45, mx - halfW, my);
        ctx.fill();

        // Upper teeth hint
        if (openPx > 2.5) {
          ctx.fillStyle = '#f8f5f2';
          ctx.beginPath();
          ctx.ellipse(mx, my + 2.2, halfW * 0.58, Math.min(2.6, openPx * 0.25), 0, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Upper & Lower Lips
      ctx.fillStyle = '#c45168';
      ctx.beginPath();
      ctx.moveTo(mx - halfW - 1, my);
      ctx.quadraticCurveTo(mx - 4, my - 4.2, mx, my - 2.6);
      ctx.quadraticCurveTo(mx + 4, my - 4.2, mx + halfW + 1, my);
      ctx.quadraticCurveTo(mx, my + 1.2, mx - halfW - 1, my);
      ctx.fill();

      ctx.fillStyle = '#d46078';
      ctx.beginPath();
      ctx.moveTo(mx - halfW, my + 0.4);
      ctx.quadraticCurveTo(mx, my + 5.5 + openPx * 1.15, mx + halfW, my + 0.4);
      ctx.quadraticCurveTo(mx, my + 2.8 + openPx * 0.7, mx - halfW, my + 0.4);
      ctx.fill();

      // Front Hair / Bangs
      const hairFront = ctx.createLinearGradient(-55, -95, 55, -10);
      hairFront.addColorStop(0, '#231733');
      hairFront.addColorStop(0.5, '#3b2454');
      hairFront.addColorStop(1, '#1c1228');
      ctx.fillStyle = hairFront;
      ctx.beginPath();
      ctx.moveTo(-58, -18);
      ctx.quadraticCurveTo(-56, -86, 0, -90);
      ctx.quadraticCurveTo(56, -86, 58, -18);
      ctx.quadraticCurveTo(38, -56, 12, -52);
      ctx.quadraticCurveTo(0, -40, -14, -52);
      ctx.quadraticCurveTo(-40, -56, -58, -18);
      ctx.fill();

      // Subtle glowing cyber hairclip / earpiece
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(-50, 2, 3.2, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore(); // end head
      ctx.restore(); // end center/scale
    }
  }

  window.NexxxtHumanoidAvatar = NexxxtHumanoidAvatar;
})();
