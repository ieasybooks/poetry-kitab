import http from 'node:http'; import fs from 'node:fs'; import path from 'node:path'; import { fileURLToPath } from 'node:url'
export const VIDEO = path.dirname(fileURLToPath(import.meta.url))
export const ROOT = path.dirname(VIDEO)
const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.mjs': 'text/javascript', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.png': 'image/png' }
export function serve() {
  const s = http.createServer((q, r) => {
    const f = path.join(ROOT, path.normalize(decodeURIComponent(new URL(q.url, 'http://x').pathname)))
    if (!f.startsWith(ROOT + path.sep) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { r.writeHead(404); return r.end() }
    r.writeHead(200, { 'content-type': MIME[path.extname(f)] ?? 'application/octet-stream' }); fs.createReadStream(f).pipe(r)
  })
  return new Promise(ok => s.listen(0, '127.0.0.1', () => ok({ base: `http://127.0.0.1:${s.address().port}`, close: () => s.close() })))
}
