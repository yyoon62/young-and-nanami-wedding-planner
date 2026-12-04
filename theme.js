/* Night mode. Loaded in <head> so the pinned theme applies before first paint.
   "auto" follows the device (prefers-color-scheme); the nav toggle cycles
   Auto -> Dark -> Light and remembers the choice in this browser. */
(function () {
  var KEY = 'planner-theme', THEMES = ['auto', 'dark', 'light'];
  var LABELS = { auto: '◐ Auto', dark: '☾ Dark', light: '☀ Light' };
  var root = document.documentElement;
  var media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function get() {
    try { var t = localStorage.getItem(KEY); return THEMES.indexOf(t) >= 0 ? t : 'auto'; } catch (e) { return 'auto'; }
  }
  function isDark(t) { return t === 'dark' || (t === 'auto' && !!(media && media.matches)); }
  function apply(t) {
    if (t === 'auto') root.removeAttribute('data-theme'); else root.setAttribute('data-theme', t);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', isDark(t) ? '#1B1715' : '#FBF7F2');
    var btn = document.getElementById('themeToggle');
    if (btn) {
      var next = THEMES[(THEMES.indexOf(t) + 1) % THEMES.length];
      btn.textContent = LABELS[t];
      btn.title = 'Theme: ' + t + ' (tap for ' + next + ')';
      btn.setAttribute('aria-label', 'Night mode: ' + t + '. Switch to ' + next);
    }
  }

  apply(get());
  if (media) {
    var onChange = function () { apply(get()); };
    if (media.addEventListener) media.addEventListener('change', onChange); else if (media.addListener) media.addListener(onChange);
  }

  document.addEventListener('DOMContentLoaded', function () {
    var nav = document.querySelector('.sitenav');
    if (!nav || document.getElementById('themeToggle')) return;
    var btn = document.createElement('button');
    btn.type = 'button'; btn.id = 'themeToggle'; btn.className = 'theme-toggle';
    btn.addEventListener('click', function () {
      var t = THEMES[(THEMES.indexOf(get()) + 1) % THEMES.length];
      try { localStorage.setItem(KEY, t); } catch (e) {}
      apply(t);
    });
    nav.appendChild(btn);
    apply(get());
  });
})();
