// Cutroom Local - story renderer (GPL-3.0-or-later). Written for Cutroom.
//
// node render_story.mjs <job.json>
// Opens a story page (one HTML file that draws every frame on a canvas from the time t alone) in a headless
// browser with no network: fonts and Three.js come from Cutroom's local cache, every other request is refused and
// noted. Then, by the job's "action":
//   check   load the page, read what it offers, time a few frames, look for an empty frame
//   stills  draw the given times to PNG files
//   render  draw every frame of each span to a video clip (FFmpeg), and the page's sound score to a WAV
// Progress lines: "progress 42%". The result is written as JSON to job.result.
import { spawn } from 'node:child_process';
import { promises as fs, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const START = performance.now();
const ORIGIN = 'http://cutroom.story/';
const HERE = path.dirname(fileURLToPath(import.meta.url));
const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const result = { ok: false, errors: [], network: [], notes: [], info: null, clips: [], score: null, stills: [],
  frame_ms: null, variety: [], seconds: {} };
const fpsValue = (() => {
  const [a, b] = String(job.fps || 30).split('/').map(Number);
  return b ? a / b : a;
})();
let lastPercent = -1;

function progress(fraction) {
  const percent = Math.max(0, Math.min(100, Math.floor(fraction * 100)));
  if (percent !== lastPercent) { lastPercent = percent; console.log(`progress ${percent}%`); }
}

async function writeResult() {
  await fs.writeFile(job.result, JSON.stringify(result, null, 1), 'utf8');
}

class StoryFailure extends Error {}

// ------------------------------------------------------------------------------------------- the page and its files
const pageHtml = readFileSync(job.page, 'utf8');
const shim = readFileSync(path.join(HERE, 'page_shim.js'), 'utf8');

function stageSize(html) {
  const tags = html.match(/<canvas\b[^>]*>/gi) || [];
  const tag = tags.find((t) => /\bid\s*=\s*["']stage["']/i.test(t)) || tags[0];
  if (!tag) return null;
  const w = Number((tag.match(/\bwidth\s*=\s*["']?(\d+)/i) || [])[1]);
  const h = Number((tag.match(/\bheight\s*=\s*["']?(\d+)/i) || [])[1]);
  return w > 0 && h > 0 ? { w, h } : null;
}

const TYPES = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.woff': 'font/woff',
  '.ttf': 'font/ttf', '.otf': 'font/otf', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml',
  '.json': 'application/json', '.html': 'text/html' };

async function serveFile(request, file) {
  try {
    const body = await fs.readFile(file);
    const type = TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream';
    await request.respond({ status: 200, contentType: type, body, headers: { 'Access-Control-Allow-Origin': '*' } });
  } catch (error) {
    await request.respond({ status: 404, contentType: 'text/plain', body: 'not found' });
  }
}

function fontCss(url) {
  const families = new URL(url).searchParams.getAll('family').map((f) => f.split(':')[0].replace(/\+/g, ' '));
  const css = [];
  for (const family of families) {
    const text = (job.font_css || {})[family];
    if (text) css.push(text);
    else if (!result.notes.includes(`font not in the local cache: ${family}`)) {
      result.notes.push(`font not in the local cache: ${family}`);
    }
  }
  return css.join('\n');
}

async function route(request) {
  const url = request.url();
  if (url.startsWith('data:') || url.startsWith('blob:')) return request.continue();
  if (url === ORIGIN + 'index.html') {
    return request.respond({ status: 200, contentType: 'text/html; charset=utf-8', body: pageHtml });
  }
  if (url.startsWith(ORIGIN + 'assets/') && job.assets_dir) {
    const relative = decodeURIComponent(url.slice((ORIGIN + 'assets/').length).split('?')[0]);
    const file = path.resolve(job.assets_dir, relative);
    if (file.startsWith(path.resolve(job.assets_dir) + path.sep)) return serveFile(request, file);
  }
  if (url.startsWith(ORIGIN + 'files/') && job.page_dir) {
    const relative = decodeURIComponent(url.slice((ORIGIN + 'files/').length).split('?')[0]);
    const file = path.resolve(job.page_dir, relative);
    if (file.startsWith(path.resolve(job.page_dir) + path.sep)) return serveFile(request, file);
  }
  if (url.startsWith('https://fonts.googleapis.com/css')) {
    return request.respond({ status: 200, contentType: 'text/css', body: fontCss(url),
      headers: { 'Access-Control-Allow-Origin': '*' } });
  }
  for (const [ending, file] of Object.entries(job.routes || {})) {
    if (url.split('?')[0].endsWith(ending)) return serveFile(request, file);
  }
  if (url.startsWith(ORIGIN)) return request.respond({ status: 404, contentType: 'text/plain', body: 'not found' });
  if (!result.network.includes(url)) result.network.push(url);
  return request.abort('blockedbyclient');
}

// ------------------------------------------------------------------------------------------- the browser
async function launch() {
  const puppeteer = (await import(pathToFileURL(job.puppeteer).href)).default;
  const shell = /headless[-_]shell/i.test(job.browser);
  return puppeteer.launch({
    executablePath: job.browser,
    headless: shell ? 'shell' : true,
    pipe: true,
    protocolTimeout: 600000,
    args: ['--mute-audio', '--hide-scrollbars', '--font-render-hinting=none', '--force-color-profile=srgb',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
      '--disable-backgrounding-occluded-windows', '--no-first-run', '--no-default-browser-check',
      '--disable-extensions', '--disable-sync', '--disable-component-update', '--disable-domain-reliability',
      '--metrics-recording-only', '--disable-features=Translate,MediaRouter,OptimizationHints',
      ...(job.browser_args || ['--use-angle=swiftshader', '--enable-unsafe-swiftshader',
        '--disable-accelerated-2d-canvas'])],
  });
}

async function openPage(browser, scale, withFootage = true) {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  page.setDefaultTimeout(job.load_timeout_ms || 90000);
  await page.setViewport({ width: 1280, height: 900, deviceScaleFactor: 1 });
  page.on('pageerror', (error) => result.errors.push(String((error && error.message) || error)));
  page.on('console', (message) => {
    const text = message.text();
    if (message.type() === 'error' && !/^Failed to load resource/.test(text)) result.errors.push('console: ' + text);
  });
  await page.setRequestInterception(true);
  page.on('request', (request) => { route(request).catch(() => {}); });
  const config = { scale, footage: !!job.footage, footageDuration: job.footage_duration || 0 };
  await page.evaluateOnNewDocument(`window.__cutroomConfig = ${JSON.stringify(config)};`);
  await page.evaluateOnNewDocument(shim);
  await page.goto(ORIGIN + 'index.html', { waitUntil: 'load' });
  const waitsForReady = /__ready/.test(pageHtml);
  try {
    await page.waitForFunction((ready) => typeof window.seek === 'function' && Number.isFinite(Number(window.DURATION))
      && (!ready || window.__ready === true), { timeout: waitsForReady ? (job.load_timeout_ms || 90000) : 5000 },
    waitsForReady);
  } catch (error) {
    const missing = await page.evaluate(() => [typeof window.seek === 'function' ? '' : 'window.seek(t)',
      Number.isFinite(Number(window.DURATION)) ? '' : 'window.DURATION'].filter(Boolean)).catch(() => []);
    if (missing.length) throw new StoryFailure(`The page does not set ${missing.join(' or ')}.`);
    throw new StoryFailure('The page did not finish loading in time.');
  }
  await page.evaluate(() => document.fonts.ready.then(() => true));
  if (job.footage && withFootage) {
    await page.evaluate((url) => window.__cutroom.useFootage(url), ORIGIN + 'footage.mp4');
  }
  return page;
}

// ------------------------------------------------------------------------------------------- FFmpeg
function footageFilter() {
  // Cover the output size, keep the shape: the page fits the frame itself.
  const W = job.width, H = job.height;
  return `fps=${job.fps},scale='if(gt(a,${W}/${H}),-2,${W})':'if(gt(a,${W}/${H}),${H},-2)':flags=bicubic`;
}

// JPEG frames of the footage from frame n0 on (count frames), one at a time.
function footageFrames(n0, count) {
  const ffmpeg = spawn(job.ffmpeg, ['-v', 'error', '-ss', (n0 / fpsValue).toFixed(6), '-i', job.footage,
    '-frames:v', String(count), '-vf', footageFilter(), '-f', 'image2pipe', '-c:v', 'mjpeg', '-q:v', '2', '-'],
  { stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true });
  let buffer = Buffer.alloc(0), done = false, waiting = null;
  const frames = [];
  ffmpeg.stdout.on('data', (chunk) => {
    buffer = Buffer.concat([buffer, chunk]);
    for (;;) {
      const start = buffer.indexOf(Buffer.from([0xff, 0xd8]));
      const end = start >= 0 ? buffer.indexOf(Buffer.from([0xff, 0xd9]), start + 2) : -1;
      if (start < 0 || end < 0) break;
      frames.push(buffer.subarray(start, end + 2));
      buffer = buffer.subarray(end + 2);
    }
    if (frames.length > 4) ffmpeg.stdout.pause();
    if (waiting && frames.length) { const w = waiting; waiting = null; w(); }
  });
  ffmpeg.stdout.on('end', () => { done = true; if (waiting) { const w = waiting; waiting = null; w(); } });
  let last = null;
  return {
    async next() {
      while (!frames.length && !done) await new Promise((resolve) => { waiting = resolve; });
      if (frames.length) {
        last = frames.shift();
        if (frames.length <= 4) ffmpeg.stdout.resume();
      }
      return last; // The footage ended early: its last frame holds.
    },
    stop() { try { ffmpeg.kill(); } catch (error) { /* already ended */ } },
  };
}

async function footageAt(t) {
  const reader = footageFrames(Math.round(t * fpsValue), 1);
  const frame = await reader.next();
  reader.stop();
  return frame;
}

function encoder(file, alpha, realWidth, realHeight) {
  const size = realWidth !== job.width || realHeight !== job.height
    ? ['-vf', `scale=${job.width}:${job.height}:force_original_aspect_ratio=decrease:flags=lanczos,`
      + `pad=${job.width}:${job.height}:(ow-iw)/2:(oh-ih)/2:color=black@0`] : [];
  const output = alpha
    ? ['-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le', '-vendor', 'apl0']
    : ['-c:v', 'libx264', '-preset', job.preset || 'medium', '-crf', String(job.crf ?? 16), '-pix_fmt', 'yuv420p',
      '-color_range', 'tv', '-movflags', '+faststart'];
  const ffmpeg = spawn(job.ffmpeg, ['-v', 'error', '-y', '-f', 'image2pipe', '-framerate', String(job.fps),
    '-c:v', alpha ? 'png' : 'mjpeg', '-i', '-', ...size, ...output, '-r', String(job.fps), '-an', file],
  { stdio: ['pipe', 'ignore', 'pipe'], windowsHide: true });
  let errorText = '';
  ffmpeg.stderr.on('data', (chunk) => { errorText = (errorText + chunk.toString()).slice(-2000); });
  const finished = new Promise((resolve) => ffmpeg.on('close', (code) => resolve(code)));
  return {
    async write(bytes) {
      if (!ffmpeg.stdin.write(bytes)) await new Promise((resolve) => ffmpeg.stdin.once('drain', resolve));
    },
    async close() {
      ffmpeg.stdin.end();
      const code = await finished;
      if (code !== 0) throw new StoryFailure(`FFmpeg could not encode the story clip: ${errorText.trim()}`);
    },
  };
}

function runFfmpeg(args) {
  return new Promise((resolve, reject) => {
    const ffmpeg = spawn(job.ffmpeg, args, { stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true });
    let errorText = '';
    ffmpeg.stderr.on('data', (chunk) => { errorText = (errorText + chunk.toString()).slice(-2000); });
    ffmpeg.on('close', (code) => (code === 0 ? resolve() : reject(new StoryFailure(`FFmpeg failed: ${errorText}`))));
  });
}

// ------------------------------------------------------------------------------------------- the actions
async function pageInfo(page) {
  const info = await page.evaluate(() => window.__cutroom.info());
  result.info = info;
  return info;
}

function spansOf(info) {
  // Never past the page's own length (its last frame would only stand still) nor past the video's.
  const duration = Math.min(job.duration || info.duration, info.duration);
  const raw = job.spans || info.spans || [[0, duration]];
  return raw.map(([a, b]) => [Math.max(0, Number(a)), Math.min(duration, Number(b))]).filter(([a, b]) => b > a);
}

async function check(browser, scale) {
  const page = await openPage(browser, scale);
  const info = await pageInfo(page);
  const duration = job.duration || info.duration;
  const spans = spansOf(info);
  const times = [];
  for (const [a, b] of spans) {
    for (let k = 0; k < 5; k++) times.push(a + ((b - a) * (k + 0.5)) / 5);
  }
  if (!times.length && duration > 0) times.push(duration / 2);
  const still = job.footage ? (await footageAt(times[Math.floor(times.length / 2)] || 0)) : null;
  let total = 0;
  for (const t of times) {
    const drawn = await page.evaluate((tt, f) => window.__cutroom.frame(tt, f, '', 0), t,
      still ? still.toString('base64') : '');
    total += drawn.ms;
    const look = await page.evaluate(() => window.__cutroom.variety());
    result.variety.push({ t, range: look.range, alpha: look.alpha });
  }
  result.frame_ms = times.length ? total / times.length : null;
}

async function stills(browser, scale) {
  const page = await openPage(browser, scale);
  await pageInfo(page);
  await fs.mkdir(job.out_dir, { recursive: true });
  let index = 0;
  for (const t of job.times) {
    const still = job.footage ? await footageAt(t) : null;
    const drawn = await page.evaluate((tt, f) => window.__cutroom.frame(tt, f, 'image/png'), t,
      still ? still.toString('base64') : '');
    const file = path.join(job.out_dir, `still-${String(index).padStart(3, '0')}.png`);
    await fs.writeFile(file, Buffer.from(drawn.image, 'base64'));
    result.stills.push(file);
    index += 1;
    progress(index / job.times.length);
  }
}

async function render(browser, scale) {
  // The score is made on its own page (no footage, page size) while the frames are drawn: an offline audio
  // render can take as long as the frames.
  const scoreTask = job.score === false ? null : openPage(browser, 1, false).then(async (page) => {
    const pageLength = await page.evaluate(() => Number(window.DURATION));
    await scoreWav(page, job.duration || pageLength);
    await page.browserContext().close();
  });
  scoreTask?.catch(() => {});
  const first = await openPage(browser, scale);
  const info = await pageInfo(first);
  const alpha = info.transparent;
  const spans = spansOf(info);
  await fs.mkdir(job.out_dir, { recursive: true });
  // Frames of each span, in chunks the workers share.
  const chunks = [];
  const plans = spans.map(([a, b], index) => {
    const n0 = Math.round(a * fpsValue), n1 = Math.max(n0 + 1, Math.round(b * fpsValue));
    const parts = [];
    const size = Math.max(30, Math.ceil((n1 - n0) / Math.max(1, job.workers || 1)));
    for (let n = n0; n < n1; n += size) {
      const chunk = { span: index, n0: n, count: Math.min(size, n1 - n),
        file: path.join(job.out_dir, `.part-${index}-${n}.${alpha ? 'mov' : 'mp4'}`) };
      parts.push(chunk);
      chunks.push(chunk);
    }
    return { start: n0 / fpsValue, end: n1 / fpsValue, frames: n1 - n0, parts };
  });
  const total = chunks.reduce((sum, c) => sum + c.count, 0);
  let done = 0, drawMs = 0;
  const timing = { decode: 0, page: 0, footage: 0, picture: 0, encode: 0 }; // Milliseconds, summed over workers.
  result.timing = timing;
  const pages = [first];
  const workers = Math.max(1, Math.min(job.workers || 1, chunks.length));
  pages.push(...await Promise.all([...Array(workers - 1)].map(() => openPage(browser, scale))));
  const queue = chunks.slice();
  const type = alpha ? 'image/png' : 'image/jpeg';
  const quality = job.jpeg_quality || 0.94;
  async function work(page) {
    for (let chunk = queue.shift(); chunk; chunk = queue.shift()) {
      const reader = job.footage ? footageFrames(chunk.n0, chunk.count) : null;
      const out = encoder(chunk.file, alpha, info.realWidth, info.realHeight);
      try {
        for (let i = 0; i < chunk.count; i++) {
          const t = (chunk.n0 + i) / fpsValue;
          let mark = performance.now();
          const still = reader ? await reader.next() : null;
          timing.decode += performance.now() - mark;
          mark = performance.now();
          const drawn = await page.evaluate((tt, f, ty, q) => window.__cutroom.frame(tt, f, ty, q), t,
            still ? still.toString('base64') : '', type, quality);
          timing.page += performance.now() - mark;
          timing.footage += drawn.footageMs;
          timing.picture += drawn.pictureMs;
          drawMs += drawn.ms;
          mark = performance.now();
          await out.write(Buffer.from(drawn.image, 'base64'));
          timing.encode += performance.now() - mark;
          done += 1;
          progress((0.95 * done) / total);
        }
      } finally {
        if (reader) reader.stop();
      }
      await out.close();
    }
  }
  result.seconds.pages_open = (performance.now() - START) / 1000;
  await Promise.all(pages.map((page) => work(page)));
  result.seconds.frames_drawn = (performance.now() - START) / 1000;
  result.frame_ms = total ? drawMs / total : null;
  for (const [index, plan] of plans.entries()) {
    const file = path.join(job.out_dir, `story-${String(index + 1).padStart(2, '0')}.${alpha ? 'mov' : 'mp4'}`);
    if (plan.parts.length === 1) {
      await fs.rm(file, { force: true });
      await fs.rename(plan.parts[0].file, file);
    } else {
      const list = path.join(job.out_dir, `.parts-${index}.txt`);
      await fs.writeFile(list, plan.parts.map((p) => `file '${p.file.replace(/\\/g, '/').replace(/'/g, "'\\''")}'`)
        .join('\n'), 'utf8');
      await runFfmpeg(['-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', list, '-c', 'copy', file]);
      for (const p of plan.parts) await fs.rm(p.file, { force: true });
      await fs.rm(list, { force: true });
    }
    result.clips.push({ start: plan.start, end: plan.end, path: file, alpha, frames: plan.frames });
  }
  if (scoreTask) await scoreTask;
  result.seconds.score_made = (performance.now() - START) / 1000;
  progress(1);
}

async function scoreWav(page, seconds) {
  const sampleRate = 48000;
  const made = await page.evaluate((s, r, v) => window.__cutroom.score(s, r, v), seconds, sampleRate,
    job.voiceover !== false);
  if (!made) { result.notes.push('the page has no sound score'); return; }
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + made.bytes, 4);
  header.write('WAVE', 8);
  header.write('fmt ', 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(2, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * 4, 28);
  header.writeUInt16LE(4, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(made.bytes, 40);
  const file = path.join(job.out_dir, 'score.wav');
  const handle = await fs.open(file, 'w');
  try {
    await handle.write(header);
    const step = 3 << 20;
    for (let offset = 0; offset < made.bytes; offset += step) {
      const text = await page.evaluate((o, l) => window.__cutroom.scoreChunk(o, l), offset, step);
      await handle.write(Buffer.from(text, 'base64'));
    }
  } finally {
    await handle.close();
  }
  result.score = { path: file, frames: made.frames, peak: made.peak, sample_rate: sampleRate };
}

// ------------------------------------------------------------------------------------------- main
async function main() {
  let browser = null;
  try {
    let size = stageSize(pageHtml);
    browser = await launch();
    if (!size) { // No canvas size in the markup: ask the page once at scale 1.
      const probe = await openPage(browser, 1);
      const info = await probe.evaluate(() => window.__cutroom.info());
      size = { w: info.width, h: info.height };
      await probe.browserContext().close();
    }
    if (!job.width || !job.height) { // The page's shape, its short side at job.short_side (sharp, not blown up).
      const grow = job.scale || (job.short_side ? job.short_side / Math.min(size.w, size.h) : 1);
      job.width = Math.round(size.w * grow);
      job.height = Math.round(size.h * grow);
    }
    job.width += job.width % 2;
    job.height += job.height % 2;
    const scale = Math.min(job.width / size.w, job.height / size.h);
    if (job.action === 'check') await check(browser, scale);
    else if (job.action === 'stills') await stills(browser, scale);
    else if (job.action === 'render') await render(browser, scale);
    else throw new StoryFailure(`Unknown action ${job.action}.`);
    result.ok = true;
  } catch (error) {
    result.failure = error instanceof StoryFailure ? error.message : String((error && error.stack) || error);
  } finally {
    if (browser) await browser.close().catch(() => {});
    await writeResult();
  }
}

await main();
