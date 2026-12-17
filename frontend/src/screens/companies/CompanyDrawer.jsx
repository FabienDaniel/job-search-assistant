import React, { useState } from 'react'
import { t, plural } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { Button, Drawer as UiDrawer, FooterRow, HeaderRow, Heading, Helper, IconButton, Input, Notice, Rule, Spinner } from '../../ui'
import { ago, warnTextOf, warnMuted, tierLabel } from './format'
import { DEPTHS, TIER_BTNS, fieldLabel, UrlEditor, Seg, ResumeChips } from './fields'

// ── edit drawer ───────────────────────────────────────────────────────────────
export default function Drawer({ state, setState, onClose, resumes, personaPopulated, onSave, onDelete, onTest, testingId, downReason, onAcknowledge }) {
  const { company, draft } = state
  const [tuning, setTuning] = useState(() => {
    try { const v = localStorage.getItem('company_tuning_open'); if (v !== null) return v === 'true' } catch { /* ignore */ }
    return !!warnTextOf(company, downReason) && !warnMuted(company)
  })
  const toggleTuning = () => setTuning((v) => { const n = !v; try { localStorage.setItem('company_tuning_open', String(n)) } catch {} return n })
  const set = (patch) => setState((s) => ({ ...s, draft: { ...s.draft, ...patch } }))
  const toggleResume = (id) => set({ selected_resume_ids: draft.selected_resume_ids.includes(id) ? draft.selected_resume_ids.filter((x) => x !== id) : [...draft.selected_resume_ids, id] })
  const nUrl = draft.scrape_urls.filter(Boolean).length, nApp = company.application_count || 0
  const subtitle = `${tierLabel(draft.tier, { long: true })} · ${plural(nUrl, { one: '# career URL', other: '# career URLs' })} · ${plural(nApp, { one: '# application', other: '# applications' })}`
  const lca = company.h1b_lca_count
  const lcaLine = lca ? t`${lca} H-1B filings on record${company.h1b_approval_rate ? t` · ${company.h1b_approval_rate}% approved` : ''}. Each job's H-1B verdict is based on these.` : t`No H-1B filings on record, so jobs show H-1B Unknown. Leave blank to detect the company from its name.`
  const selNames = [...resumes.filter((r) => draft.selected_resume_ids.includes(r.id)).map((r) => r.name), ...(draft.selected_resume_ids.includes('persona') ? ['Persona'] : [])]
  const resumeHelp = selNames.length ? t`New jobs are scored against ${selNames.join(', ')}.` : t`Nothing selected, so new jobs use your default résumé from Settings.`
  const bannerText = warnTextOf(company, downReason)
  const bannerMuted = !!bannerText && warnMuted(company)
  const tuningNote = (bannerText && !bannerMuted) ? t`needs attention` : (draft.scrape_interval_minutes || draft.wait_for_selector || (draft.max_pages && draft.max_pages !== 5) || draft.h1b_slug) ? 'customised' : t`using defaults`

  const [saveErr, setSaveErr] = useState('')
  const [saving, setSaving] = useState(false)
  const save = async () => {
    if (saving) return
    setSaveErr('')
    const payload = {
      name: draft.name,
      aliases: draft.aliases.split(',').map((s) => s.trim()).filter(Boolean),
      scrape_urls: draft.scrape_urls.filter(Boolean),
      title_include_expr: draft.title_include_expr || null,
      title_exclude_keywords: draft.title_exclude_keywords.split(',').map((s) => s.trim()).filter(Boolean),
      auto_scoring_depth: draft.auto_scoring_depth,
      selected_resume_ids: draft.selected_resume_ids,
      tier: draft.tier,
      // min/max on <input type=number> block neither typing nor a paste, so out-of-range
      // values (999 pages, a negative interval) must be clamped here before the PATCH.
      scrape_interval_minutes: draft.scrape_interval_minutes === '' ? null : (parseInt(draft.scrape_interval_minutes) > 0 ? parseInt(draft.scrape_interval_minutes) : null),
      wait_for_selector: draft.wait_for_selector || null,
      max_pages: Math.min(20, Math.max(1, parseInt(draft.max_pages) || 5)),
      h1b_slug: draft.h1b_slug || null,
    }
    // wait for the PATCH; only close on success, otherwise say so and keep the edit
    setSaving(true)
    const ok = await onSave(company.id, payload)
    setSaving(false)
    if (ok) setState(null); else setSaveErr(t`Save failed — nothing was changed. Try again.`)
  }

  return (
    // ui's Drawer draws the backdrop (scoped to the pane) and routes outside clicks through onClose, so
    // the dirty-discard confirm still fires; Escape hits the same onClose and is idempotent with closeDrawer().
    <UiDrawer width={720} title={draft.name || company.name} onClose={onClose}>
      <HeaderRow>
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3 }}>
          {/* ui: keep — the drawer title is serif 20/-.02em; Heading's 400-weight scale is 18/19/22 */}
          {/* round 7 #4: the name goes to the caption bar where a theme draws one */}
          <span className="v2-dialogtitle" style={{ fontFamily: 'var(--serif)', fontSize: 20, letterSpacing: '-.02em', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{draft.name || company.name}</span>
          <Helper>{subtitle}</Helper>
        </div>
        <IconButton onClick={onClose} title={t`Close`} style={{ flex: '0 0 auto' }}>✕</IconButton>
      </HeaderRow>

      <div className="v2-scroll" style={{ flex: 1, overflow: 'auto', padding: '15px 22px 20px', display: 'flex', flexDirection: 'column', gap: 15, minHeight: 0 }}>
        {bannerText && (
          /* muted while the company is paused or the warning is acknowledged:
             the history is still worth reading, it just isn't an open problem */
          <Notice tone={bannerMuted ? 'quiet' : company.last_error ? 'bad' : 'warn'}
            action={!bannerMuted && onAcknowledge && (
              /* ui: keep — "Acknowledge" is the quiet inline action on the banner: --muted 11 normal weight, where Link is --link-ink 11.5/500 */
              <span onClick={() => onAcknowledge(company)} className="v2-hover-accent-text"
                title={t`Stop counting this company as needing attention. The warning stays here; a run that fails after this raises it again.`}
                style={{ flex: '0 0 auto', alignSelf: 'flex-start', fontSize: 11, color: 'var(--muted)', cursor: 'pointer' }}><Trans>Acknowledge</Trans></span>
            )}>
            <span style={{ fontSize: 12, color: bannerMuted ? 'var(--text-2)' : 'var(--text)', lineHeight: 1.5 }}>{bannerText}</span>
            <Helper size="xs">
              <Trans>{company.last_error ? t`Last scrape run` : t`Detected in recent runs`} · last ran {ago(company.last_run_at || company.last_scraped_at)}
              {bannerMuted
                ? ` · ${company.active ? t`acknowledged ${ago(company.warning_acknowledged_at)}` : t`paused, so it is not counted`}`
                : null}</Trans>
            </Helper>
          </Notice>
        )}

        {/* identity + sources */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
          <Heading strong={600} size={15}><Trans>Identity and sources</Trans></Heading>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={fieldLabel}><Trans>Display name</Trans></span>
            <Input value={draft.name} onChange={(v) => set({ name: v })} ariaLabel={t`Display name`} />
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={fieldLabel}><Trans>Also known as</Trans></span>
            <Input value={draft.aliases} onChange={(v) => set({ aliases: v })} placeholder={t`Alt names, comma-separated`} ariaLabel={t`Also known as`} />
            <Helper size="xs"><Trans>Postings under these names are matched to this company.</Trans></Helper>
          </div>
          <UrlEditor urls={draft.scrape_urls} onChange={(u) => set({ scrape_urls: u })} />
        </div>

        <Rule />

        {/* which postings to keep */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
          <Heading strong={600} size={15}><Trans>Which postings to keep</Trans></Heading>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={fieldLabel}><Trans>Title must match</Trans></span>
            <Input value={draft.title_include_expr} onChange={(v) => set({ title_include_expr: v })} placeholder={t`(Product OR Project) AND Manager`} ariaLabel={t`Title must match`} />
            <Helper size="xs"><Trans>Supports AND, OR and parentheses. Blank keeps every title.</Trans></Helper>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={fieldLabel}><Trans>Skip titles containing</Trans></span>
            <Input value={draft.title_exclude_keywords} onChange={(v) => set({ title_exclude_keywords: v })} placeholder={t`intern, junior, associate`} ariaLabel={t`Skip titles containing`} />
            <Helper size="xs"><Trans>Comma-separated. Applied after the match above.</Trans></Helper>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <span style={fieldLabel}><Trans>Score new jobs automatically</Trans></span>
            <Seg opts={DEPTHS} value={draft.auto_scoring_depth} onPick={(v) => set({ auto_scoring_depth: v })} />
            <div style={{ paddingTop: 2 }}><ResumeChips resumes={resumes} personaPopulated={personaPopulated} selected={draft.selected_resume_ids} toggle={toggleResume} /></div>
            <Helper size="xs">{resumeHelp}</Helper>
          </div>
        </div>

        <Rule />

        {/* scraper tuning */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
          <div onClick={toggleTuning} style={{ display: 'flex', alignItems: 'center', gap: 9, cursor: 'pointer' }}>
            <span style={{ flex: '0 0 12px', display: 'inline-flex', justifyContent: 'center', position: 'relative', top: -2, fontSize: 11, color: 'var(--muted)' }}>{tuning ? '⌄' : '›'}</span>
            <Heading strong={600} size={15}><Trans>Scraper tuning</Trans></Heading>
            <Helper size="xs" style={{ ...(bannerMuted ? null : company.last_error ? { color: 'var(--bad)' } : downReason ? { color: 'var(--warn)' } : null) }}>{tuningNote}</Helper>
          </div>
          {tuning && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 11 }}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={fieldLabel}><Trans>Priority tier</Trans></span>
                  <Seg opts={TIER_BTNS} value={draft.tier} onPick={(v) => set({ tier: v })} valueKey="v" />
                  <Helper size="xs"><Trans>Groups companies for filtering and bulk actions.</Trans></Helper>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={fieldLabel}><Trans>Scrape interval in minutes</Trans></span>
                  <Input type="number" min={1} value={draft.scrape_interval_minutes} onChange={(v) => set({ scrape_interval_minutes: v })} placeholder={t`Use global interval`} ariaLabel={t`Scrape interval in minutes`} />
                  <Helper size="xs"><Trans>Blank follows the schedule set in Settings.</Trans></Helper>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={fieldLabel}><Trans>Wait for element</Trans></span>
                  <Input value={draft.wait_for_selector} onChange={(v) => set({ wait_for_selector: v })} placeholder={t`CSS selector`} mono ariaLabel={t`Wait for element`} />
                  <Helper size="xs"><Trans>CSS selector the page must render before reading.</Trans></Helper>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span style={fieldLabel}><Trans>Pages to read</Trans></span>
                  <Input type="number" min={1} max={20} value={draft.max_pages} onChange={(v) => set({ max_pages: v })} ariaLabel={t`Pages to read`} />
                  <Helper size="xs"><Trans>Maximum number of result pages to read.</Trans></Helper>
                </div>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={fieldLabel}><Trans>H-1B employer name</Trans></span>
                <Input value={draft.h1b_slug} onChange={(v) => set({ h1b_slug: v })} placeholder={t`Auto-detect`} mono ariaLabel={t`H-1B employer name`} />
                <Helper size="xs" style={{ ...(lca ? { color: 'var(--good)' } : null) }}>{lcaLine}</Helper>
              </div>
            </div>
          )}
        </div>
      </div>

      <FooterRow bg="page" gap={8} style={{ flex: '0 0 auto' }}>
        {/* Round 9: both drawer-footer controls are `Button variant="secondary"`.
            They were hand-drawn for one reason — the left one's ink swings
            --warn/--accent with the company's state and Button had no way to keep
            a tinted label through its hover — and `hover` (round 9) is that way:
            `v2-bd-warn` moves the border only, where secondary's own `v2-bdc`
            would repaint the ink and wash the tint out. With the primitive comes
            its `v2-raised` bevel hook, so round 7 #19's hand-added hook and the
            `calc(… + var(--bevel-pad))` padding it needed both go away — `Button`
            already writes both. Overrides restore this footer's own metrics only:
            32px tall (not sm's 33) at 12px (not sm's 13). The horizontal padding
            is now sm's 15px rather than the hand-written 13. */}
        <Button variant="secondary" size="sm" hover={draft.active ? 'v2-bd-warn' : 'v2-bdc'}
          onClick={() => { onSave(company.id, { active: !draft.active }); set({ active: !draft.active }) }}
          style={{ height: 32, fontSize: 12, color: draft.active ? 'var(--warn)' : 'var(--accent)' }}>
          {draft.active ? t`Make inactive — jobs already found are kept` : t`Make active`}
        </Button>
        <Button variant="secondary" size="sm" hover="v2-act"
          onClick={testingId ? undefined : () => onTest(company.id)}
          title={testingId && testingId !== company.id ? t`A test is already running` : undefined}
          style={{ height: 32, gap: 6, fontSize: 12, ...(testingId && testingId !== company.id ? { opacity: 0.5 } : null), ...(testingId ? { cursor: 'default' } : null) }}>
          {testingId === company.id && <Spinner />}
          {testingId === company.id ? t`Testing…` : t`Test scrape`}
        </Button>
        {saveErr && <Helper style={{ marginLeft: 'auto', color: 'var(--bad)' }}>{saveErr}</Helper>}
        <Button size="sm" onClick={save} busy={saving} style={{ marginLeft: saveErr ? 10 : 'auto' }}>{saving ? t`Saving…` : t`Save changes`}</Button>
      </FooterRow>
    </UiDrawer>
  )
}
