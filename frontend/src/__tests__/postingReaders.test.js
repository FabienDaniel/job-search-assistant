import { describe, it, expect, afterEach } from 'vitest'
import '../../../extension/lib/linkedin_posting.js'
import '../../../extension/lib/wttj_posting.js'
import '../../../extension/lib/posting_readers.js'

const { readerFor } = window.__postingReaders
const JOB_URL = 'https://www.welcometothejungle.com/fr/companies/hugging-face/jobs/open-source-machine-learning-engineer_paris_iu62f372'

// Trimmed from the real page behind JOB_URL.
const page = ({ company, missions, profile, hiring, workplace }) => `
<nav><button>Trouver un job</button></nav>
<section data-testid="job-header"><a href="/fr/companies/hugging-face"><img></a>
  <h1><span>Open-Source Machine Learning Engineer</span> <span><a href="/fr/companies/hugging-face">Hugging Face</a></span></h1>
  <button data-testid="job_header-button-save">Enregistrer</button>
  <a data-testid="job_header-button-apply" href="https://apply.workable.com/huggingface/j/81B46579FE/">Postuler</a></section>
<section data-testid="job-skills"><h3>Skills</h3><div>GitHub</div></section>
<section><div><div><div><svg><title>icon</title></svg></div><h2>${company}</h2></div>
  <div><div><svg></svg><span>667 collaborateurs</span></div><div><span>Software</span></div></div></div>
  <div><h3>L'avis de Welcome</h3><div><p>Large language models.
 

To combat this, a platform.</p></div><button>Voir plus</button></div></section>
<section><div><h2>${missions}</h2></div><div><ul><li>Improve the ecosystem</li><li><strong>Work</strong> on libraries<ul><li>Transformers</li></ul></li></ul>
  <h3>Benefits</h3><ul><li>Equity</li></ul></div></section>
<section><h2>${profile}</h2><div>Strong Python<br>skills</div></section>
<section><h2>${hiring}</h2><div><p>Send a cover letter</p></div></section>
<section><h2>${workplace}</h2><a href="https://maps.google.com">Paris</a></section>
<section><h2>Similar jobs</h2><p>Other job</p></section>`

const FR = { company: 'Votre nouvelle entreprise', missions: 'Vos missions au quotidien', profile: 'Ce que l’on cherche', hiring: 'Nos étapes de recrutement', workplace: 'Le lieu de travail' }
const EN = { company: "You'll be part of", missions: "You'll be working on", profile: "We're looking for", hiring: 'How we hire', workplace: 'The workplace' }

const read = () => { const r = readerFor(JOB_URL); return r.parse(r.page()) }

afterEach(() => { document.body.innerHTML = '' })

describe('readerFor', () => {
  it.each([
    [JOB_URL, 'wttj'],
    [JOB_URL.replace('/fr/', '/en/') + '?q=ml', 'wttj'],
    ['https://www.linkedin.com/jobs/view/4468231906/', 'linkedin'],
    ['https://www.linkedin.com/jobs/search-results/?currentJobId=4468231906', 'linkedin'],
    ['https://www.linkedin.com/in/someone/', undefined],
    ['https://www.welcometothejungle.com/fr/companies/hugging-face', undefined],
    ['https://www.welcometothejungle.com/fr/companies/hugging-face/jobs', undefined],
    ['https://evilwelcometothejungle.com/fr/companies/a/jobs/b', undefined],
    ['https://jobs.lever.co/acme/1', undefined],
    ['', undefined],
  ])('%s → %s', (url, key) => { expect(readerFor(url)?.key).toBe(key) })
})

describe('the Welcome to the Jungle reader', () => {
  it.each([['French', FR], ['English', EN]])('keeps the header and the posting sections of a %s page', (_, h) => {
    document.body.innerHTML = page(h)
    expect(read()).toEqual({
      title: 'Open-Source Machine Learning Engineer',
      company: 'Hugging Face',
      applyUrl: 'https://apply.workable.com/huggingface/j/81B46579FE/',
      description: [
        `## ${h.company}`, '667 collaborateurs • Software', "### L'avis de Welcome", 'Large language models.', 'To combat this, a platform.',
        `## ${h.missions}`, '- Improve the ecosystem\n- Work on libraries\n    - Transformers', '### Benefits', '- Equity',
        `## ${h.profile}`, 'Strong Python\nskills',
        `## ${h.hiring}`, 'Send a cover letter',
      ].join('\n\n'),
    })
  })

  it('works when serialized, as the extension runs it in the tab', () => {
    document.body.innerHTML = page(FR)
    const alone = new Function(`return (${readerFor(JOB_URL).page.toString()})()`)
    expect(alone()).toEqual(read())
  })

  it('returns empty fields rather than the whole page when the layout is unknown', () => {
    document.body.innerHTML = '<main><h1>Job</h1><section><h2>Autre</h2><p>Text</p></section></main>'
    expect(read()).toEqual({ title: '', company: '', description: '', applyUrl: '' })
  })

  it('gives no employer link when applying opens a form on the site', () => {
    document.body.innerHTML = page(FR).replace(/<a data-testid="job_header-button-apply".*?<\/a>/, '<button data-testid="job_header-button-apply">Postuler</button>')
    expect(read().applyUrl).toBe('')
  })
})
