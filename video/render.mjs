// node render.mjs                     → dist/PoetryKitab-demo.mp4, web/demo.mp4, web/demo-poster.png
// node render.mjs --still 1.5,3 [dir] → PNG stills only
import { chromium } from 'playwright-core'
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { serve, VIDEO, ROOT } from './lib.mjs'

const FPS = 60, WORKERS = 5
const args = process.argv.slice(2), still = args[0] === '--still'
const s = await serve()
const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--font-render-hinting=none', '--force-color-profile=srgb', '--disable-lcd-text'] })
async function open(scale) {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: scale })
  page.on('pageerror', e => { console.error('PAGE ERROR', e.message); process.exitCode = 1 })
  page.on('response', r => { if (r.status() >= 400 && !r.url().endsWith('favicon.ico')) console.error(r.status(), r.url()) })
  await page.goto(s.base + '/video/film.html'); await page.waitForFunction('window.ready')
  return page
}
const shot = async (page, t, file) => { await page.evaluate(x => window.seek(x), t); await page.screenshot({ path: file }) }

if (still) {
  const dir = path.resolve(args[2] ?? path.join(VIDEO, 'work/stills')); fs.mkdirSync(dir, { recursive: true })
  const page = await open(1)
  for (const t of (args[1] ?? '').split(',').filter(Boolean)) await shot(page, +t, path.join(dir, `t${(+t).toFixed(2).padStart(5, '0')}.png`))
  console.log('duration', await page.evaluate(() => window.duration), await page.evaluate(() => window.marks), '→', dir)
} else {
  // Captured at 2x and scaled down, so glyph edges stay clean while things move. Frames are deleted after encoding.
  const dir = path.join(VIDEO, 'work/frames'); fs.rmSync(dir, { recursive: true, force: true }); fs.mkdirSync(dir, { recursive: true })
  const first = await open(2), total = Math.round(await first.evaluate(() => window.duration) * FPS)
  let next = 0, done = 0
  const pages = [first, ...await Promise.all(Array.from({ length: WORKERS - 1 }, () => open(2)))]
  await Promise.all(pages.map(async page => { while (next < total) { const i = next++; await shot(page, i / FPS, path.join(dir, `${String(i).padStart(5, '0')}.png`)); if (++done % 200 === 0) console.log(done, '/', total) } }))
  const mp4 = path.join(ROOT, 'dist/PoetryKitab-demo.mp4')
  await new Promise((ok, no) => spawn('ffmpeg', ['-y', '-v', 'error', '-framerate', String(FPS), '-i', path.join(dir, '%05d.png'),
    '-frames:v', String(total), '-vf', 'scale=1920:1080:flags=lanczos+accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv,format=yuv420p',
    '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-profile:v', 'high', '-level', '4.2', '-g', '120', '-bf', '2',
    '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv', '-an', '-movflags', '+faststart', mp4],
    { stdio: 'inherit' }).on('exit', c => c ? no(new Error('ffmpeg ' + c)) : ok()))
  fs.copyFileSync(mp4, path.join(ROOT, 'web/demo.mp4'))
  const poster = await open(1), at = await poster.evaluate(() => window.marks.DEL + 1.4)   // sadr broken, ajuz sound
  await shot(poster, at, path.join(ROOT, 'web/demo-poster.png'))
  fs.rmSync(path.join(VIDEO, 'work'), { recursive: true, force: true })
  console.log(total, 'frames →', mp4)
}
await browser.close(); s.close()
