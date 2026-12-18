// Reads the posting shown on a Welcome to the Jungle job page.
// Class names are generated there, so it relies on the test ids of the header and on the
// section headings of the site's own template (French and English).
(function () {
  // Runs in the tab: chrome.scripting serializes it, so it can use nothing from outside.
  function readWttjPage() {
    const HEADINGS = [
      'votre nouvelle entreprise', 'vos missions au quotidien', "ce que l'on cherche", 'nos étapes de recrutement',
      "you'll be part of", "you'll be working on", "we're looking for", 'how we hire',
    ];
    const SKIP = ['BUTTON', 'SVG', 'STYLE', 'SCRIPT', 'H2'];
    const BLOCKS = 'p, div, ul, ol, h3, h4, h5, h6';
    const tag = (n) => n.nodeName.toUpperCase();
    const norm = (s) => s.replace(/[’‘]/g, "'").replace(/\s+/g, ' ').trim().toLowerCase();
    const tidy = (s) => s.split('\n').map((l) => l.replace(/\s+/g, ' ').trim()).join('\n').replace(/\n{3,}/g, '\n\n').trim();
    const raw = (n) => {
      if (n.nodeType === 3) return n.nodeValue;
      if (n.nodeType !== 1 || SKIP.includes(tag(n))) return '';
      return tag(n) === 'BR' ? '\n' : [...n.childNodes].map(raw).join('');
    };
    const isList = (n) => ['UL', 'OL'].includes(tag(n));
    const list = (el, indent) => [...el.children].filter((li) => tag(li) === 'LI').flatMap((li) => {
      const text = tidy([...li.childNodes].filter((n) => !isList(n)).map(raw).join(' ')).replace(/\n+/g, ' ');
      const nested = [...li.children].filter(isList).map((n) => list(n, indent + '    ')).filter(Boolean);
      return [...(text ? [`${indent}- ${text}`] : []), ...nested];
    }).join('\n');
    // Headcount and industry tags: a row of divs that each wrap one span.
    const isTagRow = (el) => el.children.length > 1
      && [...el.children].every((c) => tag(c) === 'DIV' && c.querySelector('span') && !c.querySelector(BLOCKS));
    const blocks = (el) => {
      if (isTagRow(el)) return [[...el.children].map((c) => tidy(raw(c))).filter(Boolean).join(' • ')];
      const out = [];
      let inline = '';
      const flush = () => { if (tidy(inline)) out.push(tidy(inline)); inline = ''; };
      for (const n of el.childNodes) {
        if (n.nodeType !== 1 || SKIP.includes(tag(n))) { inline += raw(n); continue; }
        if (isList(n)) { flush(); out.push(list(n, '')); }
        else if (/^H[3-6]$/.test(tag(n))) { flush(); out.push(`### ${tidy(raw(n))}`); }
        else if (n.matches(BLOCKS) || n.querySelector(BLOCKS)) { flush(); out.push(...blocks(n)); }
        else inline += raw(n);
      }
      flush();
      return out.filter(Boolean);
    };

    const header = document.querySelector('[data-testid="job-header"]');
    const h1 = header && header.querySelector('h1');
    const company = h1 && h1.querySelector('a[href*="/companies/"]');
    const apply = header && header.querySelector('a[data-testid="job_header-button-apply"]');
    const sections = [...document.querySelectorAll('section h2')]
      .filter((h) => HEADINGS.includes(norm(h.textContent)))
      .map((h) => [h.textContent.trim(), blocks(h.closest('section')).join('\n\n')])
      .filter(([, body]) => body);
    return {
      title: h1 && h1.firstElementChild ? tidy(h1.firstElementChild.textContent) : '',
      company: company ? tidy(company.textContent) : '',
      description: sections.map(([heading, body]) => `## ${heading}\n\n${body}`).join('\n\n'),
      applyUrl: apply ? apply.href : '',
    };
  }

  window.__wttjPosting = { readWttjPage };
})();
