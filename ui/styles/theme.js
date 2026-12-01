const KEY = 'ds-theme';

export function getPreference() {                      // 'light' | 'dark' (default dark)
  try { const v = localStorage.getItem(KEY); if (v === 'light' || v === 'dark') return v; } catch {}
  return 'dark';
}

function apply(theme) {
  const root = document.documentElement;
  if (root.getAttribute('data-theme') === theme) return;
  root.classList.add('ds-theme-switching');            // swap every component at once
  root.setAttribute('data-theme', theme);
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('ds-theme-switching')));
}

export function setPreference(pref) {                  // 'light' | 'dark'
  if (pref !== 'light' && pref !== 'dark') return;
  try { localStorage.setItem(KEY, pref); } catch {}
  apply(pref);
}

export function initTheme() {
  apply(getPreference());
  addEventListener('storage', (e) => { if (e.key === KEY) apply(getPreference()); });   // other tabs
}
