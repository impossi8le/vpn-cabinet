/* Тема utilio: «Система» (по prefers-color-scheme), «Светлая» или «Тёмная».
   Выбор хранится в localStorage и применяется до отрисовки через data-theme. */
(function () {
  var KEY = 'utilio_theme';
  var MODES = ['system', 'light', 'dark'];
  var root = document.documentElement;
  var media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function readMode() {
    try {
      var v = localStorage.getItem(KEY);
      if (MODES.indexOf(v) !== -1) return v;
    } catch (e) {}
    return 'system';
  }

  function effective(mode) {
    if (mode === 'light' || mode === 'dark') return mode;
    return media && media.matches ? 'dark' : 'light';
  }

  function paintMeta(theme) {
    var color = theme === 'dark' ? '#0a0c10' : '#f4f6fa';
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++) metas[i].setAttribute('content', color);
  }

  function syncControls(mode) {
    var selects = document.querySelectorAll('[data-theme-select]');
    for (var i = 0; i < selects.length; i++) selects[i].value = mode;
    var buttons = document.querySelectorAll('[data-theme-choice]');
    for (var j = 0; j < buttons.length; j++) {
      var on = buttons[j].getAttribute('data-theme-choice') === mode;
      buttons[j].setAttribute('aria-pressed', on ? 'true' : 'false');
      buttons[j].classList.toggle('is-active', on);
    }
  }

  function apply(mode) {
    if (mode !== 'light' && mode !== 'dark') mode = 'system';
    if (mode === 'system') {
      root.removeAttribute('data-theme');
      root.style.colorScheme = 'light dark';
    } else {
      root.setAttribute('data-theme', mode);
      root.style.colorScheme = mode;
    }
    root.setAttribute('data-theme-mode', mode);
    paintMeta(effective(mode));
    syncControls(mode);
  }

  function setMode(mode) {
    if (mode !== 'light' && mode !== 'dark') mode = 'system';
    try { localStorage.setItem(KEY, mode); } catch (e) {}
    apply(mode);
    try {
      window.dispatchEvent(new CustomEvent('utilio-themechange', { detail: { mode: mode } }));
    } catch (e) {}
  }

  // Применяем сразу, до отрисовки body.
  apply(readMode());

  if (media) {
    var onMediaChange = function () {
      if (readMode() === 'system') apply('system');
    };
    if (media.addEventListener) media.addEventListener('change', onMediaChange);
    else if (media.addListener) media.addListener(onMediaChange);
  }

  document.addEventListener('change', function (event) {
    var el = event.target;
    if (el && el.hasAttribute && el.hasAttribute('data-theme-select')) {
      setMode(el.value);
    }
  });
  document.addEventListener('click', function (event) {
    var el = event.target && event.target.closest && event.target.closest('[data-theme-choice]');
    if (el) setMode(el.getAttribute('data-theme-choice'));
  });
  document.addEventListener('DOMContentLoaded', function () {
    apply(readMode());
  });
  window.UtilioTheme = { get: readMode, setMode: setMode, apply: apply };
})();
