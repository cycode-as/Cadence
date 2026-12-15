(function () {
  'use strict';

  const btn = document.getElementById('sidebar-toggle-btn');
  const sidebar = document.getElementById('cadence-sidebar');
  const overlay = document.querySelector('.drawer-overlay');

  if (!btn || !sidebar) return;

  let isRailMode = false;

  try {
    const saved = localStorage.getItem('cadence-sidebar-rail');
    isRailMode = saved === 'true';
  } catch (e) {}

  function isMobile() {
    return window.innerWidth < 1024;
  }

  function applyState() {
    if (isMobile()) {
      sidebar.classList.remove('rail-mode');
      btn.setAttribute('aria-expanded', sidebar.classList.contains('mobile-open') ? 'true' : 'false');
    } else {
      sidebar.classList.toggle('rail-mode', isRailMode);
      btn.setAttribute('aria-expanded', isRailMode ? 'false' : 'true');
    }
  }

  applyState();

  btn.addEventListener('click', function () {
    if (isMobile()) {
      sidebar.classList.toggle('mobile-open');
      applyState();
    } else {
      isRailMode = !isRailMode;
      try {
        localStorage.setItem('cadence-sidebar-rail', isRailMode ? 'true' : 'false');
      } catch (e) {}
      applyState();
    }
  });

  if (overlay) {
    overlay.addEventListener('click', function () {
      if (isMobile()) {
        sidebar.classList.remove('mobile-open');
        applyState();
      }
    });
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && isMobile() && sidebar.classList.contains('mobile-open')) {
      sidebar.classList.remove('mobile-open');
      applyState();
      btn.focus();
    }
  });

  window.addEventListener('resize', applyState);
})();
