import React, { useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import api from '../../api'
import { track } from '../../telemetry'
import { Button, FooterRow, HeaderRow, Heading, Helper, Input, Label, ModalPanel, Segmented } from '../../ui'
import { errSuffix } from './format'
import { atsSlug, atsId, detectAts } from './ats'
import { DEPTHS, TIER_BTNS, Seg, ResumeChips } from './fields'

// ── add modal ─────────────────────────────────────────────────────────────────
export default function AddModal({ onClose, resumes, personaPopulated, onCreated, pushToast }) {
  const [url, setUrl] = useState('')
  const [name, setName] = useState('')
  const [aliases, setAliases] = useState('')
  const [tier, setTier] = useState(2)
  const [interval, setIntervalV] = useState('')
  const [selected, setSelected] = useState([])
  const [depth, setDepth] = useState('light')
  const [saving, setSaving] = useState(false)
  const ats = detectAts(url)
  const known = ats !== 'Generic'
  const atsNote = !url ? t`The ATS is detected once you paste a URL.`
    : known ? t`Jobs are read from the board's API, so no page settings are needed.`
      : t`Unknown job board. The page is read as HTML. If no jobs are found, set a wait-for selector in the company settings.`
  const selNames = [...resumes.filter((r) => selected.includes(r.id)).map((r) => r.name), ...(selected.includes('persona') ? ['Persona'] : [])]
  const scoreNote = depth === 'off' ? t`New jobs arrive unscored — you can score them by hand from the feed.`
    : t`New jobs are scored against ${selNames.length ? selNames.join(', ') : t`your default résumé from Settings`} as they arrive.`
  const toggle = (id) => setSelected((s) => s.includes(id) ? s.filter((x) => x !== id) : [...s, id])

  const save = async () => {
    if (saving) return
    if (!name.trim()) { pushToast({ kind: 'error', msg: t`Company name is required` }); return }
    setSaving(true)
    try {
      await api.post('/companies', {
        name: name.trim(),
        aliases: aliases.split(',').map((s) => s.trim()).filter(Boolean),
        scrape_urls: url.trim() ? [url.trim()] : [],
        tier, scrape_interval_minutes: interval === '' ? null : parseInt(interval) || null,
        selected_resume_ids: selected, auto_scoring_depth: depth,
      })
      track('company_added', { ats: atsId(ats) })
      onCreated(name.trim()); onClose()
    } catch (e) {
      pushToast({ kind: 'error', msg: t`Could not add company` + errSuffix(e) })
      setSaving(false)
    }
  }

  return (
    <ModalPanel width={520} title={t`Add company`} onClose={onClose} zIndex={60} style={{ overflow: 'hidden' }}>
        <HeaderRow align="stretch" style={{ flexDirection: 'column', gap: 3 }}>
          <Heading className="v2-dialogtitle"><Trans>Add company</Trans></Heading>
          <Helper><Trans>Paste a careers URL — the ATS is read from it.</Trans></Helper>
        </HeaderRow>
        <div className="v2-scroll" style={{ padding: '15px 22px', display: 'flex', flexDirection: 'column', gap: 12, maxHeight: 470, overflow: 'auto' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <Label><Trans>Career page URL</Trans></Label>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
              {/* ui: keep — the ATS badge: mono 9.5/.05em/pad 3 8 painted by its cc-* class; Tag is 10/.06em/pad 2 8 */}
              <span className={url ? atsSlug(ats) : undefined} style={{ flex: '0 0 auto', fontFamily: 'var(--mono)', fontSize: 9.5, letterSpacing: '.05em', textTransform: 'uppercase', padding: '3px 8px', borderRadius: 'var(--radius-control)', background: url ? undefined : 'var(--surface-2)', color: url ? undefined : 'var(--muted)', whiteSpace: 'nowrap' }}>{url ? ats : '—'}</span>
              <Input value={url} onChange={setUrl} placeholder="https://boards.greenhouse.io/acme" mono ariaLabel={t`Career page URL`} style={{ flex: 1, minWidth: 0 }} />
            </div>
            <Helper style={{ ...(url && !known ? { color: 'var(--warn)' } : null) }}>{atsNote}</Helper>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 9 }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Label><Trans>Company name</Trans></Label>
              <Input value={name} onChange={setName} placeholder={t`Acme`} ariaLabel={t`Company name`} />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Label><Trans>Aliases</Trans></Label>
              <Input value={aliases} onChange={setAliases} placeholder={t`Alt names, comma-separated`} ariaLabel={t`Aliases`} />
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 9 }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Label><Trans>Tier</Trans></Label>
              <Seg opts={TIER_BTNS} value={tier} onPick={setTier} valueKey="v" />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              <Label><Trans>Scrape interval in minutes</Trans></Label>
              <Input type="number" min={1} value={interval} onChange={setIntervalV} placeholder={t`Use global interval`} ariaLabel={t`Scrape interval in minutes`} />
            </div>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 2, borderTop: '1px solid var(--line-soft)', marginTop: 2 }}>
            <Label style={{ paddingTop: 8 }}><Trans>Score new jobs against</Trans></Label>
            <ResumeChips resumes={resumes} personaPopulated={personaPopulated} selected={selected} toggle={toggle} />
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, paddingTop: 2 }}>
              <span style={{ fontSize: 11.5, color: 'var(--text-2)' }}><Trans>Depth</Trans></span>
              {/* same auto_scoring_depth control as the drawer, via Seg, for a consistent segmented control */}
              <Segmented size="sm" ariaLabel={t`Auto-scoring depth`} value={depth} onChange={setDepth}
                options={DEPTHS.map((d) => ({ value: d.id, label: d.label, hint: d.hint }))}
                style={{ flex: 1 }} />
            </div>
          </div>
          <Helper style={{ paddingTop: 2 }}>{scoreNote}</Helper>
          <Helper><Trans>Title filters, wait-for selector and max pages use the defaults. Change them in the company settings if needed.</Trans></Helper>
        </div>
        <FooterRow bg="page" style={{ flex: '0 0 auto' }}>
          <Helper><Trans>Scrapes on the next scheduled run</Trans></Helper>
          <Button variant="secondary" size="sm" onClick={onClose} style={{ marginLeft: 'auto' }}><Trans>Cancel</Trans></Button>
          <Button size="sm" onClick={save} busy={saving}>{saving ? t`Saving…` : t`Save`}</Button>
        </FooterRow>
    </ModalPanel>
  )
}
