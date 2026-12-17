import React, { useState, useEffect } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { FooterRow, HeaderRow, Heading, Helper, IconButton, Link, ModalPanel, Mono, Pill, ShowMore, TableHead, TableRow } from '../../ui'

// A Playwright board can return ~600 rows; page them client-side with the pager
// the résumé shelf and Stats logs already use.
const TEST_PAGE = 100

// ── test scrape modal ─────────────────────────────────────────────────────────
export default function TestModal({ test, onClose, showShots, setShowShots }) {
  const [limit, setLimit] = useState(TEST_PAGE)
  useEffect(() => { setLimit(TEST_PAGE) }, [test])   // a fresh run starts at page 1
  if (test.error) {
    return (
      <ModalPanel width={520} title={t`Test scrape — Error`} onClose={onClose} zIndex={60} style={{ padding: 22 }}>
        <Heading className="v2-dialogtitle" style={{ display: 'block', marginBottom: 10 }}><Trans>Test scrape — Error</Trans></Heading>
        <div style={{ fontSize: 12.5, color: 'var(--bad)' }}>{test.error}</div>
        <Pill onClick={onClose} style={{ marginTop: 16 }}><Trans>Close</Trans></Pill>
      </ModalPanel>
    )
  }
  const jobs = test.jobs || []
  const kept = test.after_filter ?? jobs.filter((j) => j.kept).length
  const rejected = test.total_rejected || 0
  const found = test.total_found ?? jobs.length
  // total_found already excludes the validation-rejected rows (company_pages/dry_run.py:
  // len(all_jobs) vs len(all_rejected)), so the four numbers add up to the rows shown.
  const passCo = typeof test.after_company_filter === 'number' ? test.after_company_filter : null
  // the run also drops jobs whose body matches a body_exclusion_phrases entry, stored as `ignored` —
  // a class the preview above doesn't count, so "kept" can exceed what's actually saved.
  const bodyExcluded = test.body_excluded_count ?? 0
  const bodyUnchecked = test.body_unchecked_count ?? 0
  const bodyPhrases = test.body_phrase_count ?? 0
  const summary = t`${found + rejected} found · ${kept} kept · ${Math.max(0, found - kept - bodyExcluded)} removed by title filter`
    + (bodyExcluded ? t` · ${bodyExcluded} would be ignored (body phrases)` : '')
    + t` · ${rejected} invalid`
    + (passCo != null && passCo !== kept ? t` · ${passCo} pass this company's filters · ${Math.max(0, passCo - kept - bodyExcluded)} removed by the global exclude list` : '')
    + (bodyUnchecked ? t` · ${bodyUnchecked} with the posting body text check skipped` : '')
  const urls = test.urls_scraped || []
  const pag = test.pagination_debug || []
  const shots = test.screenshots || []
  const jobState = (j) => {
    if (j.reason?.startsWith('[Validation]')) return { tag: t`Drop`, tagBg: 'var(--warn-soft)', tagFg: 'var(--warn)', reasonFg: 'var(--warn)', reason: j.reason.replace('[Validation] ', '') }
    // a body-phrase drop is stored as `ignored`, not filtered out of the feed; label it with the phrase that did it.
    if (j.body_excluded_by) return { tag: t`Ignored`, tagBg: 'var(--warn-soft)', tagFg: 'var(--warn)', reasonFg: 'var(--warn)', reason: j.reason || t`Body exclusion: ${j.body_excluded_by}` }
    if (j.kept) return {
      tag: t`Kept`, tagBg: 'var(--accent-soft)', tagFg: 'var(--good)', reasonFg: 'var(--muted)',
      // a kept row the body scan couldn't run on is not a promise — say so
      reason: j.reason || (bodyPhrases > 0 && j.body_checked === false ? t`posting body text check was skipped` : ''),
    }
    if (j.reason?.startsWith('[Global]')) return { tag: t`Global`, tagBg: 'var(--warn-soft)', tagFg: 'var(--warn)', reasonFg: 'var(--warn)', reason: j.reason.replace('[Global] ', '') }   // the global exclude list, not this company's filters
    return { tag: t`Out`, tagBg: 'var(--bad-soft)', tagFg: 'var(--bad)', reasonFg: 'var(--bad)', reason: j.reason || '' }
  }
  return (
    <ModalPanel width={840} title={t`Test scrape — ${test.company}`} onClose={onClose} zIndex={60} style={{ maxHeight: 660, overflow: 'hidden' }}>
        <HeaderRow variant="compact" align="center" style={{ gap: 10 }}>
          <Heading className="v2-dialogtitle"><Trans>Test scrape — {test.company}</Trans></Heading>
          {shots.length > 0 && (
            <Pill size="sm" on={showShots} onClick={() => setShowShots((v) => !v)} style={{ marginLeft: 'auto' }}><Trans>{showShots ? t`Hide` : t`Show`} screenshots</Trans></Pill>
          )}
          <IconButton onClick={onClose} title={t`Close`} style={{ marginLeft: shots.length ? 0 : 'auto' }}>✕</IconButton>
        </HeaderRow>

        <HeaderRow align="stretch" pad="9px 22px" bg="page" soft style={{ flexDirection: 'column', gap: 2 }}>
          <Helper><Trans>URLs scraped · {urls.length}</Trans></Helper>
          {urls.map((u, i) => <Helper key={i} size="xs" mono style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{u}</Helper>)}
          {(test.include_expr || (test.exclude_keywords || []).length > 0) && (
            <span style={{ fontSize: 11, color: 'var(--text-2)' }}>
              {test.include_expr && <><Trans>Include</Trans> <span style={{ fontFamily: 'var(--mono)', fontSize: 10, background: 'var(--surface-2)', padding: '1px 5px', borderRadius: 'var(--radius-inline)' }}>{test.include_expr}</span> </>}
              {(test.exclude_keywords || []).length > 0 && <><Trans>· Exclude</Trans> <span style={{ fontFamily: 'var(--mono)', fontSize: 10, background: 'var(--surface-2)', padding: '1px 5px', borderRadius: 'var(--radius-inline)' }}>{test.exclude_keywords.join(', ')}</span></>}
            </span>
          )}
        </HeaderRow>

        {showShots && shots.length > 0 && (
          <HeaderRow align="stretch" pad="11px 22px" bg="page" soft style={{ flexDirection: 'column', gap: 8, maxHeight: 280, overflow: 'auto' }}>
            {shots.map((s, i) => (
              <div key={i}>
                <Helper size="xs" mono>{s.url}</Helper>
                <img src={`data:image/png;base64,${s.data}`} alt="" style={{ width: '100%', border: '1px solid var(--line)', borderRadius: 'var(--radius-cell)', marginTop: 4 }} />
              </div>
            ))}
          </HeaderRow>
        )}

        {pag.length > 0 && (
          <HeaderRow align="stretch" pad="10px 22px" bg="recessed" soft style={{ flexDirection: 'column', gap: 3 }}>
            {/* ui: keep — the debug band's head is accent at weight 600; Label is --label-ink at 400 */}
            <span style={{ fontSize: 10, letterSpacing: '.13em', textTransform: 'uppercase', color: 'var(--accent)', fontWeight: 600 }}><Trans>Page-by-page details</Trans></span>
            {pag.map((p, i) => (
              <span key={i} style={{ fontSize: 11, color: p.clicked ? 'var(--good)' : 'var(--bad)' }}><Trans>Page {p.page} · {p.clicked ? t`Clicked ${p.clicked_via?.selector || ''} — ${p.clicked_via?.text || ''}` : t`No next button found`}</Trans></span>
            ))}
          </HeaderRow>
        )}

        <div className="v2-scroll" style={{ flex: 1, overflow: 'auto', minHeight: 0 }}>
          <TableHead style={{ position: 'sticky', top: 0, zIndex: 2 }}>
            <span style={{ flex: '0 0 30px' }}>#</span>
            <span style={{ flex: 1, minWidth: 0 }}><Trans>Title</Trans></span>
            <span style={{ flex: '0 0 62px' }}><Trans>Status</Trans></span>
            <span style={{ flex: '0 0 260px' }}><Trans>Reason</Trans></span>
            <span style={{ flex: '0 0 40px', textAlign: 'right' }}><Trans>Link</Trans></span>
          </TableHead>
          {jobs.slice(0, limit).map((j, i) => {
            const st = jobState(j)
            return (
              <TableRow key={i} height={32} pad="0 22px">
                <Mono size="sm" tone="muted" style={{ flex: '0 0 30px' }}>{i + 1}</Mono>
                <span title={j.title} style={{ flex: 1, minWidth: 0, fontSize: 12, color: j.kept ? 'var(--text)' : 'var(--muted)', textDecoration: j.kept ? 'none' : 'line-through', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', paddingRight: 10 }}>{j.title}</span>
                {/* ui: keep — the test row's kept/dropped tag (9.5 · pad 2 7, tinted from `st`); Tag is 10/pad 2 8 */}
                <span style={{ flex: '0 0 62px' }}><span style={{ fontSize: 9.5, letterSpacing: '.06em', textTransform: 'uppercase', padding: '2px 7px', borderRadius: 'var(--radius-control)', background: st.tagBg, color: st.tagFg }}>{st.tag}</span></span>
                <span title={st.reason} style={{ flex: '0 0 260px', fontSize: 11, color: st.reasonFg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', paddingRight: 10 }}>{st.reason}</span>
                {/* Link takes `rel`, so the ↗ isn't a hand-written anchor; it keeps the row's own 11px glyph size */}
                <span style={{ flex: '0 0 40px', textAlign: 'right' }}><Link href={j.url} target="_blank" rel="noopener noreferrer" style={{ fontSize: 11, fontWeight: 400, lineHeight: 'inherit' }}>↗</Link></span>
              </TableRow>
            )
          })}
          {jobs.length > limit && <ShowMore n={Math.min(TEST_PAGE, jobs.length - limit)} onClick={() => setLimit((n) => n + TEST_PAGE)} />}
          {jobs.length === 0 && <div style={{ textAlign: 'center', padding: 32, color: 'var(--muted)', fontSize: 12.5 }}><Trans>No job links found on this page.</Trans></div>}
        </div>

        <FooterRow variant="compact" bg="page" style={{ flex: '0 0 auto' }}>
          <span style={{ fontSize: 11.5, color: 'var(--text-2)' }}>{summary}{jobs.length > limit ? t` · showing the first ${limit}` : ''}</span>
          <Pill onClick={onClose} style={{ marginLeft: 'auto' }}><Trans>Close</Trans></Pill>
        </FooterRow>
    </ModalPanel>
  )
}
