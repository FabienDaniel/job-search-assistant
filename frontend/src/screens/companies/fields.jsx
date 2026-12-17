import React from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { DashedAdd, Input, Pill, Segmented } from '../../ui'
import { tierLabel } from './format'
import { atsSlug, detectAts } from './ats'

export const DEPTHS = [
  { id: 'off', label: t`Off`, hint: t`New jobs are stored unscored` },
  { id: 'light', label: t`Light`, hint: t`Scores only, no report` },
  { id: 'full', label: t`Full`, hint: t`Full report with keywords and requirements` },
]
export const TIER_BTNS = [{ v: 1, label: tierLabel(1) }, { v: 2, label: tierLabel(2) }, { v: 3, label: tierLabel(3) }, { v: null, label: t`None` }]

export const fieldLabel = { fontSize: 11.5, fontWeight: 500, color: 'var(--text)' }

// ── URL list editor (drawer + add) ───────────────────────────────────────────
export function UrlEditor({ urls, onChange }) {
  const set = (i, v) => { const u = [...urls]; u[i] = v; onChange(u) }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {urls.map((u, i) => {
        return (
          <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
            <span className={atsSlug(detectAts(u))} style={{ flex: '0 0 auto', fontFamily: 'var(--mono)', fontSize: 9.5, letterSpacing: '.05em', textTransform: 'uppercase', padding: '3px 8px', borderRadius: 'var(--radius-control)', whiteSpace: 'nowrap' }}>{detectAts(u)}</span>
            <Input value={u} onChange={(v) => set(i, v)} placeholder="https://boards.greenhouse.io/company"
              mono ariaLabel={t`Career page URL`} style={{ flex: 1, minWidth: 0 }} />
            {/* ui: keep — bare ✕ glyph, no IconButton box */}
            <span title={t`Remove this URL`} onClick={() => onChange(urls.filter((_, j) => j !== i))} className="v2-hover-bad v2-hover-bad-text"
              style={{ flex: '0 0 auto', fontSize: 11, color: 'var(--muted)', cursor: 'pointer', padding: 2, borderRadius: 'var(--radius-inline)' }}>✕</span>
          </div>
        )
      })}
      <DashedAdd onClick={() => onChange([...urls, ''])}><Trans>+ Add another career page</Trans></DashedAdd>
    </div>
  )
}

// `opts` keeps this screen's two shapes — DEPTHS keys on `id`, TIER_BTNS on `v` — so the
// three call sites don't need to change; cells render via the Segmented primitive.
export const Seg = ({ opts, value, onPick, valueKey = 'id' }) => (
  <Segmented value={value} onChange={onPick}
    options={opts.map((o) => ({ value: o[valueKey] !== undefined ? o[valueKey] : o.v, label: o.label, hint: o.hint }))} />
)

export const ResumeChips = ({ resumes, personaPopulated, selected, toggle }) => (
  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
    {resumes.map((r) => {
      const on = selected.includes(r.id)
      return <Pill key={r.id} size="sm" on={on} onClick={() => toggle(r.id)}>{r.name}</Pill>
    })}
    {personaPopulated && (() => { const on = selected.includes('persona'); return (
      <Pill size="sm" on={on} onClick={() => toggle('persona')}><Trans>Persona</Trans></Pill>
    ) })()}
  </div>
)
