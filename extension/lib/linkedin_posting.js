// Pure, no DOM. Reads one posting out of the visible text of a LinkedIn jobs page.
// LinkedIn's class names are generated, so the section headings are the only stable landmarks.
(function () {
  const norm = (s) => s.replace(/[’‘]/g, "'").replace(/\s+/g, ' ').trim().toLowerCase();

  const JOB_HEADINGS = ['about the job', "à propos de l'offre d'emploi"];
  const COMPANY_HEADINGS = ['about the company', "à propos de l'entreprise"];
  const FOLLOWERS = /^[\d\s.,]+[km]?\s*(followers?|abonnés?)$/;
  const FOLLOW_BUTTON = /^\+?\s*(follow|following|suivre|suivi)$/;
  // LinkedIn's own blocks between the posting and the company section.
  const JOB_END = /^(accéder aux données de recrutement|niveau d'expérience des candidats|niveau de formation des candidats|activez premium|essayez premium|try premium|reactivate premium|applicant seniority level|applicant education level)/;
  const COMPANY_END = /^(aimeriez-vous travailler avec nous|interested in working with us|voir plus$|show more$)/;
  // The "… more" link that closes a folded text.
  const FOLD = /^(…|\.\.\.)\s*(plus|more)?$/;

  const tidy = (lines) => lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();

  // A posting can have its own "About the company" heading. LinkedIn's is the one followed by
  // the company name and its follower count.
  function findCompany(lines) {
    for (let i = lines.length - 1; i >= 0; i--) {
      if (!COMPANY_HEADINGS.includes(norm(lines[i]))) continue;
      const next = lines.slice(i + 1).map((l) => l.trim()).filter(Boolean).slice(0, 4);
      if (next.findIndex((l) => FOLLOWERS.test(norm(l))) > 0) return { at: i, name: next[0] };
    }
    return null;
  }

  function companyText(lines) {
    const kept = [];
    for (const raw of lines) {
      const n = norm(raw);
      if (COMPANY_END.test(n) || FOLD.test(n)) break;
      if (!FOLLOWERS.test(n) && !FOLLOW_BUTTON.test(n)) kept.push(raw.trim());
    }
    // Industry, size and headcount come one per line with a bullet line between them.
    return tidy(kept).replace(/\s*\n•\n\s*/g, ' • ');
  }

  // { company, description }: each is '' when the page does not show it.
  function parseLinkedInPosting(text) {
    const lines = (text || '').split('\n');
    const co = findCompany(lines);
    const start = lines.findIndex((l) => JOB_HEADINGS.includes(norm(l)));
    if (start < 0) return { company: co ? co.name : '', description: '' };

    let end = co && co.at > start ? co.at : lines.length;
    for (let i = start + 1; i < end; i++) if (JOB_END.test(norm(lines[i]))) { end = i; break; }
    const job = tidy(lines.slice(start + 1, end).filter((l) => !FOLD.test(norm(l))));
    const parts = [];
    if (job) parts.push(`## ${lines[start].trim()}\n\n${job}`);
    if (job && co) parts.push(`## ${lines[co.at].trim()}\n\n${companyText(lines.slice(co.at + 1))}`);
    return { company: co ? co.name : '', description: parts.join('\n\n') };
  }

  window.__linkedinPosting = { parseLinkedInPosting };
})();
