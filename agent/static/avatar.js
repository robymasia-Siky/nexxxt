(function () {
  const VS_SRC = `
    attribute vec2 aPos;
    attribute vec2 aUv;
    varying vec2 vUv;
    varying float vMouthMask;

    uniform float uAspect;
    uniform float uTime;
    uniform float uOpen;
    uniform float uPucker;
    uniform float uBlink;
    uniform float uEnergy;
    uniform float uThinking;

    float gauss(vec2 p, vec2 c, vec2 r) {
      vec2 d = (p - c) / r;
      return exp(-dot(d, d));
    }

    void main() {
      vec2 uv = aUv;

      // 1. Natural eyelid blinking (pulls upper eyelid skin down over eye)
      float eyeL = gauss(uv, vec2(0.425, 0.335), vec2(0.036, 0.018));
      float eyeR = gauss(uv, vec2(0.573, 0.335), vec2(0.036, 0.018));
      uv.y -= (eyeL + eyeR) * uBlink * 0.022;

      // 2. Smooth jaw & lower-lip drop (cosine-like Gaussian falloff, zero seams)
      float lowerJaw = gauss(uv, vec2(0.500, 0.528), vec2(0.088, 0.068));
      float belowMouth = smoothstep(0.486, 0.504, uv.y);
      uv.y -= lowerJaw * belowMouth * uOpen * 0.028;

      // Subtle upper-lip lift on open vowels
      float upperLip = gauss(uv, vec2(0.500, 0.482), vec2(0.055, 0.018));
      float aboveMouth = 1.0 - smoothstep(0.485, 0.498, uv.y);
      uv.y += upperLip * aboveMouth * uOpen * 0.005;

      // Mouth corners pucker (O/U) vs widen (E/I)
      float corner = gauss(uv, vec2(0.500, 0.495), vec2(0.075, 0.028));
      uv.x += (uv.x - 0.500) * corner * uPucker * 0.14;

      // Subtle cheek lift when speaking
      float cheekL = gauss(uv, vec2(0.405, 0.440), vec2(0.065, 0.055));
      float cheekR = gauss(uv, vec2(0.595, 0.440), vec2(0.065, 0.055));
      uv.y += (cheekL + cheekR) * uEnergy * 0.004;

      vUv = uv;
      vMouthMask = gauss(aUv, vec2(0.500, 0.495), vec2(0.052, 0.014));

      // Cover aspect-ratio crop centered on face (never squished!)
      vec2 pos = aPos;
      if (uAspect > 1.0) {
        pos.y *= uAspect;
      } else {
        pos.x /= max(uAspect, 0.01);
      }

      // Gentle breathing & natural head sway/tilt
      float breath = sin(uTime * 2.0) * 0.005 + uEnergy * 0.008;
      float sway = sin(uTime * 0.85) * 0.004;
      float tilt = sin(uTime * 0.75) * 0.010 + uThinking * 0.022 + uEnergy * sin(uTime * 4.5) * 0.007;
      float cs = cos(tilt);
      float sn = sin(tilt);
      pos = vec2(pos.x * cs - pos.y * sn, pos.x * sn + pos.y * cs);
      pos *= 1.04;
      pos += vec2(sway, breath + 0.08);

      gl_Position = vec4(pos, 0.0, 1.0);
    }
  `;

  const FS_SRC = `
    precision mediump float;
    varying vec2 vUv;
    varying float vMouthMask;

    uniform sampler2D uTex;
    uniform float uOpen;
    uniform float uTransparent;
    uniform vec3 uAccent;
    uniform float uGlow;

    void main() {
      vec4 col = texture2D(uTex, clamp(vUv, 0.0, 1.0));

      // Soft feathered inner-mouth cavity between parted real lips
      float dx = (vUv.x - 0.500) / (0.050 - uOpen * 0.008);
      float topEdge = 0.491 - uOpen * 0.003;
      float botEdge = 0.494 + uOpen * 0.019;
      float hFactor = max(0.0, 1.0 - dx * dx);
      float midY = 0.5 * (topEdge + botEdge);
      float halfH = max(0.0008, 0.5 * (botEdge - topEdge) * hFactor);
      float dy = abs(vUv.y - midY) / halfH;
      float mouthGap = smoothstep(1.0, 0.25, dy) * smoothstep(0.06, 0.30, uOpen) * hFactor;

      if (mouthGap > 0.001) {
        vec3 cavity = vec3(0.14, 0.045, 0.065);
        // Subtle soft upper-teeth hint inside the upper gap
        float teethBand = smoothstep(0.65, 0.15, abs(vUv.y - (topEdge + halfH * 0.45)) / max(0.001, halfH * 0.45));
        cavity = mix(cavity, vec3(0.76, 0.71, 0.68), teethBand * 0.42 * smoothstep(0.22, 0.55, uOpen));
        col.rgb = mix(col.rgb, cavity, mouthGap * 0.88);
      }

      // Subtle rim glow on speaking/thinking/listening
      float edgeDist = length(vUv - vec2(0.5, 0.46));
      float rim = smoothstep(0.25, 0.62, edgeDist) * uGlow;
      col.rgb += uAccent * rim * 0.18;

      float alpha = 1.0;
      if (uTransparent > 0.5) {
        vec2 vd = (vUv - vec2(0.5, 0.49)) / vec2(0.45, 0.47);
        alpha = smoothstep(1.02, 0.78, dot(vd, vd));
      }
      gl_FragColor = vec4(col.rgb, alpha);
    }
  `;

  class NexxxtHumanoidAvatar {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.transparent = Boolean(opts.transparent);
      this.state = 'idle';
      this.analyser = null;
      this.timeData = null;
      this.freqData = null;

      this.img = new Image();
      this.imgReady = false;
      this.img.onload = () => {
        this.imgReady = true;
        this._uploadTexture();
      };
      this.img.src = opts.imageUrl || '/static/sara_avatar.jpg';

      this.blinkTimer = 0;
      this.nextBlink = 2.6 + Math.random() * 2.5;
      this.blinkAmount = 0;
      this.mouthOpen = 0;
      this.mouthVel = 0;
      this.mouthPucker = 0;
      this.energySmooth = 0;
      this.thinkingSmooth = 0;
      this.lastTs = performance.now();
      this.rafId = null;

      this.gl = null;
      this.prog = null;
      this.tex = null;
      this.indexCount = 0;
      this._initWebGL();
    }

    _initWebGL() {
      const gl = this.canvas.getContext('webgl', { alpha: true, antialias: true, premultipliedAlpha: false });
      if (!gl) return;
      this.gl = gl;

      const compile = (type, src) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        return s;
      };
      const prog = gl.createProgram();
      gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS_SRC));
      gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS_SRC));
      gl.linkProgram(prog);
      gl.useProgram(prog);
      this.prog = prog;

      // Build 48x48 triangulated mesh
      const N = 48;
      const verts = [];
      const uvs = [];
      const indices = [];
      for (let j = 0; j <= N; j++) {
        const v = j / N;
        const y = 1.0 - 2.0 * v;
        for (let i = 0; i <= N; i++) {
          const u = i / N;
          const x = -1.0 + 2.0 * u;
          verts.push(x, y);
          uvs.push(u, v);
        }
      }
      for (let j = 0; j < N; j++) {
        for (let i = 0; i < N; i++) {
          const a = j * (N + 1) + i;
          const b = a + 1;
          const c = a + (N + 1);
          const d = c + 1;
          indices.push(a, c, b, b, c, d);
        }
      }
      this.indexCount = indices.length;

      const posBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
      const aPos = gl.getAttribLocation(prog, 'aPos');
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

      const uvBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, uvBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(uvs), gl.STATIC_DRAW);
      const aUv = gl.getAttribLocation(prog, 'aUv');
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 0, 0);

      const idxBuf = gl.createBuffer();
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, idxBuf);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(indices), gl.STATIC_DRAW);

      this.tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      if (this.imgReady) this._uploadTexture();
    }

    _uploadTexture() {
      if (!this.gl || !this.tex || !this.imgReady) return;
      const gl = this.gl;
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.img);
    }

    setState(state) {
      this.state = state || 'idle';
    }

    setAnalyser(analyser) {
      this.analyser = analyser || null;
      if (analyser) {
        this.timeData = new Uint8Array(analyser.fftSize);
        this.freqData = new Uint8Array(analyser.frequencyBinCount);
      } else {
        this.timeData = null;
        this.freqData = null;
      }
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
      let targetPucker = 0;
      let targetEnergy = 0;

      if (this.state === 'speaking') {
        if (this.analyser && this.timeData && this.freqData) {
          this.analyser.getByteTimeDomainData(this.timeData);
          let sumSq = 0;
          for (let i = 0; i < this.timeData.length; i++) {
            const s = (this.timeData[i] - 128) / 128;
            sumSq += s * s;
          }
          const rms = Math.sqrt(sumSq / this.timeData.length);
          // Smooth natural speech envelope (capped at ~0.68 so jaw never over-opens)
          targetEnergy = Math.min(1, rms * 4.2);
          targetOpen = rms > 0.015 ? Math.min(0.68, rms * 3.4) : 0.0;

          this.analyser.getByteFrequencyData(this.freqData);
          const n = this.freqData.length;
          let low = 0, high = 0;
          const midIdx = Math.max(1, Math.floor(n * 0.35));
          for (let i = 0; i < midIdx; i++) low += this.freqData[i];
          for (let i = midIdx; i < n; i++) high += this.freqData[i];
          low /= midIdx * 255;
          high /= Math.max(1, n - midIdx) * 255;
          // Negative = pucker (O/U), Positive = wide (E/I)
          targetPucker = Math.max(-0.6, Math.min(0.6, (high - low * 0.85) * 1.4));
        } else {
          targetOpen = 0.22 + Math.abs(Math.sin(t * 7.5)) * 0.28;
          targetPucker = Math.sin(t * 4.2) * 0.25;
          targetEnergy = targetOpen;
        }
      }

      // Critically-damped spring smoothing for organic co-articulation (zero robotic jitter!)
      const stiffness = 140;
      const damping = 22;
      const acc = (targetOpen - this.mouthOpen) * stiffness - this.mouthVel * damping;
      this.mouthVel += acc * dt;
      this.mouthOpen = Math.max(0, Math.min(0.75, this.mouthOpen + this.mouthVel * dt));
      this.mouthPucker += (targetPucker - this.mouthPucker) * Math.min(1, dt * 8);
      this.energySmooth += (targetEnergy - this.energySmooth) * Math.min(1, dt * 8);
      this.thinkingSmooth += ((this.state === 'thinking' ? 1 : 0) - this.thinkingSmooth) * Math.min(1, dt * 5);
    }

    draw(t) {
      if (!this.gl || !this.prog || !this.imgReady) return;
      const gl = this.gl;
      gl.viewport(0, 0, this.canvas.width, this.canvas.height);
      gl.clearColor(0, 0, 0, this.transparent ? 0 : 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

      const accentColors = {
        idle: [0.34, 0.65, 1.0],
        listening: [0.97, 0.32, 0.29],
        thinking: [0.82, 0.60, 0.13],
        speaking: [1.0, 0.37, 0.66],
      };
      const ac = accentColors[this.state] || accentColors.idle;
      const glow = this.state === 'speaking' ? 0.5 + this.energySmooth * 0.5 : (this.state === 'idle' ? 0.0 : 0.45);

      const u = (name) => gl.getUniformLocation(this.prog, name);
      gl.uniform1f(u('uAspect'), this.canvas.width / Math.max(1, this.canvas.height));
      gl.uniform1f(u('uTime'), t);
      gl.uniform1f(u('uOpen'), this.mouthOpen);
      gl.uniform1f(u('uPucker'), this.mouthPucker);
      gl.uniform1f(u('uBlink'), this.blinkAmount);
      gl.uniform1f(u('uEnergy'), this.energySmooth);
      gl.uniform1f(u('uThinking'), this.thinkingSmooth);
      gl.uniform1f(u('uTransparent'), this.transparent ? 1.0 : 0.0);
      gl.uniform3f(u('uAccent'), ac[0], ac[1], ac[2]);
      gl.uniform1f(u('uGlow'), glow);

      gl.drawElements(gl.TRIANGLES, this.indexCount, gl.UNSIGNED_SHORT, 0);
    }
  }

  window.NexxxtHumanoidAvatar = NexxxtHumanoidAvatar;
})();
