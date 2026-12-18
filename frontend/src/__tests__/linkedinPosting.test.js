import { describe, it, expect } from 'vitest'
import '../../../extension/lib/linkedin_posting.js'

const parse = (text) => window.__linkedinPosting.parseLinkedInPosting(text)

const page = ({ job, company, fold, ad, follow, followers, noise }) => `74 results

Other Job
Other Co

${job}
About Acme

We build things.
Second line
${noise}

109%

${company}

Acme

${followers}

${follow}

Biotech

 •\u0020

51-200

Acme is a company.
${fold}

${ad}

Members who share…`

const FR = page({
  job: 'À propos de l’offre d’emploi', company: 'À propos de l’entreprise', fold: '… plus', follow: 'Suivre',
  ad: 'Aimeriez-vous travailler avec nous à l’avenir ?', followers: '11\u202f827 abonnés', noise: 'Accéder aux données de recrutement sur Acme',
})
const EN = page({
  job: 'About the job', company: 'About the company', fold: '… more', follow: 'Follow',
  ad: 'Interested in working with us in the future?', followers: '11,827 followers', noise: 'Try Premium for free',
})

describe('parseLinkedInPosting', () => {
  it.each([['French', FR, 'À propos de l’offre d’emploi', 'À propos de l’entreprise'], ['English', EN, 'About the job', 'About the company']])(
    'keeps only the job and company sections of a %s page', (_, text, job, company) => {
      expect(parse(text)).toEqual({
        company: 'Acme',
        description: `## ${job}\n\nAbout Acme\n\nWe build things.\nSecond line\n\n## ${company}\n\nAcme\n\nBiotech • 51-200\n\nAcme is a company.`,
      })
    })

  it('does not stop at a company heading inside the posting', () => {
    const { description } = parse(EN.replace('Second line', 'About the company\nWe are small.'))
    expect(description).toContain('We are small.')
    expect(description).toContain('Acme is a company.')
  })

  it('keeps the posting when the company section is not on the page', () => {
    expect(parse('About the job\nWe build things.')).toEqual({ company: '', description: '## About the job\n\nWe build things.' })
  })

  it('returns nothing rather than the whole page when no heading is known', () => {
    expect(parse('74 results\nOther Job')).toEqual({ company: '', description: '' })
  })
})
