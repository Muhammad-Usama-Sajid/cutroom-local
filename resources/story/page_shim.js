// Cutroom Local - story page shim (GPL-3.0-or-later). Written for Cutroom; runs before the page's own scripts.
//
// What it does, so a story page renders the same way it plays in a browser:
// 1. Sharp output: every canvas the page makes keeps the size the page asks for (canvas.width reads 720), while
//    its real pixel store is SCALE times bigger (1080). The page's drawing calls are mapped onto the bigger store,
//    so text and shapes are drawn at full size - no picture is blown up afterwards.
// 2. Footage: the page's video element (document.createElement('video'), loadFootage / loadARoll) is a Cutroom
//    canvas that holds the exact frame of the edited video for the time being drawn.
// 3. Helpers Cutroom calls: __cutroom.frame(t, footage, type, quality), __cutroom.info(), __cutroom.score(...).
(() => {
  'use strict';
  const config = window.__cutroomConfig || {};
  const SCALE = Number(config.scale) > 0 ? Number(config.scale) : 1;
  const canvasProto = HTMLCanvasElement.prototype;
  const ctxProto = CanvasRenderingContext2D.prototype;
  const nativeWidth = Object.getOwnPropertyDescriptor(canvasProto, 'width');
  const nativeHeight = Object.getOwnPropertyDescriptor(canvasProto, 'height');
  const nativeGetContext = canvasProto.getContext;
  const nativeCreateElement = Document.prototype.createElement;
  const native = {
    setTransform: ctxProto.setTransform,
    getTransform: ctxProto.getTransform,
    drawImage: ctxProto.drawImage,
    getImageData: ctxProto.getImageData,
    putImageData: ctxProto.putImageData,
    createPattern: ctxProto.createPattern,
    isPointInPath: ctxProto.isPointInPath,
    isPointInStroke: ctxProto.isPointInStroke,
    reset: ctxProto.reset,
  };
  const ownSize = new WeakSet();   // canvases kept at their real size (the footage frame, Cutroom's own helpers)
  const pageSize = new WeakMap();  // a scaled canvas -> { w, h } the size the page sees
  const context2d = new WeakMap(); // a scaled canvas -> its 2D context

  function makeOwnCanvas() {
    const canvas = nativeCreateElement.call(document, 'canvas');
    ownSize.add(canvas);
    return canvas;
  }

  // ---------------------------------------------------------------------------- 1. sharp output
  function sizeOf(canvas) {
    if (SCALE === 1 || ownSize.has(canvas)) return null;
    let size = pageSize.get(canvas);
    if (!size) {
      size = { w: nativeWidth.get.call(canvas), h: nativeHeight.get.call(canvas) };
      pageSize.set(canvas, size);
      nativeWidth.set.call(canvas, Math.round(size.w * SCALE));
      nativeHeight.set.call(canvas, Math.round(size.h * SCALE));
    }
    return size;
  }
  const baseTransform = (ctx) => native.setTransform.call(ctx, SCALE, 0, 0, SCALE, 0, 0);
  const scaled = (ctx) => SCALE !== 1 && ctx && pageSize.has(ctx.canvas);

  if (SCALE !== 1) {
    const sizeProperty = (key, nativeDescriptor) => ({
      configurable: true,
      enumerable: true,
      get() {
        const size = sizeOf(this);
        return size ? size[key] : nativeDescriptor.get.call(this);
      },
      set(value) {
        const size = sizeOf(this);
        if (!size) { nativeDescriptor.set.call(this, value); return; }
        size[key] = Math.max(0, Math.floor(Number(value)) || 0);
        nativeDescriptor.set.call(this, Math.round(size[key] * SCALE));
        const ctx = context2d.get(this);
        if (ctx) baseTransform(ctx);
      },
    });
    Object.defineProperty(canvasProto, 'width', sizeProperty('w', nativeWidth));
    Object.defineProperty(canvasProto, 'height', sizeProperty('h', nativeHeight));

    canvasProto.getContext = function (type, options) {
      const size = sizeOf(this);
      const ctx = nativeGetContext.call(this, type, options);
      if (size && ctx && type === '2d' && !context2d.has(this)) {
        context2d.set(this, ctx);
        baseTransform(ctx);
      }
      return ctx;
    };

    ctxProto.setTransform = function (a, b, c, d, e, f) {
      if (!scaled(this)) return native.setTransform.apply(this, arguments);
      if (a === undefined) return baseTransform(this);
      if (typeof a === 'object' && a !== null) {
        const m = DOMMatrix.fromMatrix(a);
        return native.setTransform.call(this, m.a * SCALE, m.b * SCALE, m.c * SCALE, m.d * SCALE, m.e * SCALE,
          m.f * SCALE);
      }
      return native.setTransform.call(this, a * SCALE, b * SCALE, c * SCALE, d * SCALE, e * SCALE, f * SCALE);
    };
    ctxProto.resetTransform = function () {
      if (!scaled(this)) return native.setTransform.call(this, 1, 0, 0, 1, 0, 0);
      return baseTransform(this);
    };
    ctxProto.getTransform = function () {
      const m = native.getTransform.call(this);
      if (!scaled(this)) return m;
      return new DOMMatrix([m.a / SCALE, m.b / SCALE, m.c / SCALE, m.d / SCALE, m.e / SCALE, m.f / SCALE]);
    };
    if (native.reset) {
      ctxProto.reset = function () {
        native.reset.call(this);
        if (scaled(this)) baseTransform(this);
      };
    }

    // A scaled canvas drawn into another: its page size is what the page means.
    ctxProto.drawImage = function (image, ...rest) {
      if (image instanceof HTMLCanvasElement && pageSize.has(image)) {
        const size = pageSize.get(image);
        if (rest.length === 2) return native.drawImage.call(this, image, rest[0], rest[1], size.w, size.h);
        if (rest.length === 8) {
          return native.drawImage.call(this, image, rest[0] * SCALE, rest[1] * SCALE, rest[2] * SCALE,
            rest[3] * SCALE, rest[4], rest[5], rest[6], rest[7]);
        }
      }
      return native.drawImage.call(this, image, ...rest);
    };

    // Pixel reads and writes in page pixels.
    ctxProto.getImageData = function (x, y, w, h, settings) {
      if (!scaled(this)) return native.getImageData.apply(this, arguments);
      const real = native.getImageData.call(this, Math.round(x * SCALE), Math.round(y * SCALE),
        Math.max(1, Math.round(w * SCALE)), Math.max(1, Math.round(h * SCALE)), settings);
      const out = new ImageData(Math.max(1, Math.round(w)), Math.max(1, Math.round(h)));
      for (let row = 0; row < out.height; row++) {
        const sy = Math.min(real.height - 1, Math.floor((row + 0.5) * SCALE));
        for (let col = 0; col < out.width; col++) {
          const sx = Math.min(real.width - 1, Math.floor((col + 0.5) * SCALE));
          const from = (sy * real.width + sx) * 4, to = (row * out.width + col) * 4;
          out.data[to] = real.data[from];
          out.data[to + 1] = real.data[from + 1];
          out.data[to + 2] = real.data[from + 2];
          out.data[to + 3] = real.data[from + 3];
        }
      }
      return out;
    };
    ctxProto.putImageData = function (image, dx, dy, ...dirty) {
      if (!scaled(this)) return native.putImageData.apply(this, arguments);
      const holder = makeOwnCanvas();
      holder.width = image.width;
      holder.height = image.height;
      native.putImageData.call(holder.getContext('2d'), image, 0, 0);
      const [sx, sy, sw, sh] = dirty.length === 4 ? dirty : [0, 0, image.width, image.height];
      this.save();
      baseTransform(this);
      this.globalAlpha = 1;
      this.globalCompositeOperation = 'source-over';
      this.filter = 'none';
      this.shadowColor = 'rgba(0,0,0,0)';
      this.clearRect(dx + sx, dy + sy, sw, sh);
      native.drawImage.call(this, holder, sx, sy, sw, sh, dx + sx, dy + sy, sw, sh);
      this.restore();
    };
    ctxProto.createPattern = function (image, repetition) {
      const pattern = native.createPattern.call(this, image, repetition);
      if (pattern && image instanceof HTMLCanvasElement && pageSize.has(image)) {
        pattern.setTransform(new DOMMatrix([1 / SCALE, 0, 0, 1 / SCALE, 0, 0]));
      }
      return pattern;
    };
    const pointTest = (nativeTest) => function (...args) {
      if (!scaled(this)) return nativeTest.apply(this, args);
      const first = args.findIndex((value) => typeof value === 'number');
      if (first >= 0) { args[first] *= SCALE; args[first + 1] *= SCALE; }
      return nativeTest.apply(this, args);
    };
    ctxProto.isPointInPath = pointTest(native.isPointInPath);
    ctxProto.isPointInStroke = pointTest(native.isPointInStroke);

    // Shadows and filters are measured in real pixels: scale them too.
    for (const key of ['shadowBlur', 'shadowOffsetX', 'shadowOffsetY']) {
      const descriptor = Object.getOwnPropertyDescriptor(ctxProto, key);
      Object.defineProperty(ctxProto, key, {
        configurable: true,
        enumerable: true,
        get() { const v = descriptor.get.call(this); return scaled(this) ? v / SCALE : v; },
        set(v) { descriptor.set.call(this, scaled(this) ? Number(v) * SCALE : v); },
      });
    }
    const filterDescriptor = Object.getOwnPropertyDescriptor(ctxProto, 'filter');
    if (filterDescriptor) {
      const scalePixels = (text, by) => String(text).replace(/(-?\d*\.?\d+)px/g,
        (_all, number) => `${parseFloat(number) * by}px`);
      Object.defineProperty(ctxProto, 'filter', {
        configurable: true,
        enumerable: true,
        get() { const v = filterDescriptor.get.call(this); return scaled(this) ? scalePixels(v, 1 / SCALE) : v; },
        set(v) { filterDescriptor.set.call(this, scaled(this) ? scalePixels(v, SCALE) : v); },
      });
    }

    // WebGL (Three.js): the page sets its viewport in page pixels; on the screen's buffer it is scaled.
    for (const GL of [window.WebGLRenderingContext, window.WebGL2RenderingContext]) {
      if (!GL) continue;
      const proto = GL.prototype;
      const viewport = proto.viewport, scissor = proto.scissor, bindFramebuffer = proto.bindFramebuffer;
      const states = new WeakMap();
      const state = (gl) => {
        let s = states.get(gl);
        if (!s) { s = { framebuffer: null, viewport: null, scissor: null }; states.set(gl, s); }
        return s;
      };
      const factor = (gl, s) => (s.framebuffer || !pageSize.has(gl.canvas) ? 1 : SCALE);
      const apply = (gl, s) => {
        const k = factor(gl, s);
        if (s.viewport) viewport.call(gl, ...s.viewport.map((v) => v * k));
        if (s.scissor) scissor.call(gl, ...s.scissor.map((v) => v * k));
      };
      proto.viewport = function (x, y, w, h) {
        const s = state(this);
        s.viewport = [x, y, w, h];
        const k = factor(this, s);
        viewport.call(this, x * k, y * k, w * k, h * k);
      };
      proto.scissor = function (x, y, w, h) {
        const s = state(this);
        s.scissor = [x, y, w, h];
        const k = factor(this, s);
        scissor.call(this, x * k, y * k, w * k, h * k);
      };
      proto.bindFramebuffer = function (target, framebuffer) {
        bindFramebuffer.call(this, target, framebuffer);
        if (target === this.FRAMEBUFFER || target === this.DRAW_FRAMEBUFFER) {
          const s = state(this);
          const before = !!s.framebuffer;
          s.framebuffer = framebuffer || null;
          if (before !== !!s.framebuffer) apply(this, s);
        }
      };
    }
  }

  // ---------------------------------------------------------------------------- 2. footage
  // One canvas stands in for the page's video: it always holds the edited video's frame at the time drawn.
  const footage = makeOwnCanvas();
  footage.width = 16;
  footage.height = 9;
  let footageTime = 0, footageSource = '';
  const footageDuration = Number(config.footageDuration) || 0;
  const announce = (names) => Promise.resolve().then(() => {
    for (const name of names) {
      const handler = footage['on' + name];
      footage.dispatchEvent(new Event(name));
      if (typeof handler === 'function') handler.call(footage, new Event(name));
    }
  });
  const LOADED = ['loadstart', 'durationchange', 'loadedmetadata', 'loadeddata', 'canplay', 'canplaythrough'];
  Object.defineProperties(footage, {
    src: { get: () => footageSource, set(value) { footageSource = String(value); announce(LOADED); } },
    currentSrc: { get: () => footageSource },
    currentTime: {
      get: () => footageTime,
      set(value) { footageTime = Number(value) || 0; announce(['seeking', 'seeked', 'timeupdate']); },
    },
    duration: { get: () => footageDuration },
    readyState: { get: () => 4 },
    networkState: { get: () => 1 },
    videoWidth: { get: () => nativeWidth.get.call(footage) },
    videoHeight: { get: () => nativeHeight.get.call(footage) },
    paused: { get: () => true },
    ended: { get: () => false },
    seeking: { get: () => false },
    error: { get: () => null },
  });
  Object.assign(footage, {
    muted: true, loop: false, playsInline: true, preload: 'auto', crossOrigin: 'anonymous', autoplay: false,
    volume: 1, playbackRate: 1, defaultMuted: true,
    play() { return Promise.resolve(); },
    pause() {},
    load() { announce(LOADED); },
    canPlayType() { return 'probably'; },
    requestVideoFrameCallback(callback) {
      Promise.resolve().then(() => callback(performance.now(), { mediaTime: footageTime }));
      return 1;
    },
    cancelVideoFrameCallback() {},
  });
  if (config.footage) {
    Document.prototype.createElement = function (tag, options) {
      if (String(tag).toLowerCase() === 'video') return footage;
      return nativeCreateElement.call(this, tag, options);
    };
  }

  function bytesOf(base64) {
    const text = atob(base64);
    const bytes = new Uint8Array(text.length);
    for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i);
    return bytes;
  }
  async function setFootage(base64) {
    const picture = await createImageBitmap(new Blob([bytesOf(base64)], { type: 'image/jpeg' }));
    if (nativeWidth.get.call(footage) !== picture.width) nativeWidth.set.call(footage, picture.width);
    if (nativeHeight.get.call(footage) !== picture.height) nativeHeight.set.call(footage, picture.height);
    native.drawImage.call(nativeGetContext.call(footage, '2d'), picture, 0, 0);
    picture.close();
  }

  // ---------------------------------------------------------------------------- 3. Cutroom's helpers
  function stage() {
    if (window.STAGE instanceof HTMLCanvasElement) return window.STAGE;
    const named = document.getElementById('stage');
    if (named instanceof HTMLCanvasElement) return named;
    let best = null, area = -1;
    for (const canvas of document.querySelectorAll('canvas')) {
      const a = nativeWidth.get.call(canvas) * nativeHeight.get.call(canvas);
      if (a > area) { best = canvas; area = a; }
    }
    return best;
  }
  function picture(type, quality) {
    const canvas = stage();
    if (!canvas) throw new Error('The page has no canvas to draw on.');
    const url = canvas.toDataURL(type || 'image/jpeg', quality);
    return url.slice(url.indexOf(',') + 1);
  }
  async function frame(t, footageBase64, type, quality) {
    const begun = performance.now();
    if (footageBase64) await setFootage(footageBase64);
    footageTime = t;
    const started = performance.now();
    await window.seek(t);
    const ms = performance.now() - started;
    const image = type ? picture(type, quality) : '';
    return { image, ms, footageMs: started - begun, pictureMs: performance.now() - started - ms };
  }
  // How varied the stage looks: 0 = one flat colour (or nothing), more = something drawn.
  function variety() {
    const canvas = stage();
    if (!canvas) return { range: 0, alpha: 0 };
    const probe = makeOwnCanvas();
    probe.width = 24;
    probe.height = 24;
    const ctx = nativeGetContext.call(probe, '2d');
    native.drawImage.call(ctx, canvas, 0, 0, 24, 24);
    const data = native.getImageData.call(ctx, 0, 0, 24, 24).data;
    let low = 255, high = 0, alpha = 0;
    for (let i = 0; i < data.length; i += 4) {
      const value = data[i] + data[i + 1] + data[i + 2];
      alpha = Math.max(alpha, data[i + 3]);
      if (data[i + 3] === 0) continue;
      low = Math.min(low, value / 3);
      high = Math.max(high, value / 3);
    }
    return { range: Math.max(0, high - low), alpha };
  }
  function info() {
    const canvas = stage();
    const spans = Array.isArray(window.SPANS) ? window.SPANS : null;
    let score = '';
    if (typeof window.renderScore === 'function') score = 'renderScore';
    else if (window.SFX && typeof window.SFX.render === 'function' && typeof window.scoreSound === 'function') {
      score = 'SFX.render';
    }
    return {
      seek: typeof window.seek === 'function',
      duration: Number(window.DURATION),
      spans,
      transparent: !!window.TRANSPARENT,
      score,
      width: canvas ? canvas.width : 0,
      height: canvas ? canvas.height : 0,
      realWidth: canvas ? nativeWidth.get.call(canvas) : 0,
      realHeight: canvas ? nativeHeight.get.call(canvas) : 0,
      loadFootage: typeof window.loadFootage === 'function' ? 'loadFootage'
        : (typeof window.loadARoll === 'function' ? 'loadARoll' : ''),
    };
  }
  async function useFootage(url) {
    if (typeof window.loadFootage === 'function') await window.loadFootage(url);
    else if (typeof window.loadARoll === 'function') await window.loadARoll(url);
    await new Promise((done) => Promise.resolve().then(() => Promise.resolve().then(done)));
  }
  // The score: the page's renderScore(sampleRate) (channel arrays) or the library's SFX.render(scoreSound, ...).
  let pcm = null;
  async function score(seconds, sampleRate, voiceover) {
    let channels = null, peak = 0;
    if (typeof window.renderScore === 'function') {
      const made = await window.renderScore(sampleRate);
      channels = made && made.numberOfChannels ? [...Array(made.numberOfChannels).keys()].map(
        (i) => made.getChannelData(i)) : made;
    } else if (window.SFX && typeof window.SFX.render === 'function' && typeof window.scoreSound === 'function') {
      const made = await window.SFX.render(window.scoreSound, seconds, sampleRate, { voiceover: !!voiceover });
      if (made && made.inter) {
        const inter = made.inter, count = Math.floor(inter.length / 2);
        const left = new Float32Array(count), right = new Float32Array(count);
        for (let i = 0; i < count; i++) { left[i] = inter[2 * i]; right[i] = inter[2 * i + 1]; }
        channels = [left, right];
      } else if (made && made.numberOfChannels) {
        channels = [...Array(made.numberOfChannels).keys()].map((i) => made.getChannelData(i));
      }
    }
    if (!channels || !channels.length) return null;
    if (channels.length === 1) channels = [channels[0], channels[0]];
    const frames = Math.ceil(seconds * sampleRate);
    pcm = new Int16Array(frames * 2);
    for (let i = 0; i < frames; i++) {
      for (let c = 0; c < 2; c++) {
        const v = i < channels[c].length ? channels[c][i] : 0;
        peak = Math.max(peak, Math.abs(v));
        const clipped = Math.max(-1, Math.min(1, v));
        pcm[2 * i + c] = Math.round(clipped * 32767);
      }
    }
    return { frames, peak, bytes: pcm.byteLength };
  }
  function scoreChunk(offset, length) {
    const bytes = new Uint8Array(pcm.buffer, offset, Math.min(length, pcm.byteLength - offset));
    let text = '';
    for (let i = 0; i < bytes.length; i += 0x8000) {
      text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(text);
  }
  Object.defineProperty(window, '__cutroom', {
    value: Object.freeze({ frame, info, variety, useFootage, score, scoreChunk, stage }),
    enumerable: false,
  });
})();
