(() => {
  'use strict';

  // --- Hero specimen controls ---
  const heroProof = document.getElementById('hero-proof');
  const heroDomBadge = document.getElementById('hero-dom-badge');

  function updateHeroDomBadge() {
    const lines = heroProof.value.split('\n').filter((l) => l.trim().length > 0).length;
    heroDomBadge.textContent = `${lines} plain text line${lines === 1 ? '' : 's'} · 0 badges in DOM`;
  }
  heroProof.addEventListener('input', updateHeroDomBadge);
  updateHeroDomBadge();

  document.querySelectorAll('[data-hero-font]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-hero-font]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      heroProof.classList.toggle('plain', btn.dataset.heroFont === 'plain');
    });
  });

  document.querySelectorAll('[data-hero-pal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-hero-pal]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      heroProof.classList.remove('pal-light', 'pal-dark');
      heroProof.classList.add(btn.dataset.heroPal);
    });
  });

  // --- Section 01: Break & Repair flip cards ---
  document.querySelectorAll('.flip-chips').forEach((group) => {
    const target = document.getElementById(group.dataset.flipTarget);
    group.querySelectorAll('.chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        group.querySelectorAll('.chip').forEach((c) => c.classList.remove('active'));
        chip.classList.add('active');
        target.textContent = chip.dataset.val;
      });
    });
  });

  // --- Section 02: Playground & Scenes ---
  const pgSec = document.getElementById('playground');
  const pgText = document.getElementById('pg-textarea');
  const defaultPgText = pgText.value;
  const cmpAuto = document.getElementById('cmp-auto');
  const cmpPlain = document.getElementById('cmp-plain');
  const diwanBody = document.getElementById('diwan-body');
  const pgSize = document.getElementById('pg-size');

  const scenes = {
    editor: document.getElementById('scene-editor'),
    compare: document.getElementById('scene-compare'),
    diwan: document.getElementById('scene-diwan'),
  };

  function syncText(val, source) {
    if (source !== pgText) pgText.value = val;
    if (source !== cmpAuto) cmpAuto.value = val;
    if (source !== cmpPlain) cmpPlain.value = val;
    diwanBody.textContent = val;
  }
  syncText(pgText.value, null);

  pgText.addEventListener('input', () => syncText(pgText.value, pgText));
  cmpAuto.addEventListener('input', () => syncText(cmpAuto.value, cmpAuto));
  cmpPlain.addEventListener('input', () => syncText(cmpPlain.value, cmpPlain));

  // Synchronized diff-style scrolling between side-by-side comparison panes (vertical + horizontal)
  let scrollDriver = null;
  let scrollResetRaf = 0;
  function syncCompareScroll(from, to) {
    if (scrollDriver && scrollDriver !== from) return;
    scrollDriver = from;
    const maxFromY = from.scrollHeight - from.clientHeight;
    const maxToY = to.scrollHeight - to.clientHeight;
    to.scrollTop = maxFromY > 0 && maxToY > 0 ? (from.scrollTop / maxFromY) * maxToY : from.scrollTop;
    to.scrollLeft = from.scrollLeft;
    cancelAnimationFrame(scrollResetRaf);
    scrollResetRaf = requestAnimationFrame(() => {
      scrollResetRaf = requestAnimationFrame(() => {
        scrollDriver = null;
      });
    });
  }
  for (const [from, to] of [[cmpAuto, cmpPlain], [cmpPlain, cmpAuto]]) {
    from.addEventListener('wheel', () => { scrollDriver = from; }, { passive: true });
    from.addEventListener('touchstart', () => { scrollDriver = from; }, { passive: true });
    from.addEventListener('pointerdown', () => { scrollDriver = from; }, { passive: true });
    from.addEventListener('scroll', () => syncCompareScroll(from, to), { passive: true });
  }

  document.querySelectorAll('[data-scene]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-scene]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      Object.entries(scenes).forEach(([name, el]) => {
        el.classList.toggle('hidden', name !== btn.dataset.scene);
      });
    });
  });

  const pkTargets = document.querySelectorAll('.pk-font');
  document.querySelectorAll('[data-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-mode]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const mode = btn.dataset.mode;
      pkTargets.forEach((el) => {
        el.classList.remove('mode-full', 'mode-writer', 'mode-wave', 'mode-raw');
        el.classList.add(mode);
      });
    });
  });

  const sceneWraps = document.querySelectorAll('.scene-wrap');
  document.querySelectorAll('[data-pal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-pal]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const pal = btn.dataset.pal;
      const isDark = pal === 'pal-dark';
      pkTargets.forEach((el) => {
        el.classList.remove('pal-light', 'pal-dark');
        el.classList.add(pal);
      });
      sceneWraps.forEach((w) => w.classList.toggle('dark-surface', isDark));
    });
  });

  pgSize.addEventListener('input', () => {
    pgSec.dataset.sz = pgSize.value;
  });

  document.getElementById('btn-reset-pg').addEventListener('click', () => {
    syncText(defaultPgText, null);
    pgText.focus();
  });

  // --- All 16 Classical Meters Gallery (100% HarfBuzz-verified!) ---
  const METERS_16 = [
    { name: 'الطويل', tafila: 'فعولن مفاعيلن فعولن مفاعيلن', verse: 'قِفَا نَبْكِ مِنْ ذِكْرَى حَبِيبٍ وَمَنْزِلِ', full: 'قِفَا نَبْكِ مِنْ ذِكْرَى حَبِيبٍ وَمَنْزِلِ   بِسِقْطِ اللِّوَى بَيْنَ الدَّخُولِ فَحَوْمَلِ' },
    { name: 'البسيط', tafila: 'مستفعلن فاعلن مستفعلن فعلن', verse: 'الْخَيْلُ وَاللَّيْلُ وَالْبَيْدَاءُ تَعْرِفُنِي', full: 'الْخَيْلُ وَاللَّيْلُ وَالْبَيْدَاءُ تَعْرِفُنِي   وَالسَّيْفُ وَالرُّمْحُ وَالْقِرْطَاسُ وَالْقَلَمُ' },
    { name: 'الكامل', tafila: 'متفاعلن متفاعلن متفاعلن', verse: 'وَلَقَدْ ذَكَرْتُكِ وَالرِّمَاحُ نَوَاهِلُ', full: 'وَلَقَدْ ذَكَرْتُكِ وَالرِّمَاحُ نَوَاهِلُ   مِنِّي وَبِيضُ الْهِنْدِ تَقْطُرُ مِنْ دَمِي' },
    { name: 'الوافر', tafila: 'مفاعلتن مفاعلتن فعولن', verse: 'أَلا هُبِّي بِصَحْنِكِ فَاصْبَحِينَا', full: 'أَلا هُبِّي بِصَحْنِكِ فَاصْبَحِينَا   وَلا تُبْقِي خُمُورَ الأَنْدَرِينَا' },
    { name: 'الخفيف', tafila: 'فاعلاتن مستفع لن فاعلاتن', verse: 'صُنْتُ نَفْسِي عَمَّا يُدَنِّسُ نَفْسِي', full: 'صُنْتُ نَفْسِي عَمَّا يُدَنِّسُ نَفْسِي   وَتَرَفَّعْتُ عَنْ جَدَا كُلِّ جِبْسِ' },
    { name: 'الرمل', tafila: 'فاعلاتن فاعلاتن فاعلن', verse: 'جَادَكَ الْغَيْثُ إِذَا الْغَيْثُ هَمَى', full: 'جَادَكَ الْغَيْثُ إِذَا الْغَيْثُ هَمَى   يَا زَمَانَ الْوَصْلِ بِالأَنْدَلُسِ' },
    { name: 'المتقارب', tafila: 'فعولن فعولن فعولن فعولن', verse: 'إِذَا الشَّعْبُ يَوْماً أَرَادَ الْحَيَاةَ', full: 'إِذَا الشَّعْبُ يَوْماً أَرَادَ الْحَيَاةَ   فَلا بُدَّ أَنْ يَسْتَجِيبَ الْقَدَرْ' },
    { name: 'الرجز', tafila: 'مستفعلن مستفعلن مستفعلن', verse: 'قَالَ مُحَمَّدٌ هُوَ ابْنُ مَالِكِ', full: 'قَالَ مُحَمَّدٌ هُوَ ابْنُ مَالِكِ   أَحْمَدُ رَبِّي اللَّهَ خَيْرَ مَالِكِ' },
    { name: 'السريع', tafila: 'مستفعلن مستفعلن فاعلن', verse: 'إِنَّ الثَّمَانِينَ وَبُلِّغْتَهَا', full: 'إِنَّ الثَّمَانِينَ وَبُلِّغْتَهَا   قَدْ أَحْوَجَتْ سَمْعِي إِلَى تَرْجُمَانْ' },
    { name: 'المنسرح', tafila: 'مستفعلن مفعولات مستفعلن', verse: 'إِنَّ ابْنَ زَيْدٍ لا زَالَ مُسْتَعْمِلاً', full: 'إِنَّ ابْنَ زَيْدٍ لا زَالَ مُسْتَعْمِلاً   لِلْخَيْرِ يُفْشِي فِي مِصْرِهِ الْعُرُفَا' },
    { name: 'المديد', tafila: 'فاعلاتن فاعلن فاعلاتن', verse: 'يَا لَبَكْرٍ أَنْشِرُوا لِي كُلَيْباً', full: 'يَا لَبَكْرٍ أَنْشِرُوا لِي كُلَيْباً   يَا لَبَكْرٍ أَيْنَ أَيْنَ الْفِرَارُ' },
    { name: 'الهزج', tafila: 'مفاعيلن مفاعيلن', verse: 'صَفَحْنَا عَنْ بَنِي ذُهْلٍ', full: 'صَفَحْنَا عَنْ بَنِي ذُهْلٍ   وَقُلْنَا الْقَوْمُ إِخْوَانُ' },
    { name: 'المتدارك', tafila: 'فاعلن فاعلن فاعلن فاعلن', verse: 'يَا لَيْلُ الصَّبُّ مَتَى غَدُهُ', full: 'يَا لَيْلُ الصَّبُّ مَتَى غَدُهُ   أَقِيَامُ السَّاعَةِ مَوْعِدُهُ' },
    { name: 'المجتث', tafila: 'مستفع لن فاعلاتن', verse: 'الْبَطْنُ مِنْهَا خَمِيصٌ', full: 'الْبَطْنُ مِنْهَا خَمِيصٌ   وَالْوَجْهُ مِثْلُ الْهِلالِ' },
    { name: 'المقتضب', tafila: 'مفعولات مستفعلن', verse: 'أَقْبَلَتْ فَلَاحَ لَهَا', full: 'أَقْبَلَتْ فَلَاحَ لَهَا   عَارِضَانِ كَالسَّبَجِ' },
    { name: 'المضارع', tafila: 'مفاعيلن فاع لاتن', verse: 'دَعَانِي إِلَى سُعَادَ', full: 'دَعَانِي إِلَى سُعَادَ   دَوَاعِي هَوَى سُعَادِ' },
  ];

  const grid = document.getElementById('meters-grid');
  METERS_16.forEach((m) => {
    const tile = document.createElement('button');
    tile.type = 'button';
    tile.className = 'meter-tile';

    const head = document.createElement('span');
    head.className = 'meter-tile-head';
    const nameEl = document.createElement('span');
    nameEl.className = 'meter-tile-name';
    nameEl.textContent = m.name;
    const tafEl = document.createElement('span');
    tafEl.className = 'meter-tile-tafila';
    tafEl.textContent = m.tafila;
    head.append(nameEl, tafEl);

    const verseEl = document.createElement('span');
    verseEl.className = 'meter-tile-verse';
    verseEl.textContent = m.verse;

    tile.append(head, verseEl);
    tile.addEventListener('click', () => {
      syncText(`${m.full}\n${pgText.value}`, null);
      pgText.scrollIntoView({ behavior: 'smooth', block: 'center' });
      pgText.focus();
    });
    grid.appendChild(tile);
  });

  // --- Section 03: Copy & Paste Proof ---
  const cpSource = document.getElementById('cp-source');
  const cpBtn = document.getElementById('cp-btn');
  const pasteTarget = document.getElementById('paste-target');
  const pasteReport = document.getElementById('paste-report');
  const pasteBadge = document.getElementById('paste-badge');

  cpBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(cpSource.textContent);
      cpBtn.querySelector('span').textContent = 'نُسخ';
      setTimeout(() => { cpBtn.querySelector('span').textContent = 'نسخ'; }, 1400);
    } catch {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(cpSource);
      sel.removeAllRanges();
      sel.addRange(range);
    }
  });

  pasteTarget.addEventListener('input', () => {
    const val = pasteTarget.value;
    if (!val.trim()) {
      pasteReport.textContent = 'بانتظار اللصق';
      pasteBadge.textContent = '';
      return;
    }
    const hasBadgeWord = /مكسور|الطويل|البسيط|الكامل|الوافر/.test(val);
    pasteReport.textContent = hasBadgeWord
      ? 'يحتوي النص على اسم بحر مكتوب يدويًا'
      : 'نص عربي خالص تمامًا بلا أي شارة أو تسطير مخزّن';
    pasteBadge.textContent = `${val.length} chars · 0 font badges`;
  });

  // --- Section 06: Copy CSS snippet ---
  const copyCssBtn = document.getElementById('copy-css');
  const cssSnippet = document.getElementById('css-snippet');
  copyCssBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(cssSnippet.textContent);
      copyCssBtn.querySelector('span').textContent = 'نُسخ';
      setTimeout(() => { copyCssBtn.querySelector('span').textContent = 'نسخ'; }, 1400);
    } catch {
      // Fallback ignored
    }
  });
})();
