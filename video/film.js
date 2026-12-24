// The whole film is a pure function of time: seek(t) draws the frame at t seconds.
// Every verse is PLAIN TEXT put in the DOM. All waves and badges are glyphs of dist/PoetryKitab.woff2.
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x))
const prog = (t, a, d) => clamp((t - a) / d)
const out = x => 1 - (1 - x) ** 4
const io = x => x < .5 ? 4 * x ** 3 : 1 - (-2 * x + 2) ** 3 / 2
const mix = (a, b, p) => a + (b - a) * p
const last = (list, t) => { let r = null; for (const e of list) if (e[0] <= t + 1e-6) r = e; return r }
const isMark = c => c >= 'ً' && c <= 'ْ'
const ASC = 2071 / 2048, DESC = 1386 / 2048          // hhea of PoetryKitab and Kitab (identical)
const R = 1800, BIG = 134                            // right text edge, size of one hemistich per line

// ---- Two identical worlds, light and dark; the dark one wipes over the light one ----
function world(cls) {
  const root = document.createElement('div'); root.className = 'world ' + cls; document.body.append(root)
  const add = (c, parent = root, html = '') => { const e = document.createElement('div'); e.className = c; e.innerHTML = html; parent.append(e); return e }
  const sheet = add('sheet'), bar = add('bar', root, '<span class="code"></span><span class="js">0 KB JS</span>'), stage = add('frame')
  return { root, sheet, bar, code: bar.firstChild, stage, add, en: add('cap en'), ar: add('cap ar2'), beats: [] }
}
const light = world(''), dark = world('dark')

// ---- Arabic line ----
// anchor: { x, at }  at = 'right' | index of the letter whose right edge stays at x
function place(e, text, size, baseline, x = R, at = 'right', style = {}) {
  if (e.textContent !== text) e.textContent = text
  e.style.fontSize = size + 'px'
  Object.assign(e.style, style)
  e.style.transform = 'none'
  const w = e.getBoundingClientRect().width
  const dx = x - (at === 'right' ? w : edge(e, at))
  const dy = baseline - (size - (ASC + DESC) * size) / 2 - ASC * size
  e.style.transform = `translate(${dx}px,${dy}px)`
  return { x: dx, w, size, baseline, text }
}
// x of the insertion point before character i (RTL: the right edge of character i)
function edge(e, i) {
  const n = e.firstChild, s = e.textContent, r = document.createRange()
  if (i === 0) { r.setStart(n, 0); r.setEnd(n, 1); return r.getBoundingClientRect().right }
  let j = i - 1; while (j > 0 && isMark(s[j])) j--
  r.setStart(n, j); r.setEnd(n, i); return r.getBoundingClientRect().left
}
function caretAt(c, e, box, i, since, show = 1) {
  const on = since < .5 || (since - .5) % 1 > .5
  Object.assign(c.style, { left: edge(e, i) - 3 + 'px', width: '6px', top: box.baseline - box.size * .92 + 'px', height: box.size * 1.26 + 'px', opacity: on ? show : 0 })
}
function selectAt(s, e, box, i, j, p) {              // highlight characters i..j, sweeping right to left
  const a = edge(e, i), b = edge(e, j), w = (a - b) * p
  Object.assign(s.style, { left: a - w + 'px', width: w + 'px', top: box.baseline - box.size * .98 + 'px', height: box.size * 1.38 + 'px', opacity: p > 0 ? 1 : 0 })
}
const fadeUp = (t, at, d = .34, dist = 26) => ({ o: prog(t, at, d * .7), dy: (1 - out(prog(t, at, d))) * dist })

// ---- Beats ----
// beat(world, start, end, setup): setup(add) builds the DOM once and returns draw(t), t in film seconds
const beat = (w, start, end, setup) => { const root = w.add('frame', w.stage); w.beats.push({ start, end, root, draw: setup((c, html) => w.add(c, root, html)) }) }
const CODE = [], CAP = []
const family = (typed, caret) => `<i>font-family: </i><b>"${typed}${caret ? '<u></u>' : ''}Kitab"</b><i>;</i>`
const feature = f => `<i>font-feature-settings: </i><b>"${f}" 1</b><i>;</i>`

const IMRU = 'قِفَا نَبْكِ مِنْ ذِكْرَى حَبِيبٍ وَمَنْزِلِ', IMRU2 = 'بِسِقْطِ اللِّوَى بَيْنَ الدَّخُولِ فَحَوْمَلِ'

// 1. Plain Kitab, then one CSS value
const SNAP = 1.45, B2 = 3.8
{
  const V = [IMRU, 'الْخَيْلُ وَاللَّيْلُ وَالْبَيْدَاءُ تَعْرِفُنِي', 'وَلَقَدْ ذَكَرْتُكِ وَالرِّمَاحُ نَوَاهِلُ'], Y = [310, 520, 730], NAME = 'Poetry '
  CODE.push([0, c => family('', c)])
  for (let i = 1; i <= NAME.length; i++) CODE.push([.62 + i * .08, c => family(NAME.slice(0, i), c)])
  CODE.push([SNAP + .6, () => family(NAME, false)])
  CAP.push([0, 'Poetry Kitab', 'شِعْر كِتَاب', 'title'], [SNAP + .62, 'The font itself names the meter.', 'الخط نفسه يسمّي البحر.'])
  beat(light, 0, B2, add => {
    const L = V.map(() => add('ar'))
    return t => L.forEach((e, i) => place(e, V[i], BIG, Y[i], R, 'right', {
      fontFamily: t < SNAP + i * .1 ? 'Kitab' : '"Poetry Kitab"',
      opacity: i ? 1 - prog(t, B2 - .22, .2) : 1 }))
  })
}

// 2. Delete one word, the meter breaks. Type it back, it heals.
const SEL = B2 + .8, DEL = SEL + .6, BACK = DEL + 2.4, HEAL = BACK + .54, B3 = HEAL + 1.55
{
  const pre = 'قِفَا نَبْكِ مِنْ', word = ' ذِكْرَى', post = ' حَبِيبٍ وَمَنْزِلِ', Y = [414, 672]
  const ev = [[B2, pre + word + post, pre.length + word.length], [DEL, pre + post, pre.length]]
  let s = ''; [' ذِ', 'كْ', 'رَ', 'ى'].forEach((k, i) => { s += k; ev.push([BACK + i * .27, pre + s + post, (pre + s).length]) })
  CAP.push([B2 + .3, 'Delete one word.', 'احذف كلمة واحدة.'], [DEL + .1, 'The first half breaks. The second holds.', 'انكسر الصدر، وبقي العجز سليمًا.'],
    [HEAL + .1, 'Type it back. It heals.', 'أعدها فيستقيم الوزن.'])
  beat(light, B2, B3, add => {
    const sel = add('sel'), a = add('ar'), b = add('ar'), c = add('caret')
    return t => {
      const p = io(prog(t, B2 - .001, .6)), gone = 1 - prog(t, B3 - .22, .2), e = last(ev, t), f = fadeUp(t, B2 + .25, .5)
      const A = place(a, e[1], BIG, mix(310, Y[0], p), R, 'right', { opacity: gone })
      place(b, IMRU2, BIG, Y[1] + f.dy, R, 'right', { opacity: f.o * gone })
      caretAt(c, a, A, e[2], t - Math.max(e[0], B2 + .6), prog(t, B2 + .6, .1) * gone)
      if (t >= SEL && t < DEL) c.style.opacity = 0
      if (t < DEL) selectAt(sel, a, A, pre.length + 1, pre.length + word.length, out(prog(t, SEL, .3))); else sel.style.opacity = 0
    }
  })
}

// 3. Both halves scan alone (full and short Wafir). Joined in one line, the font compares them.
const JOIN = B3 + 1.6, LAND = JOIN + .78, FILL = LAND + 2.0, B4 = FILL + 2.1
{
  const S = 'وَكَالنَّارِ الْحَيَاةُ فَمِنْ رَمَادٍ', A = 'أَوَاخِرُهَا وَأَوَّلُهَا', GAP = '   ', Y = [414, 672], Z = 98, YZ = 556
  const ev = [[LAND, S + GAP + A]]
  let s = S + GAP + A; [' دُ', 'خَ', 'ا', 'نُ'].forEach((k, i) => { s += k; ev.push([FILL + i * .2, s]) })
  CAP.push([B3 + .15, 'Each half scans on its own.', 'كل شطر سليم وحده.'], [LAND + .1, 'Side by side, one half is too short.', 'فإذا اجتمعا اختلّ البيت.'],
    [FILL + .7, 'Finish the line. It scans.', 'أكمل الشطر فيلتئم البيت.'])
  beat(light, B3, B4, add => {
    const a = add('ar'), b = add('ar'), c = add('caret'), probe = add('ar'); let X
    return t => {
      if (X === undefined) { place(probe, ev[0][1], Z, YZ); X = edge(probe, (S + GAP).length); probe.textContent = '' }
      const gone = 1 - prog(t, B4 - .22, .2)
      if (t < LAND - 1e-6) {
        const f = fadeUp(t, B3 + .04, .5), g = fadeUp(t, B3 + .16, .5), side = io(prog(t, JOIN, .5)), up = io(prog(t, JOIN + .26, .5))
        place(a, S, mix(BIG, Z, side), mix(Y[0], YZ, up) + f.dy, R, 'right', { opacity: f.o })
        const B = place(b, A, mix(BIG, Z, side), mix(Y[1], YZ, up) + g.dy, mix(R, X, side), 'right', { opacity: g.o })
        caretAt(c, b, B, 0, Math.min(t - B3 - .9, .4), t > B3 + .9 && t < JOIN ? 1 : 0)
      } else {
        const e = last(ev, t)
        b.style.opacity = 0
        const box = place(a, e[1], Z, YZ, R, 'right', { opacity: gone })
        caretAt(c, a, box, e[1].length, t - e[0], t > LAND + .7 ? gone : 0)
      }
    }
  })
}

// 4. Modes: the same broken verse, one CSS feature at a time, then the font's own dark palette
const M2 = B4 + 1.05, M1 = M2 + 1.45, DARK = M1 + 1.25, CASC = DARK + 1.45, END = CASC + 2.0, WIPE = .62
{
  const V = ['عَلَى قَدْرِ أَهْلِ الْعَزْمِ تَأْتِي الْعَزَائِمُ', 'وَتَأْتِي عَلَى الْكِرَامِ الْمَكَارِمُ'], Y = [414, 672]
  CODE.push([M2, () => feature('ss02')], [M1, () => feature('ss01')], [DARK, () => '<i>font-palette: </i><b>--dark</b><i>;</i>'], [CASC, () => family('Poetry ', false)])
  CAP.push([B4 + .1, 'Every line gets a label.', 'لكل شطر شارته.'], [M2 + .06, 'Or alert only when it breaks.', 'أو نبّهني عند الكسر فقط.'], [M1 + .06, 'Or just the underline.', 'أو التسطير وحده.'],
    [DARK, 'A dark palette, inside the font.', 'ألوان داكنة من الخط نفسه.'], [CASC + .1, 'All 16 classical meters are inside.', 'فيه البحور الستة عشر كلها.'])
  const verse = isDark => add => {
    const L = V.map(() => add('ar'))
    return t => L.forEach((e, i) => { const f = fadeUp(t, B4 + .04 + i * .12, .5)
      place(e, V[i], BIG, Y[i] + f.dy, R, 'right', { opacity: f.o * (1 - prog(t, CASC - .22, .2)), fontFeatureSettings: isDark || t < M2 ? 'normal' : t < M1 ? '"ss02" 1' : '"ss01" 1' }) })
  }
  beat(light, B4, CASC, verse(false))
  beat(dark, DARK, CASC, verse(true))
  const M = ['إِذَا الشَّعْبُ يَوْماً أَرَادَ الْحَيَاةَ', 'صُنْتُ نَفْسِي عَمَّا يُدَنِّسُ نَفْسِي', 'يَا لَيْلُ الصَّبُّ مَتَى غَدُهُ', 'جَادَكَ الْغَيْثُ إِذَا الْغَيْثُ هَمَى']
  beat(dark, CASC, END + WIPE, add => {
    const L = M.map(() => add('ar'))
    return t => L.forEach((e, i) => { const f = fadeUp(t, CASC + .02 + i * .15, .5, 34); place(e, M[i], 112, 284 + i * 167 + f.dy, R, 'right', { opacity: f.o }) })
  })
}

// 5. Closing card
const DURATION = END + 4.3
beat(light, END, 1e9, div => {
  const add = (id, html, cls = 'abs') => { const e = div(cls, html); if (id) e.id = id; return e }
  add('name-en', 'Poetry Kitab'); add('name-ar', 'شِعْر كِتَاب'); add('line-en', 'An Arabic font that catches\nbroken verse while you write.'); add('line-ar', 'خط يكشف البيت المكسور\nويسمّي بحره وأنت تكتب.')
  const S = [['16', 'classical\nmeters'], ['342', 'DFA states'], ['99.68%', 'right meter, on\nverses it accepts'], ['94.68%', 'broken verses\ncaught'], ['131 KB', 'WOFF2'], ['0 KB', 'JavaScript']]
    .map(([n, d], i) => { const e = add('', `<strong>${n}</strong><span>${d}</span>`, 'stat'); e.style.left = 120 + i * 285.6 + 'px'; return e })
  const F = [add('url', 'poetry-kitab.ieasybooks.com'), add('foot', 'Measured on 6,659 unseen verses and 1,316 broken ones')]
  const rise = (e, t, at, d = 30) => { const f = fadeUp(t, at, .6, d); e.style.opacity = f.o; e.style.transform = `translateY(${f.dy}px)` }
  return t => {
    S.forEach((e, i) => rise(e, t, END + .42 + i * .06)); F.forEach((e, i) => rise(e, t, END + .85 + i * .08, 16))
  }
})

CODE.sort((a, b) => a[0] - b[0]); CAP.sort((a, b) => a[0] - b[0])
function caption(w, t) {
  let k = CAP.findLastIndex(e => e[0] <= t + 1e-6)
  const next = CAP[k + 1]?.[0] ?? 1e9, [at, en, ar, cls = ''] = CAP[k]
  const o = (at ? prog(t, at, .22) : 1) * (1 - prog(t, next - .12, .12)), dy = at ? (1 - out(prog(t, at, .42))) * 18 : 0
  for (const [e, txt, c] of [[w.en, en, 'cap en '], [w.ar, ar, 'cap ar2 ']]) { e.textContent = txt; e.className = c + cls; e.style.opacity = o; e.style.transform = `translateY(${dy}px)` }
}
function drawWorld(w, t) {
  for (const b of w.beats) { const on = t >= b.start - 1e-6 && t < b.end - 1e-6; b.root.style.display = on ? '' : 'none'; if (on) b.draw(t) }
  const card = w === light && t >= END - 1e-6
  for (const e of [w.sheet, w.bar, w.en, w.ar]) e.style.display = card ? 'none' : ''
  // While the wipe runs, the light side keeps its old label and the dark side already has the new one.
  const u = w === light ? Math.min(t, DARK - .13) : Math.max(t, DARK + .5)
  const c = last(CODE, u); w.code.innerHTML = c[1](u - c[0] < .5 || (u - c[0]) % 1 < .5)
  caption(w, u)
}
window.duration = DURATION
window.marks = { SNAP, B2, SEL, DEL, BACK, HEAL, B3, JOIN, LAND, FILL, B4, M2, M1, DARK, CASC, END }
window.seek = t => {
  const inP = io(prog(t, DARK, WIPE)), outP = io(prog(t, END, WIPE))
  const darkOn = t >= DARK && outP < 1, lightOn = inP < 1 || t >= END
  dark.root.style.display = darkOn ? '' : 'none'; light.root.style.display = lightOn ? '' : 'none'
  dark.root.style.clipPath = `inset(0 ${outP * 100}% 0 ${(1 - inP) * 100}%)`
  if (darkOn) drawWorld(dark, t)
  if (lightOn) drawWorld(light, t)
}
for (const f of ['60px "Kitab"', '60px "Poetry Kitab"', '500 60px "Plex"', '600 60px "Plex"', '60px "Plex Mono"', '500 60px "Plex Mono"']) await document.fonts.load(f, 'اب ab')
window.seek(0); await document.fonts.ready
window.ready = true
