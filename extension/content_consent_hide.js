// extension/content_consent_hide.js
// Hides cookie-consent banners inside the Job Feed's live posting preview.
// The preview is a cross-site iframe under the dashboard, so a site's consent
// cookie is never stored there and the banner comes back on every posting.
// The banner is hidden, not answered: no consent choice is made for the user.
// Runs only in a frame whose direct parent is the dashboard, and only while the
// popup's "Posting preview" toggle is on. Top-level browsing is never touched.
(() => {
  if (window.top === window) return;
  const parent = location.ancestorOrigins && location.ancestorOrigins[0];
  if (!parent) return;

  const CSS = [
    // vanilla-cookieconsent (free-work.com)
    '#cc-main',
    // Axeptio
    '#axeptio_overlay', '.axeptio_mount',
    // Didomi
    '#didomi-host',
    // OneTrust
    '#onetrust-consent-sdk',
    // Cookiebot
    '#CybotCookiebotDialog', '#CybotCookiebotDialogBodyUnderlay',
    // tarteaucitron
    '#tarteaucitronRoot',
    // Sirdata
    '#sd-cmp',
    // Usercentrics
    '#usercentrics-root',
  ].join(',') + '{display:none !important}'
    // Scroll locks these managers set while their modal is open.
    + 'html.disable--interaction,body.didomi-popup-open,body.ot-overflow-hidden{overflow:auto !important;pointer-events:auto !important}';

  try {
    chrome.storage.sync.get(['serverUrl', 'previewUnblock'], (s) => {
      let host = 'localhost';
      try { host = new URL(s.serverUrl || 'http://localhost').hostname.toLowerCase(); } catch (_) {}
      let parentHost = '';
      try { parentHost = new URL(parent).hostname.toLowerCase(); } catch (_) {}
      if (parentHost !== host || s.previewUnblock === false) return;
      const style = document.createElement('style');
      style.textContent = CSS;
      (document.head || document.documentElement).appendChild(style);
    });
  } catch (_) {}
})();
