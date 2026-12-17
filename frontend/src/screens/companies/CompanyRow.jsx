import React from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useNavigate } from 'react-router-dom'
import { Check, Dot, FlaskGlyph, Helper, IconButton, Menu, MenuItem, Pill, Row, Spinner, Tag } from '../../ui'
import { ago, warnTextOf, isAlarming, tierKey, tierSlug, tierLabel } from './format'
import { atsShort, atsSlug, detectAts } from './ats'

const fitColor = (f) => (f == null ? 'var(--muted)' : f >= 80 ? 'var(--good)' : f >= 65 ? 'var(--text-2)' : 'var(--warn)')

// Width of the tickbox column, shared with the table head. It is kept when the boxes are off, so the other columns never move.
export const TICK_W = 28
// Column widths, shared with the table head so both line up. Each basis is what the column needs on a
// narrow pane. The grow factors spread the spare width of a wide one instead of giving it all to Health.
export const COL = {
  company: '1.6 1 118px', tier: '.3 0 62px', health: '1.2 1 170px', resumes: '.6 0 198px', ats: '.5 0 108px',
  open: '.8 0 74px', apps: '.6 0 46px', fit: '.6 0 48px', status: '.6 0 88px', actions: '0 0 190px',
}

// ── one company in the table ─────────────────────────────────────────────────
// `cols` is the set of columns the pane is wide enough for, shared with the table head.
export default function CompanyRow({ c, cols, showTick, health: h, resumeLine: rn, downReason, scraping, testing, testBusy, menuOpen, onMenu, onOpen, onPatch, onHide, onRun, onTest, onDelete }) {
  const navigate = useNavigate()
  const { showResumes, showAts, showFit, showApps, healthMin } = cols
  const urls = c.scrape_urls || []
  const firstAts = urls.length ? atsShort(c.detected_scrape_types?.[urls[0]]) : 'Generic'
  const aliases = c.aliases || []
  return (
    <Row flush divider onClick={() => onOpen(c)} className="v2-crow"
      style={{ gap: 0, padding: '0 30px 0 24px' }}>
      {/* shown / hidden. Clicks and keys stop here, or the row would open the drawer. */}
      <span style={{ flex: `0 0 ${TICK_W}px`, display: 'flex', alignItems: 'center' }} onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { if (e.key !== 'Escape') e.stopPropagation() }}>
        {showTick && <Check checked={!c.hidden} onChange={(shown) => onHide(c, !shown)} ariaLabel={t`Show ${c.name} in the list`}
          title={c.hidden ? t`Hidden. Tick to show it in the list again; it stays inactive.` : t`Untick to hide it from the list and stop scraping it`} />}
      </span>
      {/* company */}
      <span style={{ flex: COL.company, minWidth: 118, display: 'flex', alignItems: 'center', gap: 7, paddingRight: 10 }}>
        {isAlarming(c, downReason) && <span title={t`Needs attention — ${warnTextOf(c, downReason)}`} style={{ flex: '0 0 auto', fontSize: 11, color: c.last_error ? 'var(--bad)' : 'var(--warn)' }}>▲</span>}
        <span title={c.h1b_lca_count ? (c.h1b_approval_rate ? t`${c.name} · ${c.h1b_lca_count} H-1B filings, ${c.h1b_approval_rate}% approved. Used for each job's H-1B verdict.` : t`${c.name} · ${c.h1b_lca_count} H-1B filings. Used for each job's H-1B verdict.`) : c.name} style={{ flex: '0 1 auto', minWidth: 0, fontSize: 13, fontWeight: 500, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', ...(c.hidden ? { color: 'var(--muted)' } : null) }}>{c.name}</span>
        {/* ui: keep — the “+N aliases” count badge: 9.5 on --surface-2, pad 1 5; Tag is 10/pad 2 8 uppercase */}
        {aliases.length > 0 && <span title={t`Also scraped as ${aliases.join(', ')}`} style={{ flex: '0 0 auto', position: 'relative', top: 1, fontSize: 9.5, padding: '1px 5px', borderRadius: 'var(--radius-control)', background: 'var(--surface-2)', color: 'var(--muted)', whiteSpace: 'nowrap' }}>+{aliases.length}</span>}
      </span>
      {/* tier */}
      <span style={{ flex: COL.tier }}>
        <Tag tone="none" className={tierSlug(tierKey(c))}>{tierLabel(c.tier)}</Tag>
      </span>
      {/* health */}
      <span style={{ flex: COL.health, minWidth: healthMin, display: 'flex', alignItems: 'center', gap: 7, paddingRight: 10 }}>
        <Dot style={{ background: h.dot }} />
        <span title={c.last_error || downReason || (c.active ? t`Last successful run ${ago(c.last_scraped_at)}` : t`Inactive — jobs already found are kept`)} style={{ flex: 1, minWidth: 0, fontSize: 12, color: h.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{h.text}</span>
      </span>
      {/* résumés */}
      {showResumes && <Helper title={rn || t`Scored against your default résumé from Settings`} style={{ flex: COL.resumes, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', paddingRight: 10, ...(rn ? { color: 'var(--text-2)' } : null) }}>{rn || t`Default`}</Helper>}
      {/* ats */}
      {showAts && <span style={{ flex: COL.ats, display: 'flex', alignItems: 'center', gap: 6, paddingRight: 10 }}>
        {urls.length > 0 && <span className={atsSlug(firstAts)} title={[...urls.map((u) => `${detectAts(u)} · ${u}`), t`MyVisaJobs company id · ${c.h1b_slug || 'auto-detected'}`].join('\n')} style={{ flex: '0 0 auto', fontFamily: 'var(--mono)', fontSize: 9.5, letterSpacing: '.05em', textTransform: 'uppercase', padding: '2px 7px', borderRadius: 'var(--radius-control)', whiteSpace: 'nowrap' }}>{firstAts}</span>}
        {urls.length > 1 && <Helper size="xs" title={urls.join('\n')} style={{ flex: '0 0 auto' }}>+{urls.length - 1}</Helper>}
        {urls.length === 0 && <Helper>—</Helper>}
      </span>}
      {/* open · 7d */}
      <Helper mono title={t`${c.open_jobs || 0} open roles from ${c.name} in the Job Feed · ${c.open_jobs_week || 0} found in the last 7 days — everything discovered, including titles the filters rejected`} style={{ flex: COL.open, textAlign: 'right', paddingRight: 10, ...(c.open_jobs ? { color: 'var(--text-2)' } : null) }}>
        {c.open_jobs || 0}<span style={{ color: c.open_jobs_week ? 'var(--good)' : 'var(--muted)' }}> +{c.open_jobs_week || 0}</span>
      </Helper>
      {/* apps */}
      {showApps && <Helper mono style={{ flex: COL.apps, textAlign: 'right', paddingRight: 10, ...(c.application_count ? { color: 'var(--text-2)' } : null) }}>{c.application_count || '·'}</Helper>}
      {/* fit */}
      {showFit && <span title={c.avg_fit == null ? t`No scored roles yet` : t`Average fit ${c.avg_fit} across this company's scored roles`} style={{ flex: COL.fit, textAlign: 'right', paddingRight: 14, fontFamily: 'var(--mono)', fontSize: 11.5, color: fitColor(c.avg_fit) }}>{c.avg_fit == null ? '–' : c.avg_fit}</span>}
      {/* status */}
      <span style={{ flex: COL.status, display: 'flex', justifyContent: 'center' }}>
        {/* round 7 #16: `xs`, the size Run/Test beside it already are —
            `sm` is a 26px box against their 25 and read as taller */}
        <Pill size="xs" on={c.active} onClick={(e) => { e.stopPropagation(); onPatch(c.id, { active: !c.active }) }}
          title={c.active ? t`Click to pause scraping` : c.hidden ? t`Click to resume scraping and show it in the list again` : t`Click to resume scraping`}>{c.active ? t`Active` : t`Inactive`}</Pill>
      </span>
      {/* actions: pinned to the right edge of the scroller so the ⋯ stays reachable when the row is wider than the pane at 1024px */}
      {/* position:sticky makes this cell its own stacking context, trapping the menu's z-index 40 inside it;
          raise the cell itself while its menu is open: 28 clears the sticky head (3)/rows, stays under drawer (29/30). */}
      <span className="v2-cactions" style={{ flex: COL.actions, display: 'flex', alignSelf: 'stretch', alignItems: 'center', justifyContent: 'flex-end', gap: 4, position: 'sticky', right: 0, paddingLeft: 8, zIndex: menuOpen ? 28 : undefined }} onClick={(e) => e.stopPropagation()}>
        <Pill size="xs" line="inherit" disabled={testBusy} onClick={() => onRun(c.id)}
          title={testBusy ? t`A test is already running` : scraping === 'waiting' ? t`Queued: another scrape is running, this one starts when it finishes` : t`Scrape this company now`}>
          {scraping
            ? <Spinner />
            : <span style={{ fontSize: 11 }}>↻</span>}
          {scraping === 'waiting' ? t`Waiting` : scraping ? t`Running` : t`Run`}
        </Pill>
        {/* the running test names itself; every other pill goes quiet, so the running one keeps full opacity while un-clickable */}
        <Pill size="xs" line="inherit" on={testing} disabled={testBusy} onClick={() => onTest(c.id)}
          style={testing ? { opacity: 1 } : undefined}
          title={testing ? t`Reading the board — nothing is saved` : testBusy ? t`A test is already running` : t`Preview run — shows what would be kept, saves nothing`}>
          {testing ? <Spinner color="var(--spinner-on-ink)" /> : <FlaskGlyph size={11} />}{testing ? t`Testing…` : t`Test`}
        </Pill>
        <IconButton size={25} line="inherit" on={menuOpen} onClick={() => onMenu(!menuOpen)}
          title={t`More actions`} ariaExpanded={menuOpen} ariaHaspopup="menu">⋯</IconButton>
        {menuOpen && (
          <Menu ariaLabel={t`${c.name} actions`} onDismiss={() => onMenu(false)} style={{ position: 'absolute', top: '100%', right: 0, zIndex: 40, marginTop: 4, width: 236, textAlign: 'left' }}>
            <MenuItem icon="✎" onClick={() => { onMenu(false); onOpen(c) }}><Trans>Edit config</Trans></MenuItem>
            {urls.length > 0 && <MenuItem icon="↗" onClick={() => { onMenu(false); urls.forEach((u) => window.open(u, '_blank', 'noopener,noreferrer')) }}>{urls.length > 1 ? t`Open ${urls.length} career pages` : t`Open career page`}</MenuItem>}
            <MenuItem icon="☰" href={`/feed?company=${encodeURIComponent(c.name)}`}
              onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return; e.preventDefault(); onMenu(false); navigate(`/feed?company=${encodeURIComponent(c.name)}`) }}><Trans>View jobs in feed</Trans></MenuItem>
            <MenuItem danger icon="✕" onClick={() => { onMenu(false); onDelete(c) }}><Trans>Delete company</Trans></MenuItem>
          </Menu>
        )}
      </span>
    </Row>
  )
}
