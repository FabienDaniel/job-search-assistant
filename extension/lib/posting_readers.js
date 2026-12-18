// Which reader the popup uses for the page it is opened on. Loaded after the readers.
// `page` runs in the tab. `parse` turns its answer into
// { company, description } and, when the site shows them, { title, applyUrl }.
(function () {
  const READERS = [
    {
      key: 'linkedin', host: 'linkedin.com', path: /^\/jobs\//,
      page: () => (document.querySelector('main') || document.body).innerText,
      parse: (text) => window.__linkedinPosting.parseLinkedInPosting(text),
    },
    {
      key: 'wttj', host: 'welcometothejungle.com', path: /^\/(?:[a-z]{2}\/)?companies\/[^/]+\/jobs\/[^/]+/,
      page: window.__wttjPosting.readWttjPage,
      parse: (posting) => posting || {},
    },
  ];

  // null = no reader of its own: the popup uses its generic extractors.
  function readerFor(url) {
    let u;
    try { u = new URL(url); } catch { return null; }
    const host = u.hostname.toLowerCase();
    return READERS.find((r) => (host === r.host || host.endsWith('.' + r.host)) && r.path.test(u.pathname)) || null;
  }

  window.__postingReaders = { readerFor };
})();
