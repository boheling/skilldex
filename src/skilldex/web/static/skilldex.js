// Skilldex client behaviors: / hotkey, copy feedback, theme toggle.
(function () {
  function isTypingElement(el) {
    if (!el) return false;
    const t = el.tagName;
    return t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || el.isContentEditable;
  }

  // "/" focuses the header search; Esc blurs it.
  document.addEventListener('keydown', function (e) {
    if (e.key === '/' && !isTypingElement(document.activeElement)) {
      const box = document.querySelector('.search-box input');
      if (box) { e.preventDefault(); box.focus(); box.select(); }
    } else if (e.key === 'Escape') {
      const box = document.querySelector('.search-box input');
      if (document.activeElement === box) box.blur();
    }
  });

  // Copy with button/toast feedback.
  document.addEventListener('click', async function (e) {
    const btn = e.target.closest('[data-copy]');
    if (!btn) return;
    const text = btn.getAttribute('data-copy');
    try {
      await navigator.clipboard.writeText(text);
      btn.classList.add('copied');
      const prev = btn.textContent;
      btn.textContent = '✓ copied';
      showToast('Copied ' + text);
      setTimeout(function () {
        btn.classList.remove('copied');
        btn.textContent = prev;
      }, 1400);
    } catch (err) {
      showToast('Copy failed: ' + err.message);
    }
  });

  function showToast(msg) {
    let t = document.getElementById('toast');
    if (!t) {
      t = document.createElement('div');
      t.id = 'toast'; t.className = 'toast';
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(t._hideT);
    t._hideT = setTimeout(function () { t.classList.remove('show'); }, 1500);
  }

  // Close quick-results when clicking outside.
  document.addEventListener('click', function (e) {
    const panel = document.getElementById('quick-results');
    if (!panel) return;
    const box = document.querySelector('.search-box');
    if (box && !box.contains(e.target)) panel.innerHTML = '';
  });

  // Theme toggle: cycles system → light → dark → system.
  const THEME_KEY = 'skilldex-theme';
  const modes = ['system', 'light', 'dark'];

  function applyMode(mode) {
    const sys = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    const resolved = mode === 'system' ? sys : mode;
    document.documentElement.setAttribute('data-theme', resolved);
    document.documentElement.setAttribute('data-theme-mode', mode);
    try { localStorage.setItem(THEME_KEY, mode); } catch (e) {}
  }

  document.addEventListener('click', function (e) {
    const btn = e.target.closest('.theme-toggle');
    if (!btn) return;
    const cur = localStorage.getItem(THEME_KEY) || 'system';
    const next = modes[(modes.indexOf(cur) + 1) % modes.length];
    applyMode(next);
    showToast('Theme: ' + next);
  });

  // Keep "system" in sync if the OS preference changes while the page is open.
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () {
    if ((localStorage.getItem(THEME_KEY) || 'system') === 'system') applyMode('system');
  });
})();
