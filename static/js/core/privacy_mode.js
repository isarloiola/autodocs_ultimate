/* privacy_mode.js — Modo Privacidade para gravação de tela (exclusivo admin, anti-FOUC) */
(function () {
  'use strict';

  var STORAGE_KEY = 'autodocs_privacy_mode';

  function isPrivacyEnabled() {
    try {
      var val = window.localStorage.getItem(STORAGE_KEY);
      if (val === '0') return false;
      return true; // Padrão ativado na primeira abertura
    } catch (_) {
      return true;
    }
  }

  function persistPrivacy(enabled) {
    try {
      window.localStorage.setItem(STORAGE_KEY, enabled ? '1' : '0');
    } catch (_) {}
  }

  function syncButtons(enabled) {
    var btns = document.querySelectorAll('[data-privacy-toggle]');
    for (var i = 0; i < btns.length; i++) {
      var btn = btns[i];
      btn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
      btn.classList.toggle('privacy-btn-active', Boolean(enabled));
      btn.title = enabled
        ? 'Modo Privacidade ATIVO (dados pessoais borrados) — clique para revelar (Alt+Shift+P)'
        : 'Modo Privacidade DESATIVADO — clique para borrar dados pessoais (Alt+Shift+P)';
      var iconEl = btn.querySelector('[data-privacy-icon]');
      if (iconEl) iconEl.textContent = enabled ? '🙈' : '👁️';
      var labelEl = btn.querySelector('[data-privacy-label]');
      if (labelEl) labelEl.textContent = enabled ? 'Privacidade' : 'Visível';
    }
  }

  function applyPrivacyState(enabled) {
    document.documentElement.classList.toggle('privacy-mode', Boolean(enabled));
    syncButtons(Boolean(enabled));
  }

  function setEnabled(enabled, showNotice) {
    var flag = Boolean(enabled);
    persistPrivacy(flag);
    applyPrivacyState(flag);
    if (showNotice && typeof window.toast === 'function') {
      window.toast(
        flag ? '🙈 Modo Privacidade ativado (dados borrados)' : '👁️ Modo Privacidade desativado',
        'info'
      );
    }
    return flag;
  }

  function toggle(showNotice) {
    return setEnabled(!isPrivacyEnabled(), showNotice !== false);
  }

  // Aplicação imediata antes do primeiro paint do <body> (evita flash de dados reais)
  document.documentElement.classList.toggle('privacy-mode', isPrivacyEnabled());

  document.addEventListener('DOMContentLoaded', function () {
    applyPrivacyState(isPrivacyEnabled());

    var btns = document.querySelectorAll('[data-privacy-toggle]');
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener('click', function () {
        toggle(true);
      });
    }

    document.addEventListener('keydown', function (ev) {
      if (ev.altKey && ev.shiftKey && String(ev.key || '').toLowerCase() === 'p') {
        ev.preventDefault();
        toggle(true);
      }
    });

    window.addEventListener('storage', function (ev) {
      if (ev.key === STORAGE_KEY) {
        applyPrivacyState(isPrivacyEnabled());
      }
    });
  });

  window.AutoDocsPrivacy = {
    isEnabled: isPrivacyEnabled,
    setEnabled: setEnabled,
    toggle: toggle,
  };
})();
