import { t } from '@lingui/core/macro'

// ATS + tier chip colors live in theme.css (.cc-*) so they flip with dark mode.
const ATS_SLUGS = new Set(['greenhouse', 'workday', 'lever', 'ashby', 'phenom', 'oraclehcm', 'smartrecruiters', 'rippling', 'amazon', 'eightfold', 'talentbrew', 'meta', 'google', 'uber'])
export const atsShort = (detected) => (detected || 'Generic')
  .replace(' API', '').replace(' AJAX', '').replace(' (Playwright)', '').replace(' Careers', '')
export const atsSlug = (short) => { const s = (short || 'generic').toLowerCase().replace(/[^a-z0-9]/g, ''); return 'cc-' + (ATS_SLUGS.has(s) ? s : 'generic') }
export const atsId = (short) => (short || 'generic').toLowerCase().replace(/[^a-z0-9]/g, '')   // telemetry: 'Oracle HCM' -> 'oraclehcm'

// client-side ATS detection (mirror of backend detect, for live editor chips)
const hostMatches = (url, ...domains) => {
  let host; try { host = new URL(url).hostname.toLowerCase() } catch { return false }
  return domains.some((d) => d && (host === d || host.endsWith('.' + d)))
}
const pathHas = (url, ...needles) => {
  let p; try { p = new URL(url).pathname.toLowerCase() } catch { return false }
  return needles.some((n) => n && p.includes(n))
}
// Mirrors backend/scraper/ats/registry.py (HANDLERS order and the ats/*.is_* predicates)
// so the live chip in the drawer/add modal agrees with the row chip the backend computes.
export const detectAts = (url) => {
  if (!url) return 'Generic'
  if (url.toUpperCase().startsWith('POST|')) return 'Phenom'
  if (url.toLowerCase().includes('/search-jobs/results?')) return 'TalentBrew'
  // oracle_hcm.is_oracle_hcm: exact hcmUI path, or /sites/ + /jobs anywhere in the
  // URL (hash included) on an oraclecloud.com host or careers.oracle.com
  
  if (url.includes('oraclecloud.com/hcmUI/CandidateExperience')) return t`Oracle HCM`
  if (url.includes('/sites/') && url.includes('/jobs') && hostMatches(url, 'oraclecloud.com', 'careers.oracle.com')) return t`Oracle HCM`
  if (url.toLowerCase().includes(t`jobs.lever.co/`)) return 'Lever'
  if (url.toLowerCase().includes('/search-jobs/results?')) return 'TalentBrew'
  if (hostMatches(url, 'myworkdayjobs.com')) return 'Workday'
  if (hostMatches(url, 'jobs.ashbyhq.com')) return 'Ashby'
  if (hostMatches(url, 'greenhouse.io')) return 'Greenhouse'
  if (hostMatches(url, 'ats.rippling.com') || (hostMatches(url, 'rippling.com') && pathHas(url, '/careers'))) return 'Rippling'
  if (hostMatches(url, 'jobs.smartrecruiters.com', 'careers.smartrecruiters.com', 'api.smartrecruiters.com')) return 'SmartRecruiters'
  // amazon.is_amazon: an amazon.jobs host with /search in the path
  if (hostMatches(url, 'amazon.jobs') && pathHas(url, '/search')) return 'Amazon'
  // uber.is_uber: jobs.uber.com's job search, or the old uber.com careers list (not one posting)
  if (hostMatches(url, 'jobs.uber.com') && /^\/([a-z]{2}(-[a-z]{2})?\/)?jobs\/?$/i.test(new URL(url).pathname)) return 'Uber'
  if (hostMatches(url, 'uber.com') && pathHas(url, '/careers/list') && !/\/careers\/list\/\d+/.test(new URL(url).pathname)) return 'Uber'
  if (hostMatches(url, 'metacareers.com')) return 'Meta'
  if (url.toLowerCase().includes(t`google.com/about/careers`)) return 'Google'
  return 'Generic'
}
