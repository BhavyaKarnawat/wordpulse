/**
 * WordPulse — word-by-word lyric stage.
 *
 * Each visible word is a persistent, keyed element. On every word change we
 * compute a layout for the current style and let CSS transitions glide the
 * words to their new slots, so the stack moves instead of being redrawn.
 */
(function () {
  'use strict';

  // ---------- State ----------
  let lyrics = null;
  let track = null;
  let styleChanged = false;
  let style = 'SHIP';
  let mode = 'FULLSCREEN_AMBIENT';
  let alwaysOnTop = false;
  let demoMode = false;
  let basePos = 0;
  let canSeek = false;
  let baseTime = performance.now();
  let playing = false;
  let playbackRate = 1;
  let duration = 0;
  let offsetMs = 0;
  let stateVersion = -1;
  let syncing = false;
  let layoutKey = '';
  let standalone = false;
  const embeddedPreview = window.parent !== window && new URLSearchParams(location.search).has('style-preview');
  const mirrorIndex = Number(/^#mirror:(\d+)$/.exec(location.hash)?.[1]) || 0;
  const mirror = mirrorIndex > 0;
  let syncingSettings = false, reportedStyle = '';
  let pendingPreviewStyle = '';
  let hideTimer = null;
  let unit = 100;
  let stageWidth = innerWidth, stageHeight = innerHeight, stageTop = 0;
  let currentTrackId = '';
  let lastPos = 0;
  let snapLyrics = false;
  const clockPosition = (at = performance.now()) =>
    basePos + (playing ? (at - baseTime) * playbackRate / 1000 : 0);

  const body = document.getElementById('appBody');
  const stage = document.getElementById('stage');
  const stack = document.getElementById('stack');
  const drift = document.getElementById('drift');
  const trackTitle = document.getElementById('trackTitle');
  const trackArtist = document.getElementById('trackArtist');
  const albumArt = document.getElementById('albumArt');
  const progressFill = document.getElementById('progressFill');
  const progressBarWrap = document.getElementById('progressBarWrap');
  const segs = document.querySelectorAll('.seg');            // (older builds had one button per style)
  const styleSelect = document.getElementById('styleSelect');
  const fsArt = document.getElementById('fsArt');
  const pArt = document.getElementById('pArt');
  const playerLayoutButton = document.getElementById('pLyrics');
  const btnPin = document.getElementById('btnPinToggle');
  const btnMode = document.getElementById('btnModeToggle');
  const btnDemo = document.getElementById('btnDemoToggle');
  const demoBadge = document.getElementById('demoBadge');

  const { moodColor, hueShift, chorusLines, buildPreviewLyrics } = window.WVUtil;   // util.js
  const api = () => !embeddedPreview && ((window.pywebview && window.pywebview.api) || null);
  const call = (name, ...args) => { const a = api(); if (a && a[name]) a[name](...args).catch(() => {}); };

  // ---------- Sizing ----------
  const measureCtx = document.createElement('canvas').getContext('2d');
  const DEFAULT_FONT_FAMILY = '"Segoe UI Variable Display", "Segoe UI", sans-serif';
  let FONT_FAMILY = DEFAULT_FONT_FAMILY;
  const widthCache = new Map();
  let cfg = {};                       // saved settings + live state from Python
  const caps = t => (cfg.uppercase ? String(t).toUpperCase() : t);
  function emWidth(text) {
    text = caps(text);
    let w = widthCache.get(text);
    if (w === undefined) {
      measureCtx.font = `900 100px ${FONT_FAMILY}`;
      w = measureCtx.measureText(text).width / 100;
      widthCache.set(text, w);
    }
    return Math.max(w, 0.6);
  }

  const lyricViewport = document.getElementById('lyricViewport');
  let workInsets = null;
  let workChecked = -Infinity;
  let sceneFit = { x: 0, y: 0, scale: 1 };
  let sceneDirty = true;
  function computeUnit() {
    const floating = mode === 'DESKTOP_OVERLAY';
    const insets = !floating && !embeddedPreview && workInsets;
    ['top', 'right', 'bottom', 'left'].forEach((edge, index) =>
      stage.style.setProperty('--work-' + edge, (insets ? 100 * insets[index] : 0) + '%'));
    sceneDirty = true;
    stageWidth = stage.clientWidth;
    stageHeight = stage.clientHeight;
    stageTop = stage.offsetTop;
    unit = Math.min(stageWidth * (floating ? 0.13 : 0.105), stageHeight * (floating ? 0.22 : 0.16)) * (cfg.font_scale || 1);
    const root = document.documentElement.style;
    const [ax] = anchor();
    root.setProperty('--u', unit + 'px');
    root.setProperty('--ox', ((ax - 0.5) * stageWidth) + 'px');
    layoutKey = '';
  }
  addEventListener('resize', computeUnit);
  // Monitor changes can leave the CSS viewport unchanged.
  function watchDensity() {
    matchMedia(`(resolution: ${devicePixelRatio}dppx)`).addEventListener('change', () => {
      snapLyrics = true;
      computeUnit();
      watchDensity();
    }, { once: true });
  }
  watchDensity();

  // ---------- Style / mode ----------
  const STYLE_CLASS = {
    SHIP: 'style-ship', FISHEYE: 'style-fisheye', FISHEYE_VISUAL: 'style-fisheye-visual', VISUAL: 'style-visual',
    POP: 'style-pop', STAMP: 'style-stamp', LINE: 'style-line', ORBIT: 'style-orbit',
    INKBLOT: 'style-inkblot', SQUEEZE: 'style-squeeze', REMOLD: 'style-remold',
    CONSTELLATION: 'style-constellation', BRANCHES: 'style-branches', WEB: 'style-web',
    CODE: 'style-code', CODE_VISUAL: 'style-code style-code-visual',
    PRISM: 'style-prism', MARQUEE: 'style-marquee', CUE: 'style-cue', JOURNAL: 'style-journal',
    DEPARTURE: 'style-departure', RECEIPT: 'style-receipt', WAVEFORM: 'style-waveform',
    DISPATCH: 'style-dispatch', LYRIC_ALERTS: 'style-lyric-alerts', BARREL: 'style-barrel', FOCUS_CARD: 'style-focus-card',
  };

  function setStyle(s, notify = true) {
    if (!STYLE_CLASS[s]) s = 'SHIP';
    if (style !== s) styleChanged = true;
    style = s;
    // a style may use more than one class (Code Visual = the Code look + icons)
    Object.values(STYLE_CLASS).forEach(c => body.classList.remove(...c.split(' ')));
    body.classList.add(...STYLE_CLASS[s].split(' '));
    segs.forEach(b => b.classList.toggle('active', b.dataset.style === s));
    if (styleSelect && styleSelect.value !== s) styleSelect.value = s;
    layoutKey = '';
    if (notify) call('set_display_style', s);
    if (!syncingSettings) reportStyle();
  }

  function reportStyle() {
    const a = api();
    if (mirror || embeddedPreview || !a?.report_active_style) return;
    const key = JSON.stringify([currentTrackId, style]);
    if (key === reportedStyle) return;
    reportedStyle = key;
    a.report_active_style(currentTrackId, style).then(ok => {
      if (!ok && reportedStyle === key) reportedStyle = '';
    }).catch(() => {
      if (reportedStyle === key) reportedStyle = '';
    });
  }

  const MODES = ['DESKTOP_WALLPAPER', 'FULLSCREEN_AMBIENT', 'DESKTOP_OVERLAY'];
  let wallVideo = document.getElementById('wallVideo');
  let pendingWallVideo = null;
  let wallpaperFallback = '';
  let wallpaperKey = null;
  const usesWallpaper = () => mode === 'DESKTOP_WALLPAPER'
    || (mode === 'FULLSCREEN_AMBIENT' && cfg.fullscreen_bg === 'wallpaper');

  function syncWallpaperPlayback() {
    const canPlay = usesWallpaper() && !cfg.hidden && !document.hidden
      && !reduceMotion() && !(cfg.battery_saver && cfg.on_battery);
    for (const video of [wallVideo, pendingWallVideo]) {
      if (!video?.hasAttribute('src')) continue;
      if (canPlay) video.play().catch(() => {});
      else video.pause();
    }
  }

  function clearWallpaperVideo(video = wallVideo) {
    if (!video.hasAttribute('src')) return;
    video.pause();
    video.removeAttribute('src');
    video.load();
  }

  function cancelPendingWallpaperVideo() {
    const pending = pendingWallVideo;
    pendingWallVideo = null;
    if (pending) {
      clearWallpaperVideo(pending);
      pending.remove();
    }
  }

  function stageWallpaperVideo(url) {
    if (wallVideo.src === url) {
      syncWallpaperPlayback();
      return;
    }
    const next = document.createElement('video');
    next.className = 'wall-video-staging';
    next.muted = next.loop = next.playsInline = true;
    next.preload = 'auto';
    pendingWallVideo = next;
    next.addEventListener('loadeddata', () => {
      if (pendingWallVideo !== next) return;
      pendingWallVideo = null;
      const previous = wallVideo;
      wallVideo = next;
      next.classList.remove('wall-video-staging');
      previous.remove();
      next.id = 'wallVideo';
      clearWallpaperVideo(previous);
      syncWallpaperPlayback();
    }, {once: true});
    next.addEventListener('error', () => {
      if (pendingWallVideo !== next && wallVideo !== next) return;
      rootWallpaper(wallpaperFallback);
      if (pendingWallVideo === next) cancelPendingWallpaperVideo();
      clearWallpaperVideo();
    });
    wallVideo.parentElement.append(next);
    next.src = url;
    syncWallpaperPlayback();
  }

  async function loadWallpaper() {
    const a = api();
    if (!a || !usesWallpaper()) {
      wallpaperKey = null;
      cancelPendingWallpaperVideo();
      clearWallpaperVideo();
      return;
    }
    const source = cfg.wallpaper_folder || cfg.wallpaper_media || '';
    const key = JSON.stringify([source, cfg.wallpaper_interval_s, cfg.wallpaper_rev || 0, cfg.monitor]);
    if (key === wallpaperKey) {
      syncWallpaperPlayback();
      return;
    }
    wallpaperKey = key;
    cancelPendingWallpaperVideo();
    try {
      const local = source ? await a.get_wallpaper_media() : {};
      if (key !== wallpaperKey) return;
      const revision = cfg.wallpaper_media_rev || 0;
      const localUrl = local.url && (revision ? `${local.url}?revision=${revision}` : local.url);
      if (local.kind === 'image') {
        const image = new Image();
        image.src = localUrl;
        const ready = await image.decode().then(() => true, () => false);
        if (key !== wallpaperKey) return;
        if (ready) {
          rootWallpaper(localUrl);
          clearWallpaperVideo();
          return;
        }
      }
      const url = await a.get_wallpaper(mirrorIndex);
      if (key !== wallpaperKey) return;
      wallpaperFallback = url;
      if (local.kind === 'video') stageWallpaperVideo(localUrl);
      else {
        rootWallpaper(url);
        clearWallpaperVideo();
      }
    } catch (_) {
      if (key === wallpaperKey) wallpaperKey = null;
    }
  }

  function rootWallpaper(url) {
    const root = document.documentElement.style;
    if (url) root.setProperty('--wall', `url("${url}")`);
    else root.removeProperty('--wall');
  }

  document.addEventListener('visibilitychange', syncWallpaperPlayback);

  function setMode(m, notify = true) {
    if (!MODES.includes(m)) m = 'DESKTOP_WALLPAPER';
    mode = m;
    body.classList.toggle('mode-wallpaper', m === 'DESKTOP_WALLPAPER');
    body.classList.toggle('mode-fullscreen', m === 'FULLSCREEN_AMBIENT');
    body.classList.toggle('mode-floating', m === 'DESKTOP_OVERLAY');
    loadWallpaper();
    computeUnit();
    if (notify) call('set_display_mode', m);
  }

  function setPin(on, notify = true) {
    alwaysOnTop = on;
    btnPin.classList.toggle('active', on);
    if (notify) call('toggle_always_on_top', on);
  }

  function setDemo(on) {
    demoMode = on;
    demoBadge.textContent = on ? 'DEMO' : 'LIVE';
    demoBadge.classList.toggle('demo-active', on);
  }

  function revealChrome() {
    if (cfg.screensaver || cfg.overlay_passive) return;
    body.classList.add('controls-revealed');
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => body.classList.remove('controls-revealed'), 2600);
  }
  addEventListener('mousemove', revealChrome);
  document.addEventListener('mouseleave', () => body.classList.remove('controls-revealed'));

  // ---------- Palette ----------
  let lastPalette = null;
  function applyPalette(p) {
    if (p) lastPalette = p;
    const root = document.documentElement.style;
    if (cfg.auto_theme === false) {
      root.setProperty('--hl', cfg.highlight_color);
      root.setProperty('--lyric', cfg.lyric_color);
      root.setProperty('--secondary', cfg.secondary_color);
    } else {
      root.removeProperty('--lyric');
      root.removeProperty('--secondary');
      const base = (lastPalette && lastPalette.highlight) || '#ff2d6f';
      const tuned = activeMood() ? moodColor(base, activeMood()) : base;
      root.setProperty('--hl', variant && variant.hue ? hueShift(tuned, variant.hue) : tuned);
    }
  }

  // ---------- Mood ----------
  function activeMood() {
    return cfg.auto_mood === 'full' && cfg.mood ? cfg.mood : '';
  }
  const BEAT_GAIN = { NEON: 1, HEAVY: 1, BRIGHT: 0.8, SMOOTH: 0.35, SOFT: 0 };
  const beat = { period: 0, last: 0, conf: 0, dropAt: 0, lastDropSeen: null };
  function applyBeat(b) {
    if (!b || !b.bpm || !b.period || b.beat_age == null) { beat.period = 0; return; }
    const now = performance.now();
    const fresh = now - b.beat_age * 1000;
    const per = b.period * 1000;
    if (beat.period && Math.abs(per - beat.period) < 15) {
      // keep our clock unless it has drifted; snap the phase gently
      const predicted = beat.last + Math.round((fresh - beat.last) / per) * per;
      const err = fresh - predicted;
      beat.last = predicted + err * 0.3;
    } else {
      beat.last = fresh;
    }
    beat.period = per;
    beat.conf = b.confidence || 0;
    if (b.drop_age != null && b.drop_age < 0.6 && beat.lastDropSeen !== Math.round(now / 1000 - b.drop_age)) {
      beat.lastDropSeen = Math.round(now / 1000 - b.drop_age);
      triggerDrop();
    }
  }
  let dropTimer = 0;
  function triggerDrop() {
    const m = activeMood() || 'BRIGHT';
    if (cfg.auto_mood === 'off' || reduceMotion() || !(m === 'NEON' || m === 'HEAVY')) return;
    body.classList.remove('drop'); void body.offsetWidth; body.classList.add('drop');
    clearTimeout(dropTimer); dropTimer = setTimeout(() => body.classList.remove('drop'), 520);
  }
  let lastBeatVar = -1;
  function beatFrame(now) {
    let v = 0;
    if (beat.period && cfg.auto_mood && cfg.auto_mood !== 'off' && beat.conf >= 0.2 && !reduceMotion()) {
      const since = ((now - beat.last) % beat.period + beat.period) % beat.period;
      const gain = (BEAT_GAIN[activeMood() || 'BRIGHT'] ?? 0.8) * (cfg.beat_strength ?? 1);
      v = Math.exp(-since / 110) * gain;              // sharp attack on the beat, ~0.1 s decay
    }
    if (Math.abs(v - lastBeatVar) > 0.01 || (v === 0 && lastBeatVar !== 0)) {
      lastBeatVar = v;
      stack.style.setProperty('--beat', v.toFixed(3));
    }
  }

  // ---------- Settings from Python ----------
  const POSITIONS = {
    center: [0.5, 0.5], top: [0.5, 0.24], bottom: [0.5, 0.76],
    'top-left': [0.3, 0.24], 'top-right': [0.7, 0.24], 'bottom-left': [0.3, 0.76], 'bottom-right': [0.7, 0.76],
  };
  function anchor() {
    const position = cfg.position === 'custom' ? [cfg.custom_x ?? 0.5, cfg.custom_y ?? 0.5]
      : POSITIONS[cfg.position] || POSITIONS.center;
    return position.map(value => Math.max(0.08, Math.min(0.92, value)));
  }
  function reduceMotion() {
    return cfg.reduce_motion === 'on' || (cfg.reduce_motion !== 'off' && !!cfg.system_reduce_motion);
  }
  let baseStyle = 'SHIP';
  function applySettings(s, trackId = currentTrackId) {
    const prev = cfg;
    cfg = s;
    if (String(s.favorite_styles || []) !== String(prev.favorite_styles || [])) populateStyleSelect(s.favorite_styles);
    const root = document.documentElement.style;
    if (s.font_family !== prev.font_family) {
      FONT_FAMILY = s.font_family ? `${CSS.escape(s.font_family)}, ${DEFAULT_FONT_FAMILY}` : DEFAULT_FONT_FAMILY;
      if (s.font_family) root.setProperty('--font', FONT_FAMILY);
      else root.removeProperty('--font');
      widthCache.clear(); rawCache.clear();
    }
    if (s.uppercase !== prev.uppercase) { widthCache.clear(); rawCache.clear(); }
    body.classList.toggle('upper', !!s.uppercase);
    body.classList.toggle('no-border', s.font_border === false);
    body.dataset.slab = s.slab_shape || 'sharp';
    root.setProperty('--wall-dim', s.wall_dim ?? 0.35);
    body.classList.toggle('wall-blur', !!s.wall_blur);
    body.classList.toggle('album-bg', !!s.album_background);
    body.dataset.fsbg = s.fullscreen_bg || 'black';
    setLayout(s.fullscreen_layout || 'lyrics');
    applyArt();
    loadWallpaper();
    root.setProperty('--motion', s.motion ?? 1);
    body.classList.toggle('reduce-motion', reduceMotion());
    body.classList.toggle('screensaver', !!s.screensaver);
    body.classList.toggle('overlay-passive', !!s.overlay_passive);
    body.classList.toggle('lowpower', !!(s.battery_saver && s.on_battery));
    body.classList.toggle('lyrics-hidden', !!s.hidden);
    const manualOffset = (s.timing_offset_ms || 0) + (s.song_offset_ms || 0);
    const hasManualOffset = s.timing_offset_ms || s.song_offset_ms;
    const nextOffset = hasManualOffset || !s.experimental_audio_alignment ? manualOffset : s.auto_lyric_offset_ms || 0;
    if (nextOffset !== offsetMs) snapLyrics = true;
    offsetMs = nextOffset;
    baseStyle = s.display_style || baseStyle;
    const mood = activeMood();
    body.dataset.mood = mood ? mood.toLowerCase() : '';
    const moodStyle = !mirror && mood && (s.shuffle || 'off') === 'off' && s.mood_styles ? moodStyleFor(mood, trackId) : '';
    if (moodStyle && STYLE_CLASS[moodStyle]) {
      if (style !== moodStyle) setStyle(moodStyle, false);
    } else if ((s.shuffle || 'off') === 'off' || s.display_style !== prev.display_style || s.shuffle !== prev.shuffle
               || (prev.mood && !mood)) {
      setStyle(baseStyle, false);
    }
    applyPalette();
    computeUnit();
  }

  // ---------- Variety: per-song randomness so a session doesn't repeat itself ----------
  let variant = null;
  const recentStyles = [];
  let moodPick = { key: '', style: '', chorus: '' };
  let chorus = new Set();
  const rnd = (a, b) => a + Math.random() * (b - a);
  const pick = arr => arr[Math.floor(Math.random() * arr.length)];

  function makeVariant() {
    const level = cfg.variety || 'subtle';
    if (level === 'off') return { level, tilt: 0, hue: 0, weight: 800, spacing: 0, motion: 1, enter: [0, 1], dir: 1, drift: 0, scatter: 1 };
    const lively = level === 'lively';
    return {
      level,
      tilt: rnd(-1, 1) * (lively ? 3.5 : 1.8),                       // slab tilt, degrees
      hue: rnd(-1, 1) * (lively ? 22 : 10),                          // colour shift, degrees of hue
      weight: pick(lively ? [700, 800, 900] : [800, 800, 900]),
      spacing: rnd(-0.015, lively ? 0.02 : 0.01),                    // extra letter spacing, em
      motion: rnd(lively ? 0.75 : 0.88, lively ? 1.3 : 1.12),         // how far / fast words travel
      enter: lively ? pick([[0, 1], [0, -1], [1, 0], [-1, 0]]) : pick([[0, 1], [0, 1], [0, -1]]),
      dir: Math.random() < 0.5 ? 1 : -1,                             // Orbit turn / Squeeze push direction
      drift: Math.floor(Math.random() * 3),                          // which Ship drift path
      scatter: rnd(0.7, lively ? 1.5 : 1.15),                        // how wildly Stamp scatters
    };
  }
  function applyVariant() {
    const st = body.style;
    st.setProperty('--v-tilt', (variant ? variant.tilt : 0).toFixed(2) + 'deg');
    st.setProperty('--v-weight', variant ? variant.weight : 800);
    st.setProperty('--v-spacing', (variant ? variant.spacing : 0).toFixed(3) + 'em');
    body.dataset.drift = variant ? variant.drift : 0;
    applyPalette();
  }
  function poolFor(mood) {
    const p = (cfg.mood_styles || {})[mood];
    return (Array.isArray(p) ? p : [p]).filter(x => STYLE_CLASS[x]);
  }
  // one style per song (and mood) from the mood's pool, avoiding the last few used
  function moodStyleFor(mood, trackId = currentTrackId) {
    const pool = poolFor(mood);
    const key = JSON.stringify([trackId, mood, cfg.variety, pool]);
    if (moodPick.key !== key) {
      let first = '';
      if (pool.length && (cfg.variety || 'subtle') === 'off') first = pool[0];
      else if (pool.length) {
        const fresh = pool.filter(x => !recentStyles.includes(x));
        first = pick(fresh.length ? fresh : pool);
      }
      const others = pool.filter(x => x !== first);
      const freshOthers = others.filter(x => !recentStyles.includes(x));
      moodPick = { key, style: first, chorus: freshOthers.length ? pick(freshOthers) : others.length ? pick(others) : first };
      if (first) {
        recentStyles.push(first);
        while (recentStyles.length > Math.min(3, Math.max(1, pool.length - 1))) recentStyles.shift();
      }
    }
    return moodPick.style;
  }
  // Lively: the chorus gets its own style from the pool so verse and chorus feel different
  function chorusSwitch(loc) {
    if (mirror || (cfg.variety || 'subtle') !== 'lively' || !activeMood() || (cfg.shuffle || 'off') !== 'off' || loc.kind !== 'word') return;
    moodStyleFor(activeMood());
    const want = chorus.has(loc.li) ? moodPick.chorus : moodPick.style;
    if (want && STYLE_CLASS[want] && want !== style) setStyle(want, false);
  }

  // ---------- Fullscreen views: lyrics / player card / cover filling the screen ----------
  let layout = 'lyrics';
  function setLayout(next, animate) {
    if (next === layout) return;
    const from = layout;
    layout = next;
    // the card's cover grows to fill the screen when you go from the player to the album-art view
    if (animate && (from === 'player' || from === 'split') && next === 'art' && fsArt.hasAttribute('src')
        && body.classList.contains('mode-fullscreen') && !reduceMotion()) {
      const r = pArt.getBoundingClientRect();
      fsArt.style.transition = 'none';
      Object.assign(fsArt.style, { left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px', borderRadius: '18px' });
      void fsArt.offsetWidth;
      fsArt.style.transition = '';
      requestAnimationFrame(() => {
        if (layout === 'art') {
          Object.assign(fsArt.style, { left: '0px', top: '0px', width: '100vw', height: '100vh', borderRadius: '0px' });
        }
      });
    } else {
      Object.assign(fsArt.style, { left: '', top: '', width: '', height: '', borderRadius: '' });
    }
    body.dataset.layout = next;
    playerLayoutButton.textContent = next === 'split' ? 'Player only' : 'Show lyrics';
    computeUnit();
  }
  function cycleLayout() {
    const order = ['lyrics', 'player', 'split', 'art'];
    const next = order[(order.indexOf(layout) + 1) % order.length];
    setLayout(next, true);
    call('set_setting', 'fullscreen_layout', next);
  }
  function applyArt() {
    const sharp = cfg.art_hd || '';
    const thumb = track && track.thumbnail_base64 && track.thumbnail_base64.length > 20 ? track.thumbnail_base64 : '';
    const src = sharp || thumb;
    for (const img of [fsArt, pArt]) {
      if (src && img.dataset.src !== src) { img.dataset.src = src; img.src = src; }
      if (!src) { img.removeAttribute('src'); img.dataset.src = ''; }
    }
    body.classList.toggle('art-soft', !sharp);    // only a small thumbnail: soften it when it's full screen
  }
  function playbackCommand(command) {
    if (command === 'toggle_playback' && standalone) {
      basePos = clockPosition();
      baseTime = performance.now();
      playing = !playing;
      body.classList.toggle('is-playing', playing);
    }
    call(command);
  }
  document.querySelectorAll('[data-cmd]').forEach(b => b.addEventListener('click', () => playbackCommand(b.dataset.cmd)));
  playerLayoutButton.addEventListener('click', () => {
    const next = layout === 'split' ? 'player' : 'split';
    setLayout(next, true);
    call('set_setting', 'fullscreen_layout', next);
  });
  document.getElementById('btnLayout').addEventListener('click', cycleLayout);
  document.getElementById('btnSettings').addEventListener('click', () => call('open_settings'));
  function populateStyleSelect(favorites = []) {
    const pinned = [...new Set(favorites.filter(id => Object.hasOwn(STYLE_CLASS, id)))];
    const remaining = Object.keys(STYLE_CLASS).filter(id => !pinned.includes(id));
    function option(id) {
      const el = document.createElement('option');
      el.value = id;
      el.textContent = id.toLowerCase().split('_').map(word => word[0].toUpperCase() + word.slice(1)).join(' ');
      return el;
    }
    function group(label, styles) {
      const el = document.createElement('optgroup');
      el.label = label;
      el.append(...styles.map(option));
      return el;
    }
    if (pinned.length) {
      const groups = [group('Favorites', pinned)];
      if (remaining.length) groups.push(group('Other styles', remaining));
      styleSelect.replaceChildren(...groups);
    } else {
      styleSelect.replaceChildren(...remaining.map(option));
    }
    styleSelect.value = style;
  }

  if (styleSelect) {
    populateStyleSelect();
    styleSelect.addEventListener('change', () => setStyle(styleSelect.value));
  }

  // ---------- Shuffle ----------
  let lastShuffleLine = -1;
  function pickShuffle() {
    if (mirror) return;
    const pool = (cfg.shuffle_pool && cfg.shuffle_pool.length ? cfg.shuffle_pool : Object.keys(STYLE_CLASS))
      .filter(x => STYLE_CLASS[x]);
    const choices = pool.length > 1 ? pool.filter(x => x !== style) : pool;
    setStyle(choices[Math.floor(Math.random() * choices.length)], false);
  }

  // ---------- Status messages (finding lyrics / none found) ----------
  let statusUntil = 0;

  // ---------- Track ----------
  function applyTrack(t) {
    track = t;
    trackTitle.textContent = t.display_title || t.title || 'Waiting for music';
    trackArtist.textContent = t.display_artist || t.artist || '';
    document.getElementById('pTitle').textContent = trackTitle.textContent;
    document.getElementById('pTitle').title = trackTitle.textContent;
    document.getElementById('pArtist').textContent = trackArtist.textContent;
    document.getElementById('pArtist').title = trackArtist.textContent;
    if (t.thumbnail_base64 && t.thumbnail_base64.length > 20) albumArt.src = t.thumbnail_base64;
    else albumArt.removeAttribute('src');
    duration = t.duration || 0;
    const id = t.track_id || (t.artist + ' - ' + t.title);
    if (t.thumbnail_base64 && t.thumbnail_base64.length > 20) document.documentElement.style.setProperty('--art', `url("${t.thumbnail_base64}")`);
    else document.documentElement.style.removeProperty('--art');
    applyArt();
    if (id !== currentTrackId) {          // new song: take its position as-is
      currentTrackId = id;
      statusUntil = performance.now() + 6000;
      variant = makeVariant();
      applyVariant();
      if (cfg.shuffle === 'song') pickShuffle();
      playing = t.status === 'PLAYING';
      playbackRate = t.playback_rate || 1;
      basePos = t.position || 0;
      baseTime = performance.now();
      lastShuffleLine = -1;
      snapLyrics = true;
    }
  }

  // Blend a reported position into our own clock. Small drift is eased in over
  // several polls; only real jumps (seek, pause, buffering) snap.
  function correctClock(reported, isPlaying, rate = playbackRate) {
    const now = performance.now();
    const predicted = clockPosition(now);
    const drift = reported - predicted;
    const jumped = Math.abs(drift) > (isPlaying || playing ? 0.35 : 0.02);
    if (!isPlaying || !playing || rate !== playbackRate || jumped) {
      basePos = reported;
      if (jumped) snapLyrics = true;
    } else {
      basePos = predicted + drift * 0.35;
    }
    baseTime = now;
    playing = isPlaying;
    playbackRate = rate;
  }

  // ---------- Backend sync ----------
  async function syncFullState() {
    const a = api();
    if (!a) return;
    syncingSettings = true;
    try {
      const st = await a.get_state();
      workChecked = -Infinity;
      if (!st) return;
      stateVersion = st.version;
      const s = st.settings || {};
      if (s.display_mode) setMode(s.display_mode, false);
      if (typeof s.always_on_top === 'boolean') setPin(s.always_on_top, false);
      if (typeof s.mock_mode === 'boolean') setDemo(s.mock_mode);
      applySettings(s, st.track?.track_id || currentTrackId);
      if (st.track && st.track.title) applyTrack(st.track);
      if (st.palette) applyPalette(st.palette);
      lyrics = st.lyrics || null;
      chorus = lyrics && lyrics.lines ? chorusLines(lyrics.lines) : new Set();
      // if most of the song repeats there's no verse/chorus contrast to show
      if (lyrics && lyrics.lines && chorus.size > lyrics.lines.length * 0.6) chorus = new Set();
      if (cfg.variety && (!variant || variant.level !== cfg.variety)) { variant = makeVariant(); applyVariant(); }
      layoutKey = '';
    } catch (e) {
      console.warn('get_state failed', e);
    } finally {
      syncingSettings = false;
      reportStyle();
    }
  }

  async function pollPlayback() {
    const a = api();
    if (syncing || !a) return;
    syncing = true;
    try {
      const requestTime = performance.now();
      const pb = await a.get_playback();
      const received = performance.now();
      if (pb) {
        if (pb.version !== stateVersion) await syncFullState();
        if (pb.version !== stateVersion || pb.track_id !== currentTrackId) return;
        if (mirror && Object.hasOwn(STYLE_CLASS, pb.active_style) && pb.active_style !== style) {
          setStyle(pb.active_style, false);
        }
        reportStyle();
        canSeek = Boolean(pb.can_seek && duration);
        progressBarWrap.setAttribute('aria-disabled', !canSeek);
        progressBarWrap.tabIndex = canSeek ? 0 : -1;
        const rate = pb.playback_rate || 1;
        const running = pb.status === 'PLAYING';
        const transport = running ? (performance.now() - received + Math.min(60, (received - requestTime) / 2)) * rate / 1000 : 0;
        correctClock(pb.position + transport, running, rate);
        body.classList.toggle('is-playing', pb.status === 'PLAYING');
        applyBeat(pb.status === 'PLAYING' ? pb.beat : null);
      }
      if (a.get_lyric_work_area && received - workChecked >= 5000) {
        workChecked = received;
        const insets = await a.get_lyric_work_area(mirrorIndex);
        if (JSON.stringify(insets) !== JSON.stringify(workInsets)) {
          workInsets = insets;
          computeUnit();
        }
      }
    } catch (_) { /* transient during track changes */ }
    finally { syncing = false; }
  }

  addEventListener('pywebviewready', async () => {
    if (embeddedPreview) return;
    standalone = false;
    await syncFullState();
    // Keep a paused, visible stage responsive when playback resumes.
    (function loop() { pollPlayback().finally(() => setTimeout(loop, cfg.hidden ? 600 : playing ? 150 : 250)); })();
  });

  // ---------- Timeline lookup ----------
  function locate(pos) {
    const lines = lyrics && lyrics.lines;
    const src = lyrics && lyrics.source;
    if (src === 'Loading') return { kind: 'status', text: 'Finding lyrics…' };
    if (src === 'None') return performance.now() < statusUntil ? { kind: 'status', text: 'No lyrics found' } : { kind: 'none' };
    if (src === 'Offline') return performance.now() < statusUntil ? { kind: 'status', text: 'Offline \u2014 lyrics will appear when you\u2019re back online' } : { kind: 'none' };
    if (!lines || !lines.length) return { kind: 'none' };
    if (lyrics && lyrics.is_synced === false && lyrics.has_word_sync === false && lines.every(l => !l.start_time)) {
      return performance.now() < statusUntil ? { kind: 'status', text: 'These lyrics have no timing yet' } : { kind: 'none' };
    }

    if (pos < lines[0].start_time) {
      return { kind: 'gap', next: lines[0], nextIdx: 0, until: lines[0].start_time - pos };
    }
    let li = lines.length - 1;
    for (let i = 0; i < lines.length; i++) {
      const nextStart = i + 1 < lines.length ? lines[i + 1].start_time : Infinity;
      if (pos >= lines[i].start_time && pos < nextStart) { li = i; break; }
    }
    const line = lines[li];
    const words = line.words && line.words.length ? line.words : [{ text: line.text, start_time: line.start_time, end_time: line.end_time }];
    const next = lines[li + 1];

    // Use the last sung word's end; line estimates can extend into instrumental silence.
    if (pos < words[0].start_time) {
      return { kind: 'gap', next: line, nextIdx: li, until: words[0].start_time - pos };
    }
    const lastWord = words.at(-1);
    const lineEnd = lastWord.end_time > lastWord.start_time ? lastWord.end_time : line.end_time;
    if (lineEnd > 0 && pos >= lineEnd + 1.2) {
      if (!next) return {kind: 'outro'};
      if (next.start_time - lineEnd > 2.1) {
        return { kind: 'gap', next, nextIdx: li + 1, until: next.start_time - pos };
      }
    }

    let wi = 0;
    for (let w = 0; w < words.length; w++) { if (pos >= words[w].start_time) wi = w; else break; }
    const wEnd = wi + 1 < words.length ? words[wi + 1].start_time : (words[wi].end_time || words[wi].start_time + 0.6);
    const span = Math.max(0.05, wEnd - words[wi].start_time);
    const prog = Math.min(1, Math.max(0, (pos - words[wi].start_time) / span));
    return { kind: 'word', li, words, wi, prog, span, next };
  }

  // ---------- Layout per style ----------
  // Each slot: { key, text, icon, role: past|active|ghost, s, x, y, z, r, o, italic }
  // Styles keep the words near the chosen position, but let them flow and pan naturally:
  // the block of words is what gets centred (loosely), not each sung word.

  function slot(li, wi, w, role, extra) {
    return Object.assign({ key: li + ':' + wi, text: w.text, icon: w.icon || '', role, s: 1, x: 0, y: 0, r: 0, o: 1, italic: false }, extra);
  }

  // Visible area in stack coordinates (0 = screen centre): above the taskbar on the
  // desktop, and inside the lens box for the fisheye styles (the filter clips outside it).
  function safeArea() {
    const H = stageHeight;
    let top = -H / 2, bottom = H / 2;
    if (style === 'FISHEYE' || style === 'FISHEYE_VISUAL') {
      top = Math.max(top, -H * 0.42);
      bottom = Math.min(bottom, H * 0.42);
    }
    // Ship's 3D drift tilts the wall, so its outer rows need extra headroom
    const margin = H * (style === 'SHIP' ? 0.09 : 0.045);
    top += margin; bottom -= margin;
    const [, ay] = anchor();
    const want = -H / 2 + ay * H;                       // where the chosen position puts the sung word
    const pad = Math.min(unit * 0.6, Math.max(0, bottom - top) / 2);
    const centre = Math.max(top + pad, Math.min(bottom - pad, want));
    return { top, bottom, centre: (top < bottom) ? centre : (top + bottom) / 2 };
  }

  const rowH = s => unit * s;   // visual row height incl. slab

  // Vertical stack around the sung word: rows above grow upward, rows below grow
  // downward. If a side doesn't fit it shrinks; the sung word never moves.
  function stackAroundActive(slots, gap, loose = 0.8) {
    const area = safeArea();
    const ai = slots.findIndex(s => s.role === 'active');
    if (ai < 0) return slots;
    const a = slots[ai];
    const maxActive = area.bottom - area.top;
    if (rowH(a.s) > maxActive) a.s = maxActive / unit;
    a.y = wordCentre(area, rowH(a.s));

    const side = (list, dir) => {
      if (!list.length) return;
      const room = dir < 0 ? (a.y - rowH(a.s) / 2) - area.top : area.bottom - (a.y + rowH(a.s) / 2);
      const need = list.reduce((sum, s) => sum + rowH(s.s) * (1 + gap), 0);
      const k = Math.max(0, Math.min(1, room / need));
      let edge = a.y + dir * rowH(a.s) / 2;
      list.forEach(s => {
        s.s *= k;
        const h = rowH(s.s);
        edge += dir * h * gap;
        s.y = edge + dir * h / 2;
        edge += dir * h;
      });
    };
    side(slots.slice(0, ai).reverse(), -1);  // nearest first, going up
    side(slots.slice(ai + 1), 1);            // nearest first, going down
    // let the stack settle where it naturally balances: move the whole block toward centring the
    // block itself (by `loose`), so the sung word rides up and down with the wall instead of being nailed
    const minT = Math.min(...slots.map(q => q.y - rowH(q.s) / 2));
    const maxB = Math.max(...slots.map(q => q.y + rowH(q.s) / 2));
    let shift = (area.centre - (minT + maxB) / 2) * loose;
    shift = Math.max(area.top - minT, Math.min(area.bottom - maxB, shift));
    if (area.top - minT > area.bottom - maxB) shift = 0;      // doesn't fit either way: keep the sung word put
    slots.forEach(q => { q.y += shift; });
    return slots;
  }

  // 0..1 pseudo-random from an integer, stable per word
  const hash01 = n => { const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453; return x - Math.floor(x); };

  const ICON_STYLES = new Set(['VISUAL', 'FISHEYE_VISUAL', 'POP', 'STAMP']);
  const GHOST_REVEAL = { SHIP: 0.55, VISUAL: 0.55 };
  function maxWordWidth() {
    const [ax] = anchor();
    // a word is centred on the anchor, so it can be at most twice the distance to the nearer edge
    const room = 2 * Math.min(ax, 1 - ax) * stageWidth * 0.92;
    return Math.min(stageWidth * ((cfg.max_width_pct || 78) / 100), room, unit * 7.2);
  }

  function fitWord(w, limit) {
    const icon = w.icon && ICON_STYLES.has(style) ? 1.1 : 0;
    const lens = style === 'FISHEYE' || style === 'FISHEYE_VISUAL' ? 1.23 : 1;
    return Math.min(limit, maxWordWidth() / (unit * (emWidth(w.text) * lens + icon + 0.18)));
  }

  function wordCentre(area, height) {
    const pad = Math.min(height / 2, (area.bottom - area.top) / 2);
    return Math.max(area.top + pad, Math.min(area.bottom - pad, area.centre));
  }

  function phraseRows(words, scale, width) {
    const firstLetter = words.map(word => word.text).join(' ').match(/\p{Letter}/u)?.[0] || '';
    const rtl = /[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}\p{Script=Adlam}]/u.test(firstLetter);
    const space = unit * scale * 0.32;
    const cjk = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
    const rows = [];
    let row = { cells: [], width: 0 };
    words.forEach((word, index) => {
      const wpx = emWidth(word.text) * unit * scale;
      const gap = index > 0 && cjk.test(word.text) && cjk.test(words[index - 1].text) ? 0 : space;
      if (row.cells.length && row.width + gap + wpx > width) {
        rows.push(row);
        row = { cells: [], width: 0 };
      }
      const x = row.width + (row.cells.length ? gap : 0) + wpx / 2;
      row.cells.push({ index, x });
      row.width = x + wpx / 2;
    });
    if (row.cells.length) rows.push(row);
    if (rtl) rows.forEach(row => {
      row.rtl = true;
      row.cells.forEach(cell => { cell.x = row.width - cell.x; });
    });
    return rows;
  }

  function alignPhraseRow(row, x, width) {
    return x + (row.rtl ? width - row.width : 0);
  }

  function cuePhrase(line, width) {
    const words = line.words?.length ? line.words : [{text: line.text}];
    const longest = words.reduce((current, word) => Math.max(current, emWidth(word.text)), 0.6);
    const scale = Math.min(0.38, width / (unit * (longest + 0.18)));
    const lineHeight = unit * scale * 1.32;
    const rows = phraseRows(words, scale, width).slice(0, 2);
    return { words, scale, lineHeight, rows, height: rows.length * lineHeight };
  }

  function placeCue(cue, lineIndex, top) {
    return cue.rows.flatMap((row, i) => row.cells.map(cell =>
      slot(lineIndex, cell.index, cue.words[cell.index], 'ghost', {
        s: cue.scale, x: cell.x - row.width / 2, y: top + (i + 0.5) * cue.lineHeight, cue: true, o: 0.72,
      })));
  }

  function journalTime(line, index, left, y, gutter) {
    const seconds = Math.max(0, Math.floor(line.start_time || 0));
    const text = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    const s = Math.min(0.23, gutter / (unit * (emWidth(text) + 0.5)));
    return slot(index, 'time', {text}, 'past', {kind: 'journal-time', x: left + gutter / 2, y, s, o: 0.7});
  }

  function journalHistory(index, area, top, left, gutter, width) {
    const history = [];
    const gap = unit * 0.13;
    for (let i = index - 1; i >= Math.max(index - 2, 0); i--) {
      const line = lyrics.lines[i];
      const phrase = cuePhrase(line, width);
      const start = top - gap - phrase.height;
      if (start < area.top) break;
      history.push(journalTime(line, i, left, start + phrase.lineHeight / 2, gutter));
      phrase.rows.forEach((row, j) => {
        row.cells.forEach(({index, x}) => history.push(slot(i, index, phrase.words[index], 'past', {
          x: left + gutter + alignPhraseRow(row, x, width), y: start + (j + 0.5) * phrase.lineHeight, s: phrase.scale, o: 0.52,
        })));
      });
      top = start;
    }
    return history;
  }

  function layoutFor(loc) {
    const area = safeArea();
    if (layout === 'player' && body.classList.contains('mode-fullscreen')) return [];
    if (loc.kind === 'status') {
      return [{ key: 'status:' + loc.text, text: loc.text, icon: '', role: 'ghost',
        s: fitWord({text: loc.text}, 0.34), x: 0, y: area.centre, r: 0, o: 0.75 }];
    }
    if (loc.kind === 'none') {
      if (mode === 'DESKTOP_WALLPAPER') return []; // plain desktop until music plays
      const label = track && track.title ? track.title : 'Play something';
      return [{ key: 'idle:' + label, text: label, icon: '', role: 'ghost',
        s: fitWord({text: label}, 0.42), x: 0, y: area.centre, r: 0, o: 0.8 }];
    }
    if (loc.kind === 'gap') {
      if ((style === 'DISPATCH' || style === 'LYRIC_ALERTS') && loc.nextIdx > 0 && loc.until <= 1.4) {
        const li = loc.nextIdx - 1;
        const line = lyrics.lines[li];
        const words = line.words?.length ? line.words : [{ text: line.text }];
        return messageLayout({ li, words, wi: words.length - 1, next: loc.next }, area, style === 'LYRIC_ALERTS', true);
      }
      if (loc.until > 1.4 || !loc.next || ['DISPATCH', 'LYRIC_ALERTS', 'BARREL', 'DEPARTURE', 'RECEIPT', 'WAVEFORM'].includes(style)) return [];
      if (style === 'CUE') {
        const cue = cuePhrase(loc.next, maxWordWidth());
        return placeCue(cue, loc.nextIdx, wordCentre(area, cue.height) - cue.height / 2);
      }
      const w = (loc.next.words && loc.next.words[0]) || { text: loc.next.text };
      return [slot(loc.nextIdx, 0, w, 'ghost', { s: fitWord(w, 0.6), y: area.centre, o: 0.55 })];
    }
    if (loc.kind === 'outro') return [];

    const { li, words: W, wi, prog } = loc;
    const showGhost = wi + 1 < W.length && prog > GHOST_REVEAL[style];
    const maxW = maxWordWidth();
    const fit = (k, scale) => fitWord(W[k], scale);
    const focalScale = (k, scale) => Math.min(fit(k, scale), (area.bottom - area.top) / unit);
    const slots = [];

    switch (style) {
      case 'SHIP': {
        // The sung word leads the wall; earlier words recede one plane at a time.
        for (let k = Math.max(0, wi - 3); k < wi; k++) {
          const d = wi - k;
          slots.push(slot(li, k, W[k], 'past', {
            s: fit(k, 1.45 - d * 0.23), o: 0.96 - d * 0.17, z: -d * unit * 0.13,
          }));
        }
        slots.push(slot(li, wi, W[wi], 'active', { s: fit(wi, 1.64) }));
        if (showGhost) slots.push(slot(li, wi + 1, W[wi + 1], 'ghost', {
          s: fit(wi + 1, 0.56), o: 0.52, z: -unit * 0.22,
        }));
        return stackAroundActive(slots, 0.04, 0.52);
      }

      case 'FISHEYE':
      case 'FISHEYE_VISUAL': {
        if (wi > 0) {
          slots.push(slot(li, wi - 1, W[wi - 1], 'past', {kind: 'fx', s: fit(wi - 1, 0.69), o: 0.72, z: -unit * 0.48}));
        }
        slots.push(slot(li, wi, W[wi], 'active', {kind: 'fx', s: fit(wi, 1.42), z: unit * 0.26}));
        if (wi + 1 < W.length) {
          slots.push(slot(li, wi + 1, W[wi + 1], 'ghost', {kind: 'fx', s: fit(wi + 1, 0.54), o: 0.58, z: -unit * 0.48}));
        }
        return stackAroundActive(slots, 0, 0.28);   // keep all three rows close to the fixed focal plane
      }

      case 'INKBLOT':
      case 'SQUEEZE': {
        const s = focalScale(wi, 2);
        slots.push(slot(li, wi, W[wi], 'active', { s, y: wordCentre(area, unit * s), wpx: emWidth(W[wi].text) * unit * s }));
        return slots;
      }

      case 'REMOLD':
        return [];

      case 'POP': {
        // one word at a time, big, springing in
        const s = focalScale(wi, 2.1);
        const [jx, jy] = jitter(li, wi, emWidth(W[wi].text) * unit * s, unit * s, area, 0.9, 0.35);
        slots.push(slot(li, wi, W[wi], 'active', { s, x: jx, y: wordCentre(area, unit * s) + jy }));
        return slots;
      }

      case 'STAMP': {
        // each word slams onto the centre; earlier words of the line stay scattered around it
        const rx = Math.min(stageWidth * 0.36, unit * 4.2);
        const ry = (area.bottom - area.top) * 0.36;
        for (let k = Math.max(0, wi - 7); k < wi; k++) {
          const ang = k * 2.39996 + li * 0.7;          // golden angle spreads them evenly
          const rad = 0.72 + 0.28 * hash01(li * 97 + k);
          slots.push(slot(li, k, W[k], 'past', {
            s: fit(k, 0.5),
            x: Math.cos(ang) * rx * rad, y: area.centre + Math.sin(ang) * ry * rad,
            r: (hash01(li * 31 + k) - 0.5) * 30 * (variant ? variant.scatter : 1), o: 0.42,
          }));
        }
        const ss = focalScale(wi, 1.5);
        const [jx, jy] = jitter(li, wi, emWidth(W[wi].text) * unit * ss, unit * ss, area, 0.7, 0.3);
        slots.push(slot(li, wi, W[wi], 'active', {
          s: ss, x: jx, y: wordCentre(area, unit * ss) + jy, r: (hash01(li * 13 + wi) - 0.5) * 10,
        }));
        return slots;
      }

      case 'DEPARTURE':
      case 'RECEIPT':
      case 'WAVEFORM':
        return kineticPanel(loc, area);
      case 'BARREL':
        return barrelLayout(loc, area);
      case 'DISPATCH':
      case 'LYRIC_ALERTS':
        return messageLayout(loc, area, style === 'LYRIC_ALERTS');
      case 'LINE':
      case 'CUE':
      case 'JOURNAL':
      case 'FOCUS_CARD':
      case 'PRISM': {
        // Show the current line, wrapping at the width available around the anchor.
        const focusCard = style === 'FOCUS_CARD';
        const maxRow = Math.min(stageWidth * 0.84, maxW) * (focusCard ? 0.88 : 1);
        const journal = style === 'JOURNAL';
        const gutter = journal ? Math.min(unit * 0.58, maxRow * 0.23) : 0;
        const inset = focusCard ? Math.min(unit * 0.2, maxRow * 0.08) : 0;
        const width = maxRow - gutter - inset * 4;
        const left = -maxRow / 2 + inset;
        const longest = W.reduce((m, w) => Math.max(m, emWidth(w.text)), 0);
        const cardScale = focusCard ? (area.bottom - area.top) / (unit * 1.44) : Infinity;
        const s = Math.min(0.62, cardScale, width / (unit * longest), Math.max(0.36, width / (unit * Math.max(4, longest * 3))));
        const rows = phraseRows(W, s, width);
        const lineH = unit * s * (style === 'CUE' ? 1.38 : 1.22);
        const activeRow = rows.findIndex(row => row.cells.some(cell => cell.index === wi));
        const cueGap = lineH * 0.32;
        const cue = style === 'CUE' && loc.next ? cuePhrase(loc.next, maxRow) : null;
        const cueHeight = cue?.height || 0;
        const showCue = cueHeight > 0 && area.bottom - area.top >= lineH * 1.2 + cueGap + cueHeight;
        const cardPad = focusCard ? Math.min(inset * 0.5, Math.max(0, (area.bottom - area.top - lineH) / 2)) : 0;
        const topLimit = area.top + cardPad;
        const bottom = showCue ? area.bottom - cueHeight - cueGap : area.bottom - cardPad;
        // the whole line sits centred and stays still; it only scrolls if it is taller than the room
        let rowY0 = area.centre - ((rows.length - 1) * lineH + (showCue ? cueHeight + cueGap : 0)) / 2;
        const ay = rowY0 + activeRow * lineH, pad = lineH * 0.6;
        if (ay < topLimit + pad) rowY0 += topLimit + pad - ay;
        if (rowY0 + activeRow * lineH > bottom - pad) rowY0 = bottom - pad - activeRow * lineH;
        let lastBottom = area.top;
        let firstY;
        let widest = 0;
        rows.forEach((row, ri) => {
          const y = rowY0 + ri * lineH;
          if (ri !== activeRow && (y - lineH / 2 < topLimit || y + lineH / 2 > bottom)) return;
          firstY ??= y;
          widest = Math.max(widest, row.width);
          lastBottom = y + lineH / 2;
          row.cells.forEach(({index, x}) => {
            const role = index < wi ? 'past' : index === wi ? 'active' : 'ghost';
            const cardX = alignPhraseRow(row, x, width);
            slots.push(slot(li, index, W[index], role, {
              s, x: journal ? left + gutter + cardX : x - row.width / 2, y,
              o: role === 'ghost' ? 0.6 : 1,
            }));
          });
        });
        if (showCue) slots.push(...placeCue(cue, li + 1, lastBottom + cueGap));
        if (focusCard && firstY !== undefined) {
          const y = firstY - lineH / 2 - cardPad;
          const cardWidth = Math.min(maxRow, widest + inset * 2);
          slots.unshift(slot(li, 'card', {text: ''}, 'past', {
            kind: 'focus-card', x: -cardWidth / 2, y, width: cardWidth,
            height: lastBottom - y + cardPad, s: 1, o: 1, rtl: rows[0].rtl,
          }));
        }
        if (journal && firstY !== undefined) {
          slots.push(journalTime(lyrics.lines[li], li, left, firstY, gutter));
          slots.push(...journalHistory(li, area, firstY - lineH / 2, left, gutter, width));
        }
        return slots;
      }

      case 'MARQUEE': {
        const s = Math.min(0.78, maxW / (unit * emWidth(W[wi].text)));
        const y = area.centre;
        const activeWidth = unit * s * emWidth(W[wi].text);
        const gap = unit * s * 0.47;
        slots.push(slot(li, wi, W[wi], 'active', { s, y }));
        const [anchorX] = anchor();
        for (const dir of [-1, 1]) {
          const room = (dir < 0 ? anchorX : 1 - anchorX) * stageWidth - gap;
          let edge = activeWidth / 2;
          for (let k = wi + dir; k >= 0 && k < W.length && Math.abs(k - wi) <= 4; k += dir) {
            const width = unit * s * emWidth(W[k].text);
            if (edge + gap + width > room) break;
            const x = dir * (edge + gap + width / 2);
            const o = Math.max(0.28, 0.76 - 0.12 * Math.abs(k - wi));
            slots.push(slot(li, k, W[k], dir < 0 ? 'past' : 'ghost', { s, x, y, o }));
            edge += gap + width;
          }
        }
        return slots;
      }

      case 'ORBIT': {
        // the line rides a carousel that turns to bring the sung word to the front
        const R = Math.min(stageWidth * 0.34, unit * 3.6);
        const sOf = k => fit(k, k === wi ? 1.15 : 0.8);
        const half = k => emWidth(W[k].text) * unit * sOf(k) / 2;
        const gap = unit * 0.28;
        // place words by where they land on screen after the 900px perspective (farther = smaller and
        // pulled in), so each one starts a gap after its neighbour ends
        const P = th => 900 / (900 - (Math.cos(th) - 1) * R);
        const edge = (k, th) => Math.sin(th) * R * P(th) - half(k) * P(th);      // inner edge on screen
        const ang = new Array(W.length).fill(0);
        let outer = half(wi);
        for (let k = wi + 1; k < W.length; k++) {
          let lo = ang[k - 1], hi = 1.6;
          for (let i = 0; i < 14; i++) { const m = (lo + hi) / 2; if (edge(k, m) < outer + gap) lo = m; else hi = m; }
          ang[k] = hi; outer = Math.sin(hi) * R * P(hi) + half(k) * P(hi);
          if (hi >= 1.6) { for (let j = k + 1; j < W.length; j++) ang[j] = 9; break; }
        }
        outer = half(wi);
        for (let k = wi - 1; k >= 0; k--) {
          let lo = -ang[k + 1], hi = 1.6;
          for (let i = 0; i < 14; i++) { const m = (lo + hi) / 2; if (edge(k, m) < outer + gap) lo = m; else hi = m; }
          ang[k] = -hi; outer = Math.sin(hi) * R * P(hi) + half(k) * P(hi);
          if (hi >= 1.6) { for (let j = k - 1; j >= 0; j--) ang[j] = -9; break; }
        }
        W.forEach((w, k) => {
          const th = ang[k] * (variant ? variant.dir : 1);
          if (Math.abs(th) > 1.45) return;
          const c = Math.cos(th);
          const role = k < wi ? 'past' : k === wi ? 'active' : 'ghost';
          slots.push(slot(li, k, w, role, {
            s: sOf(k),
            x: Math.sin(th) * R, z: (c - 1) * R, y: area.centre,
            o: role === 'active' ? 1 : c * c * 0.85,
          }));
        });
        return slots;
      }

      case 'CONSTELLATION':
        return graphLayout(loc, area);
      case 'BRANCHES':
      case 'WEB':
        return lineScene(loc, area);

      case 'CODE':
      case 'CODE_VISUAL':
        return codeLayout(loc, area);

      default: {
        if (wi >= 2) slots.push(slot(li, wi - 2, W[wi - 2], 'past', { s: fit(wi - 2, 0.54), o: 0.43 }));
        if (wi >= 1) slots.push(slot(li, wi - 1, W[wi - 1], 'past', { s: fit(wi - 1, 0.78), o: 0.72 }));
        slots.push(slot(li, wi, W[wi], 'active', { s: fit(wi, 1.35) }));
        if (showGhost) slots.push(slot(li, wi + 1, W[wi + 1], 'ghost', { s: fit(wi + 1, 0.58), o: 0.54 }));
        return stackAroundActive(slots, 0.12, 0.3);
      }
    }
  }

  function kineticPanel({ li, words, wi }, area) {
    const receipt = style === 'RECEIPT';
    const waveform = style === 'WAVEFORM';
    const panelWidth = Math.min(maxWordWidth(), unit * (receipt ? 4.15 : 5.4));
    const room = area.bottom - area.top;
    const pad = Math.min(unit * 0.23, room * 0.13, panelWidth * 0.12);
    const rail = waveform ? Math.min(unit * 0.25, room * 0.17) : 0;
    const width = panelWidth - pad * 2;
    const rowsFor = (tokens, scaleLimit) => {
      const longest = tokens.reduce((max, word) => Math.max(max, emWidth(word.text)), 1);
      const s = Math.min(scaleLimit, width / (longest * unit), (room - 2 * pad - rail) / (unit * 1.35));
      const lineH = unit * s * 1.35;
      return { tokens, s, lineH, rows: phraseRows(tokens, s, width) };
    };
    const line = rowsFor(words, receipt ? 0.4 : 0.52);
    const count = Math.max(1, Math.floor((room - 2 * pad - rail) / line.lineH));
    const activeRow = line.rows.findIndex(row => row.cells.some(cell => cell.index === wi));
    const first = Math.max(0, activeRow - count + 1);
    line.rows = line.rows.slice(first, first + count);
    line.index = li;
    const lines = [line];
    let height = line.rows.length * line.lineH + pad * 2 + rail;
    if (receipt) {
      for (let index = li - 1; index >= Math.max(0, li - 2); index--) {
        const previous = lyrics.lines[index];
        const entry = rowsFor(previous.words?.length ? previous.words : [{ text: previous.text }], 0.4);
        entry.index = index;
        if (height + entry.rows.length * entry.lineH > room) break;
        height += entry.rows.length * entry.lineH;
        lines.unshift(entry);
      }
    }
    const x = -panelWidth / 2;
    const top = wordCentre(area, height) - height / 2;
    const panelKind = waveform ? 'waveform-panel' : receipt ? 'receipt-panel' : 'departure-panel';
    const slots = [{
      key: panelKind, kind: panelKind, x, y: top, width: panelWidth, height, s: 1, o: 1, rtl: line.rows[0].rtl,
    }];
    let rowTop = top + pad;
    for (const entry of lines) {
      entry.rows.forEach(row => {
        row.cells.forEach(({ index, x: cellX }) => {
          const current = entry === line;
          if (receipt && current && index > wi) return;
          const role = !current || index < wi ? 'past' : index === wi ? 'active' : 'ghost';
          slots.push(slot(entry.index, index, entry.tokens[index], role, {
            kind: receipt ? 'receipt-word' : waveform ? 'waveform-word' : 'flap-word',
            x: x + pad + alignPhraseRow(row, cellX, width), y: rowTop + entry.lineH / 2,
            s: entry.s, o: role === 'ghost' ? 0.54 : 1,
          }));
        });
        rowTop += entry.lineH;
      });
    }
    return slots;
  }

  function barrelLayout({ li, words, wi }, area) {
    const width = maxWordWidth();
    const height = Math.min(area.bottom - area.top, unit * 3.8);
    const y = wordCentre(area, height);
    const spacing = height * 0.3;
    const staticLayout = reduceMotion();
    const slots = [{
      key: 'barrel-grid', kind: 'barrel-grid', x: -width / 2, y: y - height / 2,
      width, height, s: 1, o: 1,
    }];
    for (let k = Math.max(0, wi - 1); k <= Math.min(words.length - 1, wi + 1); k++) {
      const offset = k - wi;
      const s = Math.min(fitWord(words[k], offset ? 0.7 : 1.4) * 0.83, spacing / (unit * (offset ? 1.55 : 1.15)));
      slots.push(slot(li, k, words[k], offset < 0 ? 'past' : offset > 0 ? 'ghost' : 'active', {
        s, kind: 'barrel-word', x: staticLayout ? 0 : offset * width * 0.09, y: y + offset * spacing,
        r: staticLayout ? 0 : -7 + offset * 5, z: staticLayout ? 0 : -Math.abs(offset) * unit * 0.4,
        o: offset ? 0.59 : 1,
      }));
    }
    return slots;
  }

  function messageLayout({ li, words, wi, next }, area, alerts, inGap = false) {
    const lane = Math.min(maxWordWidth(), unit * (alerts ? 4.6 : 6.6));
    const available = area.bottom - area.top;
    const inset = Math.min(unit * 0.21, lane * 0.09, available * 0.12);
    const gap = inset * 0.7;
    const noticeInset = alerts ? inset * 1.4 : 0;
    const compose = (index, tokens, current) => {
      const width = lane * (alerts ? (current ? 1 : 0.83) : 0.73) - inset * 2 - noticeInset;
      const longest = tokens.reduce((max, word) => Math.max(max, emWidth(word.text)), 1);
      const scale = Math.min(alerts ? (current ? 0.47 : 0.37) : 0.44, width / (unit * longest), (available - inset * 2) / (unit * 1.28));
      const rows = phraseRows(tokens, scale, width);
      const lineH = unit * scale * 1.28;
      const count = Math.max(1, Math.floor((available - inset * 2) / lineH));
      const activeRow = current ? rows.findIndex(row => row.cells.some(cell => cell.index === wi)) : 0;
      const start = current ? Math.max(0, activeRow - count + 1) : 0;
      const visible = rows.slice(start, start + (current ? count : 2));
      const w = (alerts ? width : Math.max(...visible.map(row => row.width))) + inset * 2 + noticeInset;
      return { index, tokens, rows: visible, scale, lineH, w, height: visible.length * lineH + inset * 2 };
    };
    const current = compose(li, words, true);
    const cards = [current];
    let height = current.height;
    if (alerts && next) {
      const preview = compose(li + 1, next.words?.length ? next.words : [{ text: next.text }], false);
      if (height + gap + preview.height <= available) {
        cards.push(preview);
        height += gap + preview.height;
      }
    }
    if (!alerts) {
      for (let index = li - 1; index >= Math.max(0, li - 2); index--) {
        const line = lyrics.lines[index];
        const previous = compose(index, line.words?.length ? line.words : [{ text: line.text }], false);
        if (height + gap + previous.height > available) break;
        cards.unshift(previous);
        height += gap + previous.height;
      }
    }
    let top = wordCentre(area, height) - height / 2;
    const slots = [];
    for (const card of cards) {
      const active = card === current;
      const outgoing = !alerts && card.index % 2 === 1;
      const x = alerts ? -card.w / 2 : outgoing ? lane / 2 - card.w : -lane / 2;
      slots.push(slot(card.index, 'card', {text: ''}, 'past', {
        kind: alerts ? 'lyric-alert' : 'dispatch-card', x, y: top, width: card.w, height: card.height,
        s: 1, o: active ? 1 : 0.82, current: active, outgoing, complete: active && inGap, rtl: card.rows[0].rtl,
      }));
      card.rows.forEach((row, i) => row.cells.forEach(({ index, x: wordX }) => {
        if (!alerts && active && index > wi) return;
        const role = !active ? (alerts ? 'ghost' : 'past') : index === wi && !inGap ? 'active' : index <= wi ? 'past' : 'ghost';
        slots.push(slot(card.index, index, card.tokens[index], role, {
          kind: 'message-word', x: x + inset + noticeInset + alignPhraseRow(row, wordX, card.w - inset * 2 - noticeInset),
          y: top + inset + (i + 0.5) * card.lineH, s: card.scale, o: active ? 1 : 0.76,
          outgoing,
        }));
      }));
      top += card.height + gap;
    }
    return slots;
  }

  // ---------- Graph styles: Constellation, Branches, Web ----------
  // Positions are in "steps" (about one word apart); the view pans so the sung word stays centred.
  function constellationPoints(li, n) {
    const pts = [{ x: 0, y: 0 }];
    let ang = hash01(li * 7 + 3) * Math.PI * 2;
    for (let k = 1; k < n; k++) {
      ang += (hash01(li * 131 + k) - 0.5) * 2.4;
      const len = 1.5 + hash01(li * 17 + k) * 1.2;
      pts.push({ x: pts[k - 1].x + Math.cos(ang) * len, y: pts[k - 1].y + Math.sin(ang) * len });
    }
    return pts;
  }

  const GRAPH_STYLES = new Set(['CONSTELLATION', 'BRANCHES', 'WEB']);

  function lineSlot(key, a, b, o) {
    const dx = b.x - a.x, dy = b.y - a.y;
    return { key, kind: 'line', text: '', icon: '', role: 'past', x: a.x, y: a.y, s: 1, r: 0, o,
             len: Math.hypot(dx, dy), ang: Math.atan2(dy, dx) * 180 / Math.PI };
  }

  const graphCam = { li: -1, style: '', unit: 0, x: 0, y: 0 };
  // a small, stable offset per word that still keeps it on screen
  function jitter(li, wi, wpx, hpx, area, ax, ay) {
    const [anchorX] = anchor();
    const roomX = Math.max(0, stageWidth * Math.min(anchorX, 1 - anchorX) * 0.92 - wpx / 2);
    const roomY = Math.max(0, Math.min(area.centre - area.top, area.bottom - area.centre) - hpx / 2);
    return [Math.min(roomX, unit * ax) * (hash01(li * 71 + wi * 7) * 2 - 1),
            Math.min(roomY, unit * ay) * (hash01(li * 37 + wi * 11) * 2 - 1)];
  }
  // Branches and Web keep their geometry fixed for the entire lyric line.
  function lineScene(loc, area) {
    const { li, words, wi } = loc;
    const web = style === 'WEB';
    const [ax] = anchor();
    const rx = Math.min(stageWidth * Math.min(ax, 1 - ax) * 0.87, unit * 5.1);
    const ry = Math.min((area.bottom - area.top) * 0.44, unit * 2.65);
    const cy = wordCentre(area, ry * 2);
    const slots = [], labels = [];
    const point = (angle, radius) => ({ x: Math.cos(angle) * rx * radius, y: cy + Math.sin(angle) * ry * radius });
    const stem = t => ({ x: (t * 2 - 1) * rx, y: cy + Math.sin(t * Math.PI * 4 - 0.4) * ry * 0.23 });
    const spokeAngle = k => (k * 4 % 11) * Math.PI * 2 / 11 - Math.PI / 2;
    if (web) {
      for (let spoke = 0; spoke < 11; spoke++) {
        const angle = spokeAngle(spoke);
        slots.push(lineSlot(`${li}:guide${spoke}`, point(angle, 0), point(angle, 1), 0.14));
        for (const radius of [0.34, 0.67, 1]) {
          slots.push(lineSlot(`${li}:ring${spoke}:${radius}`, point(angle, radius),
            point(angle + 2 * Math.PI / 11, radius), 0.18));
        }
      }
    }
    for (let k = 0; k <= wi; k++) {
      const active = k === wi;
      const t = (k + 0.53) / words.length;
      const foot = web ? point(0, 0) : stem(t);
      const wave = hash01(li * 71 + k * 7);
      const tip = web ? point(spokeAngle(k), [0.64, 0.9, 0.4][Math.floor(k / 11) % 3])
        : { x: foot.x, y: cy + (k % 2 ? 1 : -1) * ry * (0.5 + 0.29 * wave) };
      if (!web) {
        for (let j = 0; j < 4; j++) {
          const curve = lineSlot(`${li}:stem${k}:${j}`, stem((k + j / 4) / words.length),
            stem((k + (j + 1) / 4) / words.length), 0.74);
          curve.current = active;
          slots.push(curve);
        }
      }
      const arm = lineSlot(`${li}:ln${k}`, foot, tip, active ? 0.92 : 0.37);
      arm.current = active;
      slots.push(arm);
      const room = Math.max(1, Math.min(tip.x + stageWidth * ax, stageWidth * (1 - ax) - tip.x));
      const height = Math.max(1, area.bottom - tip.y);
      const s = Math.min(fitWord(words[k], active ? 0.63 : 0.32),
        room * 1.85 / (unit * (emWidth(words[k].text) + 0.28)), height / (unit * 1.16));
      labels.push(slot(li, k, words[k], active ? 'active' : 'past', {
        node: true, x: tip.x, y: tip.y, s, o: active ? 1 : Math.max(0.26, 0.65 - (wi - k) * 0.045),
        hideLabel: !active && wi - k > (stageWidth < 600 ? 3 : 6),
      }));
    }
    return slots.concat(labels);
  }

  function graphLayout(loc, area) {
    const { li, words: W, wi } = loc;
    const pts = constellationPoints(li, W.length);
    const step = unit * 0.85;
    const activeScale = Math.min(fitWord(W[wi], 1.04),
      2 * Math.min(area.centre - area.top, area.bottom - area.centre) / (unit * 2.1));
    const lift = -unit * activeScale * 0.73;
    const Q = k => ({ x: (pts[k].x - pts[0].x) * step, y: (pts[k].y - pts[0].y) * step });
    const a = Q(wi);
    if (graphCam.li !== li || graphCam.style !== style || graphCam.unit !== unit) {
      Object.assign(graphCam, { li, style, unit, x: a.x, y: a.y });       // new line: frame its first star
    } else {
      // pan only as far as needed to keep the sung star inside the middle of the screen
      const [ax] = anchor();
      const dx = Math.max(0, Math.min(stageWidth * 0.15,
        stageWidth * Math.min(ax, 1 - ax) - emWidth(W[wi].text) * unit * activeScale / 2));
      const dy = Math.max(0, Math.min((area.bottom - area.top) * 0.14,
        area.centre - area.top - unit * activeScale * 0.87,
        area.bottom - area.centre - unit * activeScale * 0.87));
      graphCam.x = Math.max(a.x - dx, Math.min(a.x + dx, graphCam.x));
      graphCam.y = Math.max(a.y - dy, Math.min(a.y + dy, graphCam.y));
    }
    // Keep every star and edge in line-local space. One camera also moves
    // newly revealed and fading elements during interrupted pans.
    const camera = { x: -graphCam.x, y: area.centre - lift - graphCam.y };
    const P = k => { const q = Q(k); return { x: q.x + camera.x, y: q.y + camera.y }; };
    const slots = [];
    // older stars that have panned out of view fade away instead of sitting half-cut at the edge
    const [ax] = anchor();
    const left = -stageWidth * ax;
    const right = stageWidth * (1 - ax);
    const nodes = [];
    const visibleLabels = [];
    // Reserve the sung word's space first, then prefer the most recent labels.
    for (let k = wi; k >= 0; k--) {
      const { x, y } = P(k);
      const active = k === wi;
      const s = active ? activeScale : fitWord(W[k], 0.3);
      const height = unit * s;
      const halfWord = (emWidth(W[k].text) + 0.24) * height / 2;
      const above = active;
      const label = { left: x - halfWord, right: x + halfWord,
        top: above ? y - height * 1.36 : y, bottom: above ? y - height * 0.42 : y + height * 1.03 };
      const visible = active || (x - height * 0.35 >= left && x + height * 0.35 <= right
        && y - height * 0.35 >= area.top && y + height * 0.35 <= area.bottom);
      const showLabel = active || (visible && label.left >= left && label.right <= right
        && label.bottom <= area.bottom && !visibleLabels.some(other =>
          other.left < label.right && label.left < other.right && other.top < label.bottom && label.top < other.bottom));
      if (showLabel) visibleLabels.push(label);
      nodes[k] = { x, y, s, showLabel, o: visible ? Math.max(0.28, 1 - (wi - k) * 0.06) : 0 };
    }
    const fade = k => nodes[k].o;
    for (let k = 1; k <= wi; k++) {
      if (fade(k) && fade(k - 1)) {
        const link = lineSlot(`${li}:ln${k}`, nodes[k - 1], nodes[k], (k === wi ? 0.9 : 0.52) * Math.min(fade(k), fade(k - 1)));
        link.current = k === wi;
        slots.push(link);
      }
      if (k >= 2 && fade(k) && fade(k - 2) && hash01(li * 53 + k) < 0.22) {
        slots.push(lineSlot(`${li}:x${k}`, nodes[k - 2], nodes[k], 0.35 * Math.min(fade(k), fade(k - 2))));
      }
    }
    for (let k = 0; k <= wi; k++) {
      const q = nodes[k];
      if (!q.o) continue;
      const active = k === wi;
      slots.push(slot(li, k, W[k], active ? 'active' : 'past', {
        node: true, x: q.x, y: q.y, s: q.s, o: q.o, hideLabel: !q.showLabel,
      }));
    }
    for (const sl of slots) {
      sl.x -= camera.x;
      sl.y -= camera.y;
    }
    slots.camera = camera;
    return slots;
  }

  // ---------- Code styles: the line types itself out like code ----------
  const TOKEN_KINDS = ['kw', 'id', 'id', 'str', 'fn', 'id', 'num'];
  function codeLayout(loc, area) {
    const { li, words: W, wi } = loc;
    const width = maxWordWidth();
    const s = Math.min(0.44, width / (unit * 12), (area.bottom - area.top) / (unit * 4.65));
    const em = unit * s;
    const lineH = em * 1.55;
    const left = -width / 2;
    const gutter = em * 3;
    const commentRoom = style === 'CODE_VISUAL' ? em * 3.1 : 0;
    const room = width - gutter - em * 0.55 - commentRoom;
    const rows = [];
    measureCtx.font = '500 100px "Cascadia Code", "Cascadia Mono", Consolas, "Courier New", monospace';
    const measure = text => (measureCtx.measureText(text).width / 100 + 0.12) * em;
    for (let index = Math.max(0, li - 3); index <= li; index++) {
      const line = lyrics.lines[index];
      const words = index === li ? W.slice(0, wi + 1) : (line.words?.length ? line.words : [{ text: line.text }]);
      let row = { index, start: 0, tokens: [] };
      let x = 0;
      words.forEach((word, i) => {
        const kind = TOKEN_KINDS[Math.floor(hash01(index * 97 + i * 13) * TOKEN_KINDS.length)];
        const raw = caps(word.text);
        const text = kind === 'str' ? `"${raw}"` : kind === 'fn' ? `${raw}()` : raw;
        const measured = measure(text);
        const tokenWidth = Math.min(room, measured);
        if (row.tokens.length && x + tokenWidth > room) {
          rows.push(row);
          row = { index, start: i, tokens: [] };
          x = 0;
        }
        row.tokens.push({ word, i, kind, text, x, width: tokenWidth, scale: s * tokenWidth / measured });
        x += tokenWidth + em * 0.5;
      });
      rows.push(row);
    }
    const visible = rows.slice(-Math.max(1, Math.min(4, Math.floor((area.bottom - area.top) / lineH))));
    const centre = wordCentre(area, visible.length * lineH);
    const slots = [];
    visible.forEach((row, ri) => {
      const current = row.index === li;
      const y = centre + (ri - (visible.length - 1) / 2) * lineH;
      if (row.start === 0 || ri === 0) {
        slots.push(slot(row.index, 'gutter', { text: String(row.index + 1).padStart(3, ' ') }, 'past', {
          kind: 'gutter', x: left, y, s, o: current ? 0.7 : 0.35,
        }));
      }
      row.tokens.forEach(tk => {
        const active = current && tk.i === wi;
        const x = left + gutter + tk.x;
        slots.push(slot(row.index, tk.i, { text: tk.text }, active ? 'active' : 'past', {
          tok: tk.kind, x, y, s: tk.scale, o: current ? 1 : 0.42,
          chars: active ? Array.from(graphemes.segment(tk.text)).length : 0,
        }));
        if (active) {
          slots.push({ key: 'caret', kind: 'caret', role: 'active', x: x + tk.width, y, s, o: 1, wpx: tk.width });
          if (commentRoom && tk.word.icon) {
            const comment = `// ${tk.word.icon}`;
            slots.push(slot(row.index, 'comment', { text: comment }, 'past', {
              kind: 'gutter', comment: true, x: left + width - commentRoom, y,
              s: s * Math.min(1, commentRoom / measure(comment)), o: 0.85,
            }));
          }
        }
      });
    });
    return slots;
  }

  // How a word arrives and departs, per style
  function enterState(sl) {
    if (reduceMotion()) return { o: 0 };
    const m = (cfg.motion ?? 1) * (variant ? variant.motion : 1);
    const [ex, ey] = variant ? variant.enter : [0, 1];
    const dir = variant ? variant.dir : 1;
    const R = Math.min(stageWidth * 0.34, unit * 3.6) * m;
    if (sl.kind === 'line') return style === 'CONSTELLATION' ? { len: 0 } : {};
    if (sl.kind === 'barrel-grid' || sl.kind?.endsWith('-panel')) return { o: 0 };
    if (sl.kind === 'receipt-word') return { y: sl.y + unit * 0.11 * m, o: 0 };
    if (sl.kind === 'waveform-word' || sl.kind === 'flap-word') return { o: 0.4 };
    if (sl.kind === 'barrel-word') return { y: sl.y + unit * 0.34 * m, z: -unit * 0.45 * m, o: 0 };
    if (sl.kind === 'lyric-alert' || sl.kind === 'message-word' && style === 'LYRIC_ALERTS') {
      return { y: sl.y + unit * 0.18 * m, o: 0 };
    }
    if (sl.kind === 'dispatch-card' || sl.kind === 'message-word') return { x: sl.x + (sl.outgoing ? 1 : -1) * unit * 0.22 * m, o: 0 };
    if (sl.kind === 'caret' || sl.kind === 'gutter' || sl.tok) return { o: 0 };
    if (sl.node) return { s: sl.s * 0.4, o: 0 };
    switch (style) {
      case 'FISHEYE':
      case 'FISHEYE_VISUAL': return { y: sl.y + unit * 0.25 * m, z: -unit * 0.48 * m, o: 0 };
      case 'SHIP': return { y: sl.y + unit * 0.27 * m, z: (sl.z || 0) - unit * 0.37 * m, s: sl.s * 0.88, o: 0 };
      case 'VISUAL': return { y: sl.y + unit * 0.23 * m, s: sl.s * 0.94, o: 0 };
      case 'POP':   return { s: sl.s * 0.35, o: 0 };
      case 'INKBLOT': return { s: sl.s * 0.98, o: 0.74 };
      case 'SQUEEZE': return { sx: 0.001, x: sl.x + dir * (sl.wpx || 0) / 2, o: 1 };
      case 'STAMP': return { s: sl.s * 2.6, o: 0, r: sl.r + 18 * dir };
      case 'LINE':  return { y: sl.y + unit * 0.3, o: 0 };
      case 'PRISM': return { o: 0 };
      case 'CUE': return { y: sl.y + unit * 0.18, o: 0 };
      case 'MARQUEE': return { x: sl.x + unit * 0.22 * m, o: 0 };
      case 'ORBIT': return { x: sl.x + dir * R * 0.9, z: -R, o: 0 };
      default:      return { x: sl.x + ex * unit * 0.55 * m, y: sl.y + ey * unit * 0.55 * m, s: sl.s * (1 - 0.1 * m), o: 0 };
    }
  }

  function leaveState(el) {
    const num = v => parseFloat(el.style.getPropertyValue(v)) || 0;
    if (reduceMotion()) return {};
    const m = (cfg.motion ?? 1) * (variant ? variant.motion : 1);
    const [ex, ey] = variant ? variant.enter : [0, 1];
    const dir = variant ? variant.dir : 1;
    const R = Math.min(stageWidth * 0.34, unit * 3.6);
    if (!el.classList.contains('w') || el.classList.contains('node') || el.classList.contains('tok')) return {};   // just fade
    switch (style) {
      case 'POP':   return { '--s': num('--s') * 1.5 };
      case 'INKBLOT': return { '--s': num('--s') * 1.06 };
      case 'SQUEEZE': return { '--sx': 0.001, '--x': (num('--x') - dir * (parseFloat(el.dataset.w) || 0) / 2) + 'px' };
      case 'STAMP': return { '--s': num('--s') * 0.8 };
      case 'LINE':  return { '--y': (num('--y') - unit * 0.4) + 'px' };
      case 'PRISM': return {};
      case 'CUE': return { '--y': (num('--y') - unit * 0.18) + 'px' };
      case 'MARQUEE': return { '--x': (num('--x') - unit * 0.22 * m) + 'px' };
      case 'ORBIT': return { '--x': (num('--x') - dir * R * 0.9) + 'px', '--z': -R + 'px' };
      default:      return { '--x': (num('--x') - ex * unit * 0.9 * m) + 'px', '--y': (num('--y') - ey * unit * 0.9 * m) + 'px' };
    }
  }

  // ---------- Remold: the old word's letters rearrange into the new word ----------
  const remold = { el: null, slab: null, txt: null, letters: [], key: '' };
  const rawCache = new Map();
  const graphemes = new Intl.Segmenter(undefined, {granularity: 'grapheme'});
  function letterGroups(text) {
    // Keep shaping intact for scripts whose letters join.
    return /^[\p{Script=Latin}\p{Mark}\p{Number}\p{Punctuation}\p{Symbol}\u200d\ufe0f]+$/u.test(text)
      ? Array.from(graphemes.segment(text), part => part.segment) : [text];
  }
  function rawEm(text) {            // unclamped width in em at the remold weight
    let w = rawCache.get(text);
    if (w === undefined) {
      measureCtx.font = `800 100px ${FONT_FAMILY}`;
      w = measureCtx.measureText(text).width / 100;
      rawCache.set(text, w);
    }
    return w;
  }

  function layoutLetters(text, letters) {
    const track = -0.035;                       // matches the CSS letter-spacing
    const total = rawEm(text) + track * Math.max(0, letters.length - 1);
    const xs = [];
    let prefix = '';
    for (const ch of letters) {
      const left = rawEm(prefix) + track * xs.length;
      xs.push(left + rawEm(ch) / 2 - total / 2);
      prefix += ch;
    }
    return { xs, total };
  }

  function setLetter(el, x, scale, blurEm, opacity) {
    el.style.setProperty('--lx', x + 'em');
    el.style.setProperty('--ls', scale);
    el.style.setProperty('--lb', blurEm + 'em');
    el.style.opacity = opacity;
  }

  function clearRemold(immediate = false) {
    if (!remold.el) return;
    const el = remold.el;
    if (immediate) el.remove();
    else {
      el.style.opacity = 0;
      setTimeout(() => el.remove(), 400);
    }
    Object.assign(remold, { el: null, slab: null, txt: null, letters: [], key: '' });
  }

  function renderRemold(loc, cadence, immediate) {
    if (loc.kind !== 'word') { clearRemold(); return false; }
    if (!remold.el) {
      const el = document.createElement('div'); el.className = 'rm';
      const slab = document.createElement('div'); slab.className = 'rm-slab';
      const txt = document.createElement('div'); txt.className = 'rm-txt';
      el.append(slab, txt);
      stack.appendChild(el);
      Object.assign(remold, { el, slab, txt, letters: [], key: '' });
    }
    const text = caps(loc.words[loc.wi].text);
    const area = safeArea();
    const maxW = maxWordWidth();
    const size = Math.min(unit * 2, maxW / (Math.max(rawEm(text), 0.6) + 0.16), area.bottom - area.top);
    remold.el.style.fontSize = size + 'px';
    remold.el.style.setProperty('--y', wordCentre(area, size) + 'px');
    const morphMs = Math.min(500, Math.max(65, cadence * 0.75));
    remold.el.style.setProperty('--morph-ms', morphMs + 'ms');
    const key = JSON.stringify([loc.li, loc.wi, text, FONT_FAMILY]);
    if (remold.key === key) return true;
    const first = !remold.key;
    remold.key = key;

    const letters = letterGroups(text);
    const { xs, total } = layoutLetters(text, letters);
    remold.slab.style.width = (total + 0.16) + 'em';

    // match each new letter to the closest unused old letter with the same character
    const old = remold.letters, n = old.length, m = letters.length;
    const used = new Array(n).fill(false);
    const next = [];
    const entering = [];
    for (let j = 0; j < m; j++) {
      const ch = letters[j];
      const pj = m > 1 ? j / (m - 1) : 0.5;
      let best = -1, bestD = 1e9;
      for (let i = 0; i < n; i++) {
        if (used[i] || old[i].ch.toLowerCase() !== ch.toLowerCase()) continue;
        const d = Math.abs((n > 1 ? i / (n - 1) : 0.5) - pj);
        if (d < bestD) { bestD = d; best = i; }
      }
      if (best >= 0 && bestD < 0.5) {
        used[best] = true;                      // same letter: slide it to its new spot
        const L = old[best];
        L.ch = ch; L.el.textContent = ch; L.x = xs[j];
        setLetter(L.el, xs[j], 1, 0, 1);
        next.push(L);
      } else {
        // new letter: sprout out of the nearest old letter
        const el = document.createElement('span');
        el.className = 'rm-l';
        el.dir = 'auto';
        el.textContent = ch;
        const fromX = n ? old[Math.round(pj * (n - 1))].x : xs[j];
        if (immediate) setLetter(el, xs[j], 1, 0, 1);
        else {
          setLetter(el, fromX, first ? 1 : 0.2, first ? 0 : 0.06, 0);
          el.style.transition = 'none';
        }
        remold.txt.appendChild(el);
        const letter = { ch, el, x: xs[j] };
        if (!immediate) entering.push(letter);
        next.push(letter);
      }
    }
    if (entering.length) {
      void remold.txt.offsetWidth;
      entering.forEach(({el, x}) => {
        el.style.transition = '';
        setLetter(el, x, 1, 0, 1);
      });
    }
    // leftover old letters melt into the nearest new position
    old.forEach((L, i) => {
      if (used[i]) return;
      const j = Math.round((n > 1 ? i / (n - 1) : 0.5) * Math.max(0, m - 1));
      setLetter(L.el, xs[Math.max(0, Math.min(m - 1, j))] || 0, 0.2, 0.06, 0);
      setTimeout(() => L.el.remove(), morphMs + 30);
    });
    remold.letters = next;
    // no full-word blur here: only the sprouting / melting letters soften, so text stays readable
    return true;
  }

  // ---------- Motion engine ----------
  // CSS transitions render at the screen's full refresh rate (144 frames a second on a 144 Hz screen)
  // for as long as anything moves, which while someone is singing is nearly always. Instead we tween
  // the layout variables ourselves at a capped rate (60 fps by default, 30 on battery) and draw nothing
  // at all while nothing moves.
  const UNITS = { x: 'px', y: 'px', z: 'px', s: '', r: 'deg', o: '', sx: '', len: 'px', ang: 'deg' };
  const moving = new Set();
  function bezier(x1, y1, x2, y2) {
    const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
    const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
    const fx = t => ((ax * t + bx) * t + cx) * t, fy = t => ((ay * t + by) * t + cy) * t;
    const dfx = t => (3 * ax * t + 2 * bx) * t + cx;
    return x => {
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      let t = x;
      for (let i = 0; i < 6; i++) { const d = fx(t) - x, dd = dfx(t); if (Math.abs(d) < 1e-4 || !dd) break; t -= d / dd; }
      return fy(Math.min(1, Math.max(0, t)));
    };
  }
  const EASE = {
    glide: bezier(.22, 1, .36, 1), spring: bezier(.34, 1.56, .64, 1), slam: bezier(.2, 1.9, .45, 1),
    squeeze: bezier(.7, 0, .25, 1), hard: bezier(.6, 0, .2, 1), out: bezier(0, 0, .58, 1), in: bezier(.42, 0, 1, 1),
  };
  // [movement ms, movement easing, fade ms, fade delay ms] per style / mood
  function motionFor(el, leaving, becomingActive) {
    const mood = body.dataset.mood;
    if (el.classList.contains('caret') || el.classList.contains('tok')) return [0, EASE.glide, 0];
    if (style === 'RECEIPT') return [280, EASE.glide, 125];
    if (style === 'DEPARTURE' || style === 'WAVEFORM') return [160, EASE.glide, 95];
    if (style === 'DISPATCH') return [235, EASE.glide, 145];
    if (style === 'LYRIC_ALERTS') return [280, EASE.glide, 175];
    if (style === 'BARREL') return [360, EASE.glide, 190];
    if (style === 'BRANCHES') return [300, EASE.glide, 190];
    if (style === 'WEB') return [440, EASE.glide, 270];
    if (style === 'CONSTELLATION') return [490, EASE.glide, 320];
    if (style === 'FISHEYE' || style === 'FISHEYE_VISUAL') {
      return leaving ? [170, EASE.in, 140] : [245, EASE.glide, 160];
    }
    if (mood === 'heavy') return [160, EASE.hard, 120];
    if (mood === 'neon') return [300, EASE.glide, 220];
    if (mood === 'smooth') return [780, EASE.glide, 600];
    if (mood === 'soft') return [950, EASE.glide, 800];
    switch (style) {
      case 'POP': return leaving ? [350, EASE.in, 300] : [620, EASE.spring, 220];
      case 'STAMP': return becomingActive ? [420, EASE.slam, 120] : [620, EASE.spring, 220];
      case 'SQUEEZE': return leaving ? [460, EASE.squeeze, 150, 340] : [460, EASE.squeeze, 200];
      case 'LINE': return [450, EASE.glide, 300];
      case 'PRISM': return [300, EASE.glide, 170];
      case 'CUE': return [430, EASE.glide, 220];
      case 'MARQUEE': return [360, EASE.glide, 210];
      case 'ORBIT': return [600, EASE.glide, 450];
      case 'INKBLOT': return leaving ? [160, EASE.glide, 115] : [180, EASE.glide, 125];
    }
    if (mood === 'bright') return [500, EASE.spring, 300];
    return leaving ? [420, EASE.glide, 300] : [520, EASE.glide, 380];
  }
  function writeVars(el, v) {
    for (const k in v) {
      if (v[k] === undefined || !(k in UNITS)) continue;
      el.style.setProperty('--' + k, UNITS[k] ? (+v[k]).toFixed(2) + UNITS[k] : (+v[k]).toFixed(4));
    }
  }
  function setNow(el, vals) {
    el._v = Object.assign(el._v || {}, vals);
    writeVars(el, vals);
  }
  let motionStart = 0;
  function animateTo(el, vals, leaving, becomingActive, cadence = Infinity) {
    const cur = Object.assign({}, el._v || {});
    for (const k in vals) if (cur[k] === undefined) cur[k] = vals[k];
    let changed = false;
    for (const k in vals) if (Math.abs(cur[k] - vals[k]) > 1e-3) changed = true;
    if (!changed && !el._tw) { setNow(el, vals); return 0; }
    const reduced = reduceMotion();
    if (el._tw && !leaving && !becomingActive && el._tw.reduced === reduced) {
      // already heading there: let it finish instead of restarting (a restart would re-run a slow fade)
      let same = true;
      for (const k in vals) if (el._tw.to[k] === undefined || Math.abs(el._tw.to[k] - vals[k]) > 1e-3) { same = false; break; }
      if (same) return Math.max(0, el._tw.t0 + Math.max(el._tw.dur, el._tw.odur + (el._tw.odelay || 0)) - performance.now());
    }
    let [dur, ease, odur, odelay = 0] = motionFor(el, leaving, becomingActive);
    if (becomingActive) {
      dur = Math.min(dur, cadence * 0.8);
      odur = Math.min(odur, 140, cadence * 0.35);
      odelay = 0;
    } else if (leaving) {
      dur = Math.min(dur, cadence * 1.2);
      odur = Math.min(odur, cadence * 0.85);
      odelay = Math.min(odelay, cadence * 0.25);
    }
    if (reduced) {
      // calmer: positions snap, only the fade animates
      const snap = Object.assign({}, vals); delete snap.o;
      setNow(el, snap);
      el._tw = { from: cur, to: Object.assign({}, cur, snap, { o: vals.o ?? cur.o }), t0: motionStart,
        dur: 1, ease: EASE.out, odur: Math.min(250, odur), reduced };
    } else {
      el._tw = { from: cur, to: Object.assign({}, cur, vals), t0: motionStart, dur, ease, odur, odelay, reduced };
    }
    el.classList.add('mv');                  // own graphics layer only while it moves
    moving.add(el);
    return Math.max(el._tw.dur, el._tw.odur + (el._tw.odelay || 0));
  }
  function stepMotion(now) {
    moving.forEach(el => {
      const tw = el._tw;
      if (!tw || !el.isConnected) { moving.delete(el); el.classList.remove('mv'); return; }
      const elapsed = Math.max(0, now - tw.t0);
      const p = tw.dur ? Math.min(1, elapsed / tw.dur) : 1;
      const po = tw.odur ? Math.min(1, Math.max(0, elapsed - (tw.odelay || 0)) / tw.odur) : 1;
      const e = tw.ease(p), eo = EASE.out(po);
      const v = {};
      for (const k in tw.to) {
        const a = tw.from[k], b = tw.to[k];
        v[k] = a === undefined ? b : a + (b - a) * (k === 'o' ? eo : e);
      }
      el._v = v;
      writeVars(el, v);
      if (p >= 1 && po >= 1) { el._tw = null; moving.delete(el); el.classList.remove('mv'); }
    });
  }
  function slotVals(sl) {
    const v = { x: sl.x || 0, y: sl.y || 0, z: sl.z || 0, s: sl.s, r: sl.r || 0, o: sl.o, sx: sl.sx == null ? 1 : sl.sx };
    if (sl.len != null) { v.len = sl.len; v.ang = sl.ang; }
    return v;
  }
  function cssToNums(obj) {           // leaveState speaks CSS ("--y": "120px"); the engine wants numbers
    const out = {};
    for (const k in obj) out[k.replace(/^--/, '')] = parseFloat(obj[k]);
    return out;
  }

  // Ship follows the same frame clock as the words.
  let lastDrift = 0;
  function driftFrame(now) {
    if (style !== 'SHIP' || reduceMotion() || body.classList.contains('lowpower')) {
      if (lastDrift) { drift.style.transform = ''; lastDrift = 0; }
      return false;
    }
    lastDrift = now;
    const m = (cfg.motion ?? 1) * (variant ? variant.motion : 1);
    const k = variant ? variant.drift : 0;
    const t = now / 1000;
    const speeds = [[0.17, 0.11], [0.13, 0.09], [0.21, 0.15]][k] || [0.17, 0.11];
    const rx = Math.sin(t * speeds[0] * 2 * Math.PI / 3) * 13 * m;
    const ry = Math.sin(t * speeds[1] * 2 * Math.PI / 3 + k) * 19 * m;
    const rz = Math.sin(t * 0.05 * 2 * Math.PI + k * 2) * 2.5 * m;
    const tz = -30 - 25 * Math.sin(t * 0.07 * 2 * Math.PI);
    drift.style.transform = `rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg) rotateZ(${rz.toFixed(2)}deg) translateZ(${tz.toFixed(1)}px)`;
    return true;
  }

  // frame-rate cap: battery 30, balanced 60, smooth = the screen's own rate
  function targetFps() {
    if (cfg.screensaver) return 60;
    if (cfg.battery_saver && cfg.on_battery) return 30;
    if ((cfg.frame_rate || 'balanced') === 'balanced') return 60;
    return { battery: 30, smooth: 1000 }[cfg.frame_rate] || 60;
  }

  // ---------- Keyed DOM reconciliation ----------
  const live = new Map(); // key -> element

  function makeWord(sl) {
    const el = document.createElement('div');
    if ((['dispatch-card', 'focus-card', 'lyric-alert', 'barrel-grid'].includes(sl.kind) || sl.kind?.endsWith('-panel'))) {
      el.className = sl.kind;
      el.setAttribute('aria-hidden', 'true');
      if (sl.kind === 'waveform-panel') {
        const rail = document.createElement('div');
        rail.className = 'wave-rail';
        const bars = Array.from({ length: 46 }, (_, index) => {
          const height = 16 + 84 * hash01(83 + index * 17) * (0.53 + 0.47 * Math.sin(index * 0.47) ** 2);
          return `<i style="height:${height.toFixed(1)}%"></i>`;
        }).join('');
        rail.innerHTML = bars;
        const fill = rail.cloneNode(true);
        fill.classList.add('wave-fill');
        el.append(rail, fill);
      }
      if (sl.kind === 'barrel-grid') {
        // The grid is drawn in the overlay; it does not require a wallpaper or video.
        const vertical = Array.from({ length: 11 }, (_, i) => {
          const x = i * 100;
          return `M${x} 0 Q${500 + (x - 500) * 1.28} 250 ${x} 500`;
        });
        const horizontal = Array.from({ length: 7 }, (_, i) => {
          const y = i * 83.33;
          return `M0 ${y} Q500 ${250 + (y - 250) * 0.75} 1000 ${y}`;
        });
        el.innerHTML = `<svg viewBox="0 0 1000 500" preserveAspectRatio="none" focusable="false"><path d="${vertical.concat(horizontal).join(' ')}"/></svg>`;
      }
      return el;
    }
    if (sl.kind === 'line' || sl.kind === 'caret') {          // connector lines and the code cursor
      el.className = sl.kind === 'line' ? 'ln' : 'caret';
      return el;
    }
    el.className = 'w' + (sl.node ? ' node' : '') + (sl.tok ? ' tok tok-' + sl.tok : '') +
      (sl.kind === 'gutter' ? ' tok gutter' + (sl.comment ? ' comment' : '') : '');
    if (sl.kind === 'journal-time') {
      el.classList.add('journal-time');
      el.setAttribute('aria-hidden', 'true');
    }
    if (sl.node) {
      const star = document.createElement('span');
      star.className = 'star';
      star.textContent = '\u2726';
      el.appendChild(star);
    }
    const t = document.createElement('span');
    t.className = 't';
    t.dir = sl.tok || sl.kind === 'gutter' ? 'ltr' : 'auto';
    if (sl.kind === 'fx') {
      // Fisheye: real text at real sizes (no pixel filter), so it stays sharp at any scale
      const chars = letterGroups(sl.text), n = chars.length;
      chars.forEach((ch, i) => {
        const u = n > 1 ? (i / (n - 1)) * 2 - 1 : 0;
        const c = document.createElement('span');
        c.className = 'lc';
        c.style.setProperty('--lens-scale', (0.9 + 0.26 * Math.cos(u * Math.PI / 2)).toFixed(3) + 'em');
        c.style.setProperty('--lens-curve', (0.095 * u * u).toFixed(3) + 'em');
        c.textContent = ch;
        t.appendChild(c);
      });
    } else {
      t.textContent = sl.text;
    }
    el.appendChild(t);
    if (sl.icon) {
      const ic = document.createElement('span');
      ic.className = 'ic';
      ic.textContent = sl.icon;
      el.appendChild(ic);
    }
    return el;
  }

  function place(el, sl, immediate, cadence) {
    if (immediate) setNow(el, slotVals(sl));
    else animateTo(el, slotVals(sl), false, sl.role === 'active' && !el.classList.contains('active'), cadence);
    if (sl.chars) el.style.setProperty('--chars', sl.chars);
    if (sl.wpx) el.dataset.w = sl.wpx;
    const newlyActive = sl.role === 'active' && !el.classList.contains('active');
    el.classList.toggle('active', sl.role === 'active');
    if (style === 'INKBLOT' && newlyActive) el.style.setProperty('--ink-ms', Math.min(430, cadence * 0.95) + 'ms');
    if (style === 'DEPARTURE' && sl.kind === 'flap-word' && newlyActive && !immediate && !reduceMotion()) {
      el.querySelector('.t').animate([
        { transform: 'perspective(3em) rotateX(-72deg)', opacity: 0.6 },
        { transform: 'perspective(3em) rotateX(0deg)', opacity: 1 },
      ], { duration: Math.min(165, cadence * 0.65), easing: 'cubic-bezier(.22,1,.36,1)' });
    }
    el.classList.toggle('past', sl.role === 'past');
    el.classList.toggle('ghost', sl.role === 'ghost');
    el.classList.toggle('italic', !!sl.italic);
    el.classList.toggle('cue-preview', !!sl.cue);
    el.classList.toggle('current', !!sl.current);
    if (sl.kind === 'lyric-alert') el.classList.toggle('complete', !!sl.complete);
    if (sl.node) {
      el.classList.toggle('label-hidden', !!sl.hideLabel);
      el.querySelector('.t').setAttribute('aria-hidden', String(!!sl.hideLabel));
    }
    if ((['dispatch-card', 'focus-card', 'lyric-alert', 'barrel-grid'].includes(sl.kind) || sl.kind?.endsWith('-panel'))) {
      el.style.width = sl.width + 'px';
      el.style.height = sl.height + 'px';
      if (sl.kind === 'focus-card' || sl.kind === 'lyric-alert' || sl.kind === 'waveform-panel') el.dir = sl.rtl ? 'rtl' : 'ltr';
      else el.classList.toggle('outgoing', sl.outgoing);
    }
  }

  let cameraLine = -1;
  function render(slots, cadence, immediate) {
    motionStart = performance.now();
    const camera = slots.camera;
    if (camera || cameraLine !== -1) {
      const pan = camera && cameraLine === graphCam.li && !immediate && !reduceMotion();
      // A new coordinate system cannot inherit previous line-local fades.
      if (cameraLine !== -1 && (!camera || cameraLine !== graphCam.li)) {
        stack.replaceChildren();
        live.clear();
        moving.clear();
      }
      stack.style.transition = pan ? `translate ${Math.min(490, cadence * .8)}ms var(--glide)` : 'none';
      stack.style.translate = camera ? `${camera.x}px ${camera.y}px` : '';
      cameraLine = camera ? graphCam.li : -1;
    }
    const keep = new Set(slots.map(s => s.key));

    live.forEach((el, key) => {
      if (keep.has(key)) return;
      live.delete(key);
      el.classList.add('leaving');
      const ms = animateTo(el, Object.assign(cssToNums(leaveState(el)), { o: 0 }), true, false, cadence);
      setTimeout(() => {
        el.remove();
        sceneDirty = true;
      }, (ms || 0) + 40);
    });

    slots.forEach(sl => {
      let el = live.get(sl.key);
      // the same key can change kind (e.g. a "next line" preview word becoming a star or a code token):
      // elements are built per kind, so rebuild instead of reusing the wrong structure
      const identity = JSON.stringify([sl.kind, sl.node, sl.tok, sl.comment, sl.text, sl.icon]);
      if (el && el._identity !== identity) {
        moving.delete(el);
        el.remove();
        el = null;
      }
      if (!el) {
        el = makeWord(sl);
        el._identity = identity;
        // start from the style's entry state (below / scaled / faded...), then glide in
        if (!immediate) {
          place(el, Object.assign({}, sl, enterState(sl), { role: sl.role === 'active' ? 'ghost' : sl.role }), true);
          el.classList.toggle('ghost', sl.role === 'active' || sl.role === 'ghost');
        }
        stack.appendChild(el);
        live.set(sl.key, el);
      }
      place(el, sl, immediate, cadence);
    });
  }

  function update(pos) {
    const loc = locate(pos);
    chorusSwitch(loc);
    if (cfg.shuffle === 'line' && loc.kind === 'word' && loc.li !== lastShuffleLine) {
      if (lastShuffleLine !== -1) pickShuffle();
      lastShuffleLine = loc.li;
    }
    const key = loc.kind === 'status' ? `status|${loc.text}` : loc.kind === 'word'
      ? `${loc.li}|${loc.wi}|${loc.prog > GHOST_REVEAL[style] ? 1 : 0}`
      : loc.kind === 'gap' ? `gap|${loc.nextIdx}|${loc.until <= 1.4 ? 1 : 0}` : `${loc.kind}|${track && track.title}`;
    const full = key + '|' + style + '|' + unit;
    const immediate = snapLyrics;
    if (full === layoutKey && !immediate) return loc;
    if (immediate || styleChanged) {
      styleChanged = false;
      snapLyrics = false;
      sceneFit = { x: 0, y: 0, scale: 1 };
      lyricViewport.style.transform = '';
      cameraLine = -1;
      stack.style.transition = 'none';
      stack.style.translate = '';
      clearRemold(true);
      stack.replaceChildren();
      live.clear();
      moving.clear();
      graphCam.li = -1;
    }
    layoutKey = full;
    sceneDirty = true;
    const cadence = loc.kind === 'word' && playing
      ? Math.max(55, (1 - loc.prog) * loc.span * 1000 / playbackRate) : Infinity;
    const slots = layoutFor(loc);
    const remoldShown = style === 'REMOLD' ? renderRemold(loc, cadence, immediate) : (clearRemold(), false);
    body.classList.toggle('has-words', (slots.length > 0 || remoldShown) && loc.kind !== 'none');
    render(slots, cadence, immediate);
    return loc;
  }

  // Fit the whole scene as one unit so words never drift away from their cards.
  // Undo the previous affine fit when reading the moving elements' client bounds.
  function fitRenderedScene() {
    // Graph layouts handle their own bounds. Hidden labels must never steer the camera.
    const current = GRAPH_STYLES.has(style) ? [] : Array.from(stack.children).filter(el =>
      !el.classList.contains('leaving') &&
      el.matches('.w, .rm, .departure-panel, .receipt-panel, .waveform-panel, .focus-card, .dispatch-card, .lyric-alert, .barrel-grid'));
    const elements = current.flatMap(el => el.matches('.rm') ? [...el.querySelectorAll('.rm-l')] : [el]);
    const boxes = elements.map(el => el.getBoundingClientRect()).filter(rect => rect.width > 0 && rect.height > 0);
    const pad = Math.min(12, stageWidth * 0.03, stageHeight * 0.05);
    const old = sceneFit;
    let scale = 1, x = 0, y = 0;
    if (boxes.length) {
      const l = (Math.min(...boxes.map(r => r.left)) - old.x) / old.scale;
      const r = (Math.max(...boxes.map(r => r.right)) - old.x) / old.scale;
      const t = (Math.min(...boxes.map(r => r.top)) - old.y) / old.scale;
      const b = (Math.max(...boxes.map(r => r.bottom)) - old.y) / old.scale;
      const safeLeft = stage.offsetLeft + pad;
      const safeRight = stage.offsetLeft + stageWidth - pad;
      const safeTop = stageTop + pad;
      const safeBottom = stageTop + stageHeight - pad;
      scale = Math.max(0.01, Math.min(1, (safeRight - safeLeft) / (r - l), (safeBottom - safeTop) / (b - t)));
      const cx = (l + r) / 2, cy = (t + b) / 2;
      x = Math.max(safeLeft - l * scale, Math.min(safeRight - r * scale, cx * (1 - scale)));
      y = Math.max(safeTop - t * scale, Math.min(safeBottom - b * scale, cy * (1 - scale)));
    }
    if (Math.abs(x - old.x) > 0.15 || Math.abs(y - old.y) > 0.15 || Math.abs(scale - old.scale) > 0.001) {
      sceneFit = { x, y, scale };
      lyricViewport.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    }
  }

  // ---------- Frame timing (reported to Python for diagnostics) ----------
  let perfLast = 0, perfStart = 0, perfFrames = 0, perfLong = 0, perfWorst = 0, perfOverflow = -1e9, perfCentreOff = 0;
  function perfSample() {
    const now = performance.now();
    if (perfLast) {
      const dt = now - perfLast;
      perfFrames++;
      if (dt > 25) perfLong++;
      if (dt > perfWorst) perfWorst = dt;
    } else perfStart = now;
    perfLast = now;
    // every 15th frame: how far does any settled, visible word stick out of the safe area?
    if (perfFrames % 15 === 0) {
      const { top, bottom, centre } = safeArea();
      const cy = stageTop + stageHeight / 2;
      if (remold.el && remold.txt.children.length && remold.letters.length) {
        // Remold draws loose letters: measure the settled word as a whole
        const rs = remold.letters.map(L => L.el.getBoundingClientRect());
        const settled = remold.letters.every(L => L.el.getAnimations().length === 0);
        const t = Math.min(...rs.map(r => r.top)), b = Math.max(...rs.map(r => r.bottom));
        perfOverflow = Math.max(perfOverflow, b - (cy + bottom), (cy + top) - t);
        if (settled) perfCentreOff = Math.max(perfCentreOff, Math.abs((t + b) / 2 - (cy + centre)));
      }
      stack.querySelectorAll('.w:not(.leaving)').forEach(el => {
        if (parseFloat(getComputedStyle(el).opacity) < 0.3) return;
        const r = el.getBoundingClientRect();
        perfOverflow = Math.max(perfOverflow, r.bottom - (cy + bottom), (cy + top) - r.top);
        if (el.classList.contains('active') && el.getAnimations().length === 0) {  // settled, not mid-glide
          perfCentreOff = Math.max(perfCentreOff, Math.abs((r.top + r.bottom) / 2 - (cy + centre)));
        }
      });
    }
    if (now - perfStart > 10000) {
      call('report_perf', { fps: Math.round(perfFrames / ((now - perfStart) / 1000)), long_frames: perfLong, worst_ms: Math.round(perfWorst), overflow_px: Math.round(perfOverflow), centre_off_px: Math.round(perfCentreOff), style, variety: variant ? `${variant.level} enter=${variant.enter} dir=${variant.dir} drift=${variant.drift} hue=${Math.round(variant.hue)}` : 'none', words: stack.querySelectorAll('.w').length });
      perfStart = now; perfFrames = 0; perfLong = 0; perfWorst = 0; perfOverflow = -1e9; perfCentreOff = 0;
    }
  }

  // ---------- Frame loop ----------
  // Draw every frame only while something can change; otherwise check 4x a second.
  // (A paused song with a still word on screen used ~13% of a core before this.)
  // How long until something needs drawing: 0 = next frame (at the capped rate), otherwise sleep.
  function nextWake(loc, pos, drifting) {
    if (cfg.hidden) return 400;
    if (moving.size || body.classList.contains('controls-revealed') ||
        body.classList.contains('drop') || remold.el && remold.letters.some(L => L.el.getAnimations().length)) return 0;
    if (!playing && (!standalone || embeddedPreview)) return 250;
    if (drifting || lastBeatVar > 0 || (beat.period && cfg.auto_mood && cfg.auto_mood !== 'off' && beat.conf >= 0.2 && !reduceMotion())) return 0;
    if (loc && loc.kind === 'word' &&
        (style === 'LINE' || (GRAPH_STYLES.has(style) && !reduceMotion() && loc.prog < 0.68) || ((style === 'FOCUS_CARD' || style === 'LYRIC_ALERTS' || style === 'WAVEFORM' || style === 'PRISM') && !reduceMotion()) || style === 'CODE' || style === 'CODE_VISUAL')) return 0;
    // nothing animating: sleep until the next word (or the next point where the layout changes)
    if (loc && loc.kind === 'word') {
      const w = loc.words, i = loc.wi;
      const start = w[i].start_time, next = i + 1 < w.length ? w[i + 1].start_time : (w[i].end_time || start + 0.6);
      const reveal = start + loc.span * GHOST_REVEAL[style];
      const mark = reveal > pos ? Math.min(reveal, next) : next;
      if (mark > pos) return Math.max(0, Math.min(250, (mark - pos) * 1000 / playbackRate - 8));
    }
    if (loc?.kind === 'gap') {
      const remaining = loc.until > 1.4 ? loc.until - 1.4 : loc.until;
      return Math.max(0, Math.min(250, remaining * 1000 / playbackRate - 8));
    }
    return 120;
  }
  // An error in one frame must never stop the animation for good: log it (rarely) and carry on.
  let lastErrorAt = 0;
  function reportError(msg) {
    const now = performance.now();
    if (now - lastErrorAt < 5000) return;
    lastErrorAt = now;
    call('report_error', 'lyrics: ' + msg);
  }
  addEventListener('error', e => reportError(e.message));
  addEventListener('unhandledrejection', e => reportError(String(e.reason)));
  let deadline = 0;
  function tick(timestamp) {
    const fps = targetFps();
    if (timestamp < deadline - 1) {
      requestAnimationFrame(tick);
      return;
    }
    const interval = 1000 / fps;
    deadline = fps >= 120 ? 0 : (deadline && timestamp - deadline < interval ? deadline : timestamp) + interval;
    let wake = 0;
    try {
      wake = frame();
    } catch (e) {
      reportError((e && e.stack) || String(e));
      wake = 100;
    } finally {
      if (wake > 0) {
        deadline = 0;
        setTimeout(() => requestAnimationFrame(tick), wake);
      }
      else requestAnimationFrame(tick);
    }
  }
  function frame() {
    const playbackPosition = clockPosition();
    let pos = playbackPosition + offsetMs / 1000;
    if (standalone && duration && pos > duration) {
      basePos = 0;
      baseTime = performance.now();
      pos = 0;
      snapLyrics = true;
    }
    if (duration > 0) pos = Math.min(pos, duration);
    // never tick backwards on tiny corrections (that is what makes words flicker)
    if (!snapLyrics && playing && pos < lastPos && lastPos - pos < 0.6) pos = lastPos;
    lastPos = pos;
    if (duration > 0 && (body.classList.contains('controls-revealed') || document.activeElement === progressBarWrap)) {
      const playbackPos = Math.max(0, Math.min(duration, playbackPosition));
      progressFill.style.width = (playbackPos / duration) * 100 + '%';
      const max = String(Math.round(duration));
      const value = String(Math.round(playbackPos));
      if (progressBarWrap.getAttribute('aria-valuemax') !== max) progressBarWrap.setAttribute('aria-valuemax', max);
      if (progressBarWrap.getAttribute('aria-valuenow') !== value) progressBarWrap.setAttribute('aria-valuenow', value);
    }
    const now = performance.now();
    let loc = null, drifting = false;
    if (!cfg.hidden) {
      loc = update(pos);
      if (pendingPreviewStyle && loc?.kind === 'word') {
        window.parent.postMessage({type: 'wordpulse-style-preview-rendered', style: pendingPreviewStyle}, '*');
        pendingPreviewStyle = '';
      }

      stepMotion(performance.now());
      beatFrame(now);
      drifting = (playing || (standalone && !embeddedPreview)) && driftFrame(now);
      progressFrame(loc, pos);
      if (sceneDirty && !moving.size) {
        fitRenderedScene();
        sceneDirty = false;
      }
    }
    if (cfg.debug) perfSample();
    const wake = nextWake(loc, pos, drifting);
    body.classList.toggle('idle', wake > 0 && !playing);
    return wake;
  }

  // Word progress follows the song clock, including after a seek or pause.
  function progressFrame(loc, position) {
    if (!loc || loc.kind !== 'word') return;
    const el = live.get(loc.li + ':' + loc.wi);
    if (!el) return;
    if (style === 'LINE' || style === 'PRISM') el.style.setProperty('--wp', loc.prog.toFixed(3));
    else if (GRAPH_STYLES.has(style)) {
      const key = `${loc.li}:ln${loc.wi}`;
      const time = reduceMotion() ? 1 : Math.min(1, loc.prog / 0.68);
      const trace = (el, progress) => el?.style.setProperty('--trace', Math.max(0, Math.min(1, progress)).toFixed(3));
      trace(live.get(key), style === 'BRANCHES' ? (time - 0.28) / 0.72 : time);
      if (style === 'BRANCHES') {
        for (let j = 0; j < 4; j++) trace(live.get(`${loc.li}:stem${loc.wi}:${j}`), time * 4 - j);
      }
    }
    else if (style === 'FOCUS_CARD' || style === 'LYRIC_ALERTS' || style === 'WAVEFORM') {
      const card = live.get(style === 'WAVEFORM' ? 'waveform-panel' : loc.li + ':card');
      const start = loc.words[0].start_time;
      const end = loc.words.at(-1).end_time || lyrics.lines[loc.li].end_time;
      const at = reduceMotion() ? loc.words[loc.wi].start_time : position;
      const progress = Math.max(0, Math.min(1, (at - start) / Math.max(0.05, end - start)));
      if (card) card.style.setProperty('--line-progress', progress.toFixed(3));
    }
    else if (style === 'CODE' || style === 'CODE_VISUAL') {
      const n = Math.max(1, parseInt(el.style.getPropertyValue('--chars')) || 1);
      const duration = Math.min(0.72, Math.max(0.12, n * 0.044), loc.span * 0.86);
      const progress = Math.min(1, loc.prog * loc.span / duration);
      const typed = reduceMotion() ? 1 : Math.min(n, 1 + Math.floor(progress * n)) / n;
      el.style.setProperty('--tp', typed.toFixed(3));
      const caret = live.get('caret');
      if (caret) {
        caret.style.setProperty('--typing-shift', `${(typed - 1) * Number(caret.dataset.w)}px`);
        caret.classList.toggle('holding', typed === 1 && playing && !reduceMotion());
      }
    }
  }

  // ---------- Screensaver: any real input ends it ----------
  let ssStart = null;
  addEventListener('mousemove', e => {
    if (!cfg.screensaver) return;
    if (!ssStart) { ssStart = [e.screenX, e.screenY]; return; }
    if (Math.hypot(e.screenX - ssStart[0], e.screenY - ssStart[1]) > 12) call('exit_screensaver');
  });
  ['keydown', 'mousedown', 'wheel', 'touchstart'].forEach(ev => addEventListener(ev, event => {
    if (!cfg.screensaver) return;
    event.stopImmediatePropagation();
    call('exit_screensaver');
  }, {capture: true}));

  // ---------- Controls ----------
  segs.forEach(b => b.addEventListener('click', () => setStyle(b.dataset.style)));
  btnPin.addEventListener('click', () => setPin(!alwaysOnTop));
  btnMode.addEventListener('click', () => setMode(MODES[(MODES.indexOf(mode) + 1) % MODES.length]));
  btnDemo.addEventListener('click', () => { setDemo(!demoMode); call('toggle_mock_mode', demoMode); });

  function seekTo(position) {
    if (!duration || (!standalone && !canSeek)) return;
    const target = Math.max(0, Math.min(duration, position));
    if (standalone) {
      snapLyrics = true;
      correctClock(target, playing);
    } else {
      call('seek', target);
    }
  }

  progressBarWrap.addEventListener('click', e => {
    const rect = progressBarWrap.getBoundingClientRect();
    if (rect.width) seekTo((e.clientX - rect.left) / rect.width * duration);
  });
  progressBarWrap.addEventListener('keydown', e => {
    const position = clockPosition();
    const target = {ArrowLeft: position - 5, ArrowDown: position - 5,
      ArrowRight: position + 5, ArrowUp: position + 5, Home: 0, End: duration}[e.key];
    if (target === undefined) return;
    e.preventDefault();
    e.stopPropagation();
    seekTo(target);
  });

  addEventListener('keydown', e => {
    if (embeddedPreview || (e.key !== 'F11' && e.target.closest?.('button, select, input, [role="slider"]'))) return;
    const k = e.key;
    if (k === '1') setStyle('SHIP');
    else if (k === '2') setStyle('FISHEYE');
    else if (k === '3') setStyle('FISHEYE_VISUAL');
    else if (k === '4') setStyle('VISUAL');
    else if (k === '5') setStyle('POP');
    else if (k === '6') setStyle('STAMP');
    else if (k === '7') setStyle('LINE');
    else if (k === '8') setStyle('ORBIT');
    else if (k === '9') setStyle('INKBLOT');
    else if (k === '0') setStyle('SQUEEZE');
    else if (k === '-') setStyle('REMOLD');
    else if (k === 'F11') { e.preventDefault(); btnMode.click(); }
    else if (k === 't' || k === 'T') btnPin.click();
    else if (k === 'l' || k === 'L') cycleLayout();
    else if (k === 'd' || k === 'D') btnDemo.click();
    else if (e.code === 'Space') {
      e.preventDefault();
      if (!e.repeat) playbackCommand('toggle_playback');
    }
    else if (k === 'ArrowRight' || k === 'n' || k === 'N') call('next_track');
    else if (k === 'ArrowLeft' || k === 'p' || k === 'P') call('prev_track');
  });

  // ---------- Standalone browser preview (no Python backend) ----------
  // (preview lyrics live in util.js)
  setStyle('SHIP', false);
  computeUnit();
  requestAnimationFrame(tick);

  function loadPreview(position, status) {
    standalone = true;
    const prev = buildPreviewLyrics();
    applyTrack({ title: 'Preview', artist: 'WordPulse', duration: prev.duration, position, status });
    lyrics = { lines: prev.lines };
    layoutKey = '';
  }

  if (embeddedPreview) {
    const samplePalette = ['#91d8ff', '#ecf5ff', '#aab9cb'];
    body.classList.add('embedded-preview');
    applySettings({ display_style: 'SHIP', auto_theme: false, highlight_color: samplePalette[0],
      lyric_color: samplePalette[1], secondary_color: samplePalette[2], variety: 'off', frame_rate: 'battery',
      reduce_motion: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'on' : 'off' });
    applyPalette({highlight: samplePalette[0]});
    loadPreview(1, 'PAUSED');
    addEventListener('message', event => {
      const data = event.data;
      if (event.source !== window.parent || data?.type !== 'wordpulse-style-preview'
          || !Object.hasOwn(STYLE_CLASS, data.style)) return;
      const slab = ['sharp', 'pill', 'none'].includes(data.slab) ? data.slab : 'sharp';
      const reduced = data.reduceMotion === true ? 'on' : 'off';
      const mood = Object.hasOwn(BEAT_GAIN, data.mood) ? data.mood : '';
      const manual = Array.isArray(data.palette) && data.palette.length === 3 &&
        data.palette.every(color => /^#[0-9a-f]{6}$/i.test(color));
      const autoTheme = Boolean(mood && !manual);
      const [highlight, lyric, secondary] = manual ? data.palette : samplePalette;
      const fontFamily = typeof data.fontFamily === 'string' ? data.fontFamily.slice(0, 200).trim() : '';
      const fontScale = Number.isFinite(data.fontScale) ? Math.max(0.4, Math.min(1.8, data.fontScale)) : 1;
      const uppercase = data.uppercase === true;
      if (data.style !== style || slab !== cfg.slab_shape || reduced !== cfg.reduce_motion ||
          data.fontBorder !== cfg.font_border || fontFamily !== cfg.font_family || fontScale !== cfg.font_scale || uppercase !== cfg.uppercase ||
          mood !== activeMood() || autoTheme !== cfg.auto_theme ||
          highlight !== cfg.highlight_color || lyric !== cfg.lyric_color || secondary !== cfg.secondary_color) {
        applySettings({...cfg, display_style: data.style, slab_shape: slab, reduce_motion: reduced,
          font_border: data.fontBorder, font_family: fontFamily, font_scale: fontScale, uppercase,
          auto_mood: mood ? 'full' : 'off', mood, auto_theme: autoTheme,
          highlight_color: highlight, lyric_color: lyric, secondary_color: secondary});
      }
      pendingPreviewStyle = style;
      const position = data.restart === true ? 1 : clockPosition();
      if (data.restart === true) snapLyrics = true;
      correctClock(position, data.playing === true);
    });
  } else {
    setTimeout(() => { if (!api()) loadPreview(0, 'PLAYING'); }, 500);
  }
})();
