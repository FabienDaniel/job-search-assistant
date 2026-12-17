import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react'
import { t, plural } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import api from '../../api'
import { track } from '../../telemetry'
import { useToasts, ToastStack } from '../../Toast'
// shared dialog also serves résumé and cover-letter deletes, so it lives in its own file.
import ConfirmDialog from '../../ConfirmDialog'
import CopyFrom from '../../CopyFrom'
import { useSettled, useWarm, NBSP, DASH } from '../../hooks'
import { Button, Card, HeaderRow, Heading, Helper, Link, Menu, MenuItem, Mono, PageTitle, Pill, Rule, SearchInput, SectionHead, TableHead } from '../../ui'
import { ago, warnTextOf, warnMuted, isAlarming, errSuffix, tierKey, tierLabel } from './format'
import { atsId, detectAts } from './ats'
import { letterOf, groupByLetter } from './letters'
import CompanyRow, { COL, TICK_W } from './CompanyRow'
import Drawer from './CompanyDrawer'
import AddModal from './AddCompanyModal'
import TestModal from './TestScrapeModal'
import '../../theme.css'

const SORT_OPTIONS = [
  { id: 'health', label: t`Needs attention`, hint: t`Warnings, then active, then inactive` },
  { id: 'name', label: t`Company name`, hint: t`A to Z` },
  { id: 'tier', label: t`Priority tier`, hint: t`Tier A first, untiered last` },
  { id: 'open', label: t`Open roles`, hint: t`Most roles in the feed first` },
  { id: 'fit', label: t`Average fit`, hint: t`Best-scoring companies first` },
  { id: 'run', label: t`Last scrape`, hint: t`Longest since last run` },
]

// ── main screen ──────────────────────────────────────────────────────────────
export default function Companies() {
  const [companies, setCompanies] = useState([])
  const [resumes, setResumes] = useState([])
  const [personaPopulated, setPersonaPopulated] = useState(false)
  const [downMap, setDownMap] = useState({})
  const [scraping, setScraping] = useState({})       // company id -> true while running
  const [query, setQuery] = useState(() => { try { return localStorage.getItem('company_query') || '' } catch { return '' } })
  const [tiers, setTiers] = useState(() => { try { return JSON.parse(localStorage.getItem('company_filter_tiers')) || [] } catch { return [] } })
  const [sortBy, setSortBy] = useState(() => { try { return localStorage.getItem('company_sort') || 'health' } catch { return 'health' } })
  const [openLetters, setOpenLetters] = useState(() => { try { return JSON.parse(localStorage.getItem('company_open_letters')) || [] } catch { return [] } })
  const [showAll, setShowAll] = useState(() => { try { return localStorage.getItem('company_show_all') === 'true' } catch { return false } })   // hidden companies too
  // A search opens every section. Folds made meanwhile are kept apart, so clearing it brings the remembered ones back.
  const [tempShut, setTempShut] = useState([])
  const [sortOpen, setSortOpen] = useState(false)
  const [menuId, setMenuId] = useState(null)
  const [drawer, setDrawer] = useState(null)          // {company, draft}
  const [addOpen, setAddOpen] = useState(false)
  const [confirm, setConfirm] = useState(null)   // styled confirm {title, body, label, danger, onConfirm}
  const [test, setTest] = useState(null)              // test-scrape result
  const [testingId, setTestingId] = useState(null)
  const [showShots, setShowShots] = useState(false)
  const [reload, setReload] = useState(0)   // "Try again" re-arms the settle below
  const [loadErr, setLoadErr] = useState(null)
  // Fixed columns overflow the container at narrow widths, so the four lowest-value columns (all
  // visible in the edit drawer) shed as the pane narrows, same ResizeObserver shape as Settings/Stats.
  const tableRef = useRef(null)
  const [tblW, setTblW] = useState(1400)
  const { toasts, push: pushToast, dismiss: dismissToast } = useToasts()
  const mounted = useRef(true)
  useEffect(() => () => { mounted.current = false }, [])

  // only company_scrape runs belong on this screen; /monitor/active also carries scoring/search runs
  // keyed by job/search id. Prefer company_id when present; scope_key is the fallback for older runs.
  const runMap = (data) => { const m = {}; (data || []).forEach((r) => { if (r.job_type !== 'company_scrape') return; const id = r.company_id || r.scope_key; if (id) m[id] = r.waiting ? 'waiting' : true }); return m }
  // health is refetched with the list, so a run that clears (or causes)
  // a failure updates the row ▲, the header count and the sort without a reload.
  const fetchHealth = useCallback(async () => {
    try { const { data } = await api.get('/health/entities'); const m = {}; (data.companies || []).forEach((c) => { m[c.id] = c.reason }); setDownMap(m) }
    catch { /* keep the last known verdict */ }
  }, [])
  const fetchCompanies = useCallback(async () => {
    try { const { data } = await api.get('/companies'); setCompanies(data); setLoadErr(null) }
    catch (e) { console.error(e); const msg = t`Could not load companies` + errSuffix(e); setLoadErr(msg); pushToast({ kind: 'error', msg }) }
    return fetchHealth()
  }, [pushToast, fetchHealth])
  // list, health, résumé names and running scrapes settle together via useSettled, so the table,
  // tier counts, bulk buttons and subtitle never render in a staggered, half-loaded order.
  const { ready } = useSettled([
    () => fetchCompanies(),
    () => api.get('/resumes', { params: { is_base: true } }).then(({ data }) => setResumes(Array.isArray(data) ? data : [])).catch(() => { /* silent: the résumé chips are decoration on this screen; the list load has its own error state */ }),
    () => api.get('/persona').then(({ data }) => setPersonaPopulated(Object.keys(data?.resume_content || {}).length > 0)).catch(() => { /* silent: one optional chip — absent Persona simply isn't offered */ }),
    () => api.get('/monitor/active').then(({ data }) => setScraping(runMap(data))).catch(() => { /* silent: poller — the 3s tick below retries, a toast per tick would be worse */ }),
  ], reload)

  useEffect(() => {
    const el = tableRef.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    const ro = new ResizeObserver(([en]) => { const w = en?.contentRect?.width; if (typeof w === 'number') setTblW(w) })
    ro.observe(el)
    return () => ro.disconnect()
  }, [ready])

  // polls the real run registry and refreshes the list once a run disappears, rather than a fixed timer.
  useEffect(() => {
    if (!Object.keys(scraping).length) return
    const h = setInterval(async () => {
      try {
        const { data } = await api.get('/monitor/active')
        if (!mounted.current) return
        const m = runMap(data)
        setScraping((prev) => { if (Object.keys(prev).some((k) => !m[k])) fetchCompanies(); return m })
      } catch { /* retry on the next tick */ }
    }, 3000)
    return () => clearInterval(h)
  }, [scraping, fetchCompanies])
  useEffect(() => { try { localStorage.setItem('company_filter_tiers', JSON.stringify(tiers)) } catch {} }, [tiers])
  useEffect(() => { try { localStorage.setItem('company_query', query) } catch {} }, [query])
  useEffect(() => { try { localStorage.setItem('company_sort', sortBy) } catch {} }, [sortBy])
  useEffect(() => { try { localStorage.setItem('company_show_all', String(showAll)) } catch {} }, [showAll])
  useEffect(() => { try { localStorage.setItem('company_open_letters', JSON.stringify(openLetters)) } catch {} }, [openLetters])
  useEffect(() => { setTempShut([]) }, [query])

  // close menus on outside click / escape
  useEffect(() => {
    const onDoc = () => { setSortOpen(false); setMenuId(null) }
    const onKey = (e) => { if (e.key === 'Escape') { setSortOpen(false); setMenuId(null); setAddOpen(false); setTest(null); setConfirm(null); if (drawerRef.current) closeDrawer() } }
    document.addEventListener('click', onDoc); document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('click', onDoc); document.removeEventListener('keydown', onKey) }
  }, [])

  // ── derived ──
  const tierCounts = useMemo(() => {
    const m = { 1: 0, 2: 0, 3: 0, none: 0 }
    companies.forEach((c) => { if (showAll || !c.hidden) m[tierKey(c)]++ })
    return m
  }, [companies, showAll])

  // Show all ignores the tier filter. The picked tiers are kept for when it is turned off.
  const tierFilter = useMemo(() => (showAll ? [] : tiers), [showAll, tiers])
  const matching = useMemo(() => {
    const q = query.trim().toLowerCase()
    return companies.filter((c) => {
      if (tierFilter.length && !tierFilter.includes(tierKey(c))) return false
      if (!q) return true
      const hay = [c.name, ...(c.aliases || []), ...(c.scrape_urls || []), ...Object.values(c.detected_scrape_types || {})].join(' ').toLowerCase()
      return hay.includes(q)
    })
  }, [companies, query, tierFilter])
  const filtered = useMemo(() => {
    // row ▲, health line and drawer banner all treat last_error as "needs attention"; sort and
    // count must agree, including skipping paused/acknowledged rows.
    const down = (c) => isAlarming(c, downMap[c.id])
    const cmp = {
      health: (a, b) => (down(b) - down(a)) || ((b.active ? 1 : 0) - (a.active ? 1 : 0)) || a.name.localeCompare(b.name),
      name: (a, b) => a.name.localeCompare(b.name),
      tier: (a, b) => (a.tier ?? 99) - (b.tier ?? 99) || a.name.localeCompare(b.name),
      open: (a, b) => (b.open_jobs || 0) - (a.open_jobs || 0) || a.name.localeCompare(b.name),
      fit: (a, b) => (b.avg_fit ?? -1) - (a.avg_fit ?? -1) || a.name.localeCompare(b.name),
      run: (a, b) => (new Date(a.last_scraped_at || 0)) - (new Date(b.last_scraped_at || 0)) || a.name.localeCompare(b.name),
    }[sortBy] || (() => 0)
    return matching.filter((c) => showAll || !c.hidden).sort(cmp)
  }, [matching, showAll, sortBy, downMap])

  const sections = useMemo(() => groupByLetter(filtered), [filtered])
  const allOpen = !!query.trim()
  const isOpen = (letter) => (allOpen ? !tempShut.includes(letter) : openLetters.includes(letter))
  const toggleLetter = (letter) => (allOpen ? setTempShut : setOpenLetters)((p) => (p.includes(letter) ? p.filter((x) => x !== letter) : [...p, letter]))
  const openLetter = (name) => setOpenLetters((p) => [...new Set([...p, letterOf(name)])])

  const activeCount = companies.filter((c) => c.active).length
  const hiddenCount = companies.filter((c) => c.hidden).length
  const hiddenMatches = matching.filter((c) => c.hidden).length
  const downCount = companies.filter((c) => isAlarming(c, downMap[c.id])).length
  // Warm start: the subtitle's three numbers and the tier pills' counts are the
  // same on the frame after a refresh as they were before it. They paint from the
  // cache and reconcile (with the rail's .15s fade) when the settle disagrees.
  // `!loadErr`: a settled-but-failed load carries zeroes, and neither the cache
  // nor the subtitle may claim them (R4-T2A-08 / R4-T2B-03).
  const { warm, style: warmStyle } = useWarm('companies', ready
    ? { n: companies.length, active: activeCount, down: downCount, hidden: hiddenCount, tiers: tierCounts }
    : null, ready, !loadErr)
  const countLine = warm ? t`${warm.n} tracked · ${warm.active} active · ${warm.down} need attention` : loadErr ? DASH : NBSP
  const hiddenNote = warm?.hidden ? ` · ${plural(warm.hidden, { one: '# hidden', other: '# hidden' })}` : ''
  const warmTier = (t) => (warm && warm.tiers ? warm.tiers[t] : undefined)
  // Bulk actions skip hidden companies: activating one would bring it back to the list.
  const bulkable = filtered.filter((c) => !c.hidden)
  const inactiveInFilter = bulkable.filter((c) => !c.active)
  const activeInFilter = bulkable.filter((c) => c.active)
  const bulkHint = tierFilter.length || query.trim() || hiddenCount
    ? t`Applies to the ${bulkable.length} companies shown. Jobs already found are kept.`
    : t`Applies to all ${bulkable.length} companies · jobs already found are kept`

  // ── actions ──
  // the shell re-reads its rail badges (including the amber health dot) on this
  // event, so every mutation that changes what needs attention fires it.
  const bumpCounts = () => window.dispatchEvent(new CustomEvent('jn:counts-changed'))
  const patchCompany = async (id, patch) => {
    // pausing/resuming changes what /health/entities counts, so the row, the
    // header count and the rail dot are all re-read — not just the list.
    try { await api.patch(`/companies/${id}`, patch); fetchCompanies(); fetchHealth(); bumpCounts(); return true }
    catch (e) { console.error(e); pushToast({ kind: 'error', msg: t`Could not save company changes` + errSuffix(e) }); return false }
  }
  // The server pauses a company it hides, so Undo has to send the old active state back.
  const setHidden = async (c, hidden) => {
    if (!await patchCompany(c.id, { hidden }) || !hidden) return
    pushToast({ kind: 'undo', msg: c.active ? t`${c.name} hidden and no longer scraped.` : t`${c.name} hidden.`, action: t`Undo`,
      onAction: () => patchCompany(c.id, { hidden: false, active: c.active }) })
  }
  // "I have seen this, stop shouting" — the warning stays on the row, muted,
  // and /health/entities re-raises it by itself once a newer run fails.
  const acknowledgeCompany = async (c) => {
    try {
      await api.post(`/companies/${c.id}/acknowledge`)
      fetchCompanies(); fetchHealth(); bumpCounts()
      pushToast({ kind: 'success', msg: t`${c.name} acknowledged — it stops counting until a later run fails` })
    } catch (e) { console.error(e); pushToast({ kind: 'error', msg: t`Could not acknowledge ${c.name}` + errSuffix(e) }) }
  }
  const bulkSet = async (active) => {
    const targets = active ? inactiveInFilter : activeInFilter
    const results = await Promise.allSettled(targets.map((c) => api.patch(`/companies/${c.id}`, { active })))
    const failed = results.filter((r) => r.status === 'rejected').length
    if (failed) pushToast({ kind: 'error', msg: t`Could not update ${failed} of ${targets.length} companies` })
    else pushToast({ kind: 'success', msg: (active ? t`${targets.length} companies made active` : t`${targets.length} companies made inactive`) })
    fetchCompanies()
  }
  const runScrape = async (id) => {
    if (scraping[id]) return
    setScraping((m) => ({ ...m, [id]: true }))
    try {
      await api.post(`/scrape/company/${id}`)
      const c = companies.find((x) => x.id === id)
      track('company_scraped', { ats: atsId(detectAts((c?.scrape_urls || [])[0])) })
    }
    catch (e) {
      // The scheduled scrape is running: nothing was started, so drop the spinner.
      if (e.response?.data?.detail === 'scheduled_scrape_running') {
        pushToast({ kind: 'error', msg: t`The scheduled scrape is running — try again when it finishes` })
        setScraping((m) => { const n = { ...m }; delete n[id]; return n })
        return
      }
      // 409 means the run is genuinely in flight — keep the spinner, the
      // /monitor/active poll clears it when the run finishes.
      if (e.response?.status === 409) { pushToast({ kind: 'progress', msg: t`That company is already being scraped` }); return }
      console.error(e); pushToast({ kind: 'error', msg: t`Could not start the scrape` + errSuffix(e) })
      setScraping((m) => { const n = { ...m }; delete n[id]; return n })
    }
  }
  // one test at a time: the POST is synchronous and can take tens of seconds on a Playwright
  // board; a second click would race its own result into the modal.
  const runTest = async (id) => {
    if (testingId) return
    setTestingId(id); setShowShots(false)
    try { const { data } = await api.post(`/companies/${id}/test-scrape`); setTest(data) }
    catch (e) { setTest({ error: e.response?.data?.detail || e.message }) }
    setTestingId(null)
  }
  // the row menu is cleared BEFORE the dialog goes up (the Feed already does this):
  // left mounted, it sat under the confirm's scrim as clutter, and cancelling with
  // the button left it open (R4-T2A-15).
  const deleteCompany = (c) => setConfirm({ title: t`Delete ${c.name}?`, body: t`Jobs already found are kept.`, label: t`Delete`, danger: true, onConfirm: async () => {   // styled, not window.confirm
    setConfirm(null)
    try { await api.delete(`/companies/${c.id}`); setMenuId(null); setDrawer(null); fetchCompanies(); pushToast({ kind: 'success', msg: t`${c.name} deleted` }) }
    catch (e) { console.error(e); pushToast({ kind: 'error', msg: t`Could not delete ${c.name}` + errSuffix(e) }) }
  } })

  // ── row cell derivations ──
  const resumeNames = (c) => {
    const ids = c.selected_resume_ids || []
    if (!ids.length) return null
    const names = resumes.filter((r) => ids.includes(r.id)).map((r) => r.name)
    if (ids.includes('persona')) names.push('Persona')
    // ids that resolve to nothing (list not loaded, or deleted résumés) must still
    // read as a selection, matching what the drawer shows.
    if (names.length) return names.join(', ')
    return t`${ids.length} selected`
  }
  const healthOf = (c) => {
    if (scraping[c.id]) return { dot: 'var(--accent)', fg: 'var(--accent)', text: scraping[c.id] === 'waiting' ? t`waiting for another scrape…` : t`scraping now…` }
    const warn = warnTextOf(c, downMap[c.id])
    // paused or acknowledged: keep the verdict, drop the alarm colours
    if (warn && warnMuted(c)) return { dot: 'var(--edge)', fg: 'var(--muted)',
      text: `${c.last_error ? t`error · ${warn}` : warn} · ${c.active ? t`acknowledged ${ago(c.warning_acknowledged_at)}` : 'inactive'}` }
    if (c.last_error) return { dot: 'var(--bad)', fg: 'var(--bad)', text: t`error · ${warn}` }
    if (warn) return { dot: 'var(--warn)', fg: 'var(--warn)', text: warn }
    if (c.active && !c.last_scraped_at) return { dot: 'var(--edge)', fg: 'var(--muted)', text: t`not scraped yet` }
    if (c.active) return { dot: 'var(--good)', fg: 'var(--text-2)', text: t`healthy · scraped ${ago(c.last_scraped_at)}` }
    return { dot: 'var(--edge)', fg: 'var(--muted)', text: t`inactive · last run ${ago(c.last_scraped_at)}` }
  }
  const testBusy = !!testingId   // a running test locks every other Test/Run pill

  const clearFilters = () => { setQuery(''); setTiers([]) }
  const toDraft = (c) => ({
      name: c.name, aliases: (c.aliases || []).join(', '),
      scrape_urls: [...(c.scrape_urls || [])],
      title_include_expr: c.title_include_expr || '',
      title_exclude_keywords: (c.title_exclude_keywords || []).join(', '),
      auto_scoring_depth: c.auto_scoring_depth || 'off',
      selected_resume_ids: [...(c.selected_resume_ids || [])],
      tier: c.tier, scrape_interval_minutes: c.scrape_interval_minutes ?? '',
      wait_for_selector: c.wait_for_selector || '', max_pages: c.max_pages ?? 5,
      h1b_slug: c.h1b_slug || '', active: c.active,
  })
  // 1130 is the width at which every column fits; each lower threshold is that minus columns
  // already dropped. Below the last, Health also gives up 40px of its minimum, keeping ~50px slack at 1024.
  const showResumes = tblW >= 1130
  const showAts = tblW >= 998
  const showFit = tblW >= 890
  const showApps = tblW >= 842
  const healthMin = showApps ? 210 : 170
  const cols = { showResumes, showAts, showFit, showApps, healthMin }

  const drawerRef = useRef(null)
  useEffect(() => { drawerRef.current = drawer }, [drawer])
  const drawerDirty = (d) => !!d && JSON.stringify(d.draft) !== JSON.stringify(toDraft(d.company))
  // Escape, the ✕, and clicking another row all route through here so an edited draft is never dropped silently
  const closeDrawer = () => {
    const cur = drawerRef.current
    if (drawerDirty(cur)) { setConfirm({ title: t`Discard changes?`, body: t`Edits to ${cur.company.name} have not been saved.`, label: t`Discard`, danger: true, onConfirm: () => { setConfirm(null); setDrawer(null) } }); return }
    setDrawer(null)
  }
  const openDrawer = (c) => {
    const cur = drawerRef.current
    if (cur && cur.company.id !== c.id && drawerDirty(cur)) { setConfirm({ title: t`Discard changes?`, body: t`Edits to ${cur.company.name} have not been saved.`, label: t`Discard`, danger: true, onConfirm: () => { setConfirm(null); setDrawer({ company: c, draft: toDraft(c) }) } }); return }
    setDrawer({ company: c, draft: toDraft(c) })
  }

  return (
    <div className="v2-scroll" style={{ position: 'relative', flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      {/* header — title + subtitle, matching The Feed */}
      <HeaderRow as="header" pad="22px 30px 16px 24px" line="none" align="flex-end" style={{ gap: 18 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
          <PageTitle><Trans>Companies</Trans></PageTitle>
          {/* integer line-height: at inherited 1.5 this 13px line is 19.5px tall, ending the header
              on a half pixel and dropping the 1px border on alternating rows below. */}
          <span style={{ fontSize: 13, lineHeight: '20px', color: 'var(--muted)', ...warmStyle }}>{countLine}{hiddenNote}</span>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10 }}>
          <CopyFrom kind="companies" pushToast={pushToast} onCloned={async (row) => {
            await fetchCompanies()
            openLetter(row.name)
            window.dispatchEvent(new CustomEvent('jn:counts-changed'))
            openDrawer(row)
          }} />
          <Button onClick={() => setAddOpen(true)}><Trans>+ Add company</Trans></Button>
        </div>
      </HeaderRow>

      {/* toolbar */}
      <HeaderRow pad="2px 30px 12px 24px" align="center" style={{ flexWrap: 'wrap', gap: 8 }}>
        <SearchInput width="226px" value={query} onChange={setQuery}
          placeholder={t`Search name, alias, URL or ATS…`} ariaLabel={t`Search companies`} />
        <Rule vertical length={20} tone="line" style={{ margin: '0 3px' }} />
        {['1', '2', '3', 'none'].map((tier) => {
          const on = tierFilter.includes(tier)
          return (
            <Pill key={tier} on={on} disabled={showAll} onClick={() => setTiers((p) => p.includes(tier) ? p.filter((x) => x !== tier) : [...p, tier])}
              title={showAll ? t`Show all includes every tier. Turn it off to filter by tier.` : t`Add to or remove from the filter. Multiple allowed. Saved in this browser.`}>
              {/* the count comes from the warm snapshot until the list settles, so
                  the pill is its final width on the first frame */}
              <span>{tier === 'none' ? t`Untiered` : tierLabel(tier, { long: true })}<span style={{ fontFamily: 'var(--mono)', fontSize: 10.5, opacity: 0.7, marginLeft: 6, ...warmStyle }}>{warmTier(tier) != null ? warmTier(tier) : NBSP}</span></span>
            </Pill>
          )
        })}
        <Rule vertical length={20} tone="line" style={{ margin: '0 2px' }} />
        {inactiveInFilter.length > 0 && (
          // round 9: `Button` with an explicit `hover`, which is what let the two
          // tinted bulk actions leave the hand-drawn set — secondary's own v2-bdc
          // repaints the ink and would wash the accent/--warn label out.
          <Button variant="secondary" size="sm" hover="v2-act" onClick={() => bulkSet(true)} title={bulkHint}
            style={{ height: 30, fontSize: 12, color: 'var(--accent)' }}><Trans>Make {inactiveInFilter.length} active</Trans></Button>
        )}
        {activeInFilter.length > 0 && (
          <Button variant="secondary" size="sm" hover="v2-bd-warn" onClick={() => bulkSet(false)} title={bulkHint}
            style={{ height: 30, fontSize: 12, color: 'var(--warn)' }}><Trans>Make {activeInFilter.length} inactive</Trans></Button>
        )}
        <span style={{ marginLeft: 'auto', flex: '0 0 auto', display: 'flex', alignItems: 'center', gap: 14 }}>
          <Pill on={showAll} onClick={() => setShowAll((v) => !v)} title={t`Include the hidden companies`}><Trans>Show all</Trans></Pill>
          <span style={{ position: 'relative', display: 'flex' }} onClick={(e) => e.stopPropagation()}>
            <div onClick={() => setSortOpen((v) => !v)} title={t`Change row order`}
              style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 12.5, color: 'var(--muted)', cursor: 'pointer' }}>
              <Trans>Sort</Trans><span style={{ color: 'var(--text-2)', fontWeight: 500 }}>{SORT_OPTIONS.find((s) => s.id === sortBy)?.label}</span><span style={{ fontSize: 10 }}>▾</span>
            </div>
            {sortOpen && (
              <Menu ariaLabel={t`Row order`} className="v2-scroll" onDismiss={() => setSortOpen(false)} style={{ position: 'absolute', top: '100%', right: 0, zIndex: 45, marginTop: 5, width: 172 }}>
                {SORT_OPTIONS.map((so) => {
                  const on = so.id === sortBy
                  return (
                    <MenuItem key={so.id} selected={on} title={so.hint} hint={on ? '✓' : null}
                      onClick={() => { setSortBy(so.id); setSortOpen(false) }}>{so.label}</MenuItem>
                  )
                })}
              </Menu>
            )}
          </span>
        </span>
      </HeaderRow>

      {/* rows (column header lives inside the scroll container so its width
          tracks the rows' — otherwise the body scrollbar shifts every column) */}
      <div ref={tableRef} className="v2-scroll" style={{ flex: 1, overflow: 'auto', minHeight: 0 }}>
        <TableHead height={30} pad="0 30px 0 24px" style={{ position: 'sticky', top: 0, zIndex: 3 }}>
          <span style={{ flex: `0 0 ${TICK_W}px` }} />
          <span style={{ flex: COL.company, minWidth: 118 }}><Trans>Company</Trans></span>
          <span style={{ flex: COL.tier }}><Trans>Tier</Trans></span>
          <span style={{ flex: COL.health, minWidth: healthMin }}><Trans>Health</Trans></span>
          {showResumes && <span style={{ flex: COL.resumes }} title={t`Which résumés new jobs from this company are scored against`}><Trans>Résumés</Trans></span>}
          {showAts && <span style={{ flex: COL.ats }} title={t`ATS detected from the career URLs`}>ATS</span>}
          <span style={{ flex: COL.open, textAlign: 'right', paddingRight: 10 }} title={t`Open roles in the Job Feed · postings found in the last 7 days — the +N counts everything the scraper discovered, including titles the filters rejected`}><Trans>Open · 7d</Trans></span>
          {showApps && <span style={{ flex: COL.apps, textAlign: 'right', paddingRight: 10 }} title={t`Applications recorded for this company`}><Trans>Apps</Trans></span>}
          {showFit && <span style={{ flex: COL.fit, textAlign: 'right', paddingRight: 14 }} title={t`Average fit across this company's scored roles`}><Trans>Ø Fit</Trans></span>}
          <span style={{ flex: COL.status, textAlign: 'center' }}><Trans>Status</Trans></span>
          <span style={{ flex: COL.actions }} />
        </TableHead>
        {sections.map(([letter, rows]) => {
          const open = isOpen(letter)
          const alarms = rows.filter((c) => isAlarming(c, downMap[c.id])).length
          return (
            <React.Fragment key={letter}>
              <Card style={{ padding: 0, margin: '8px 30px 0 24px' }}>
                <SectionHead card caret={false} hover="v2-clhead" open={open} onToggle={() => toggleLetter(letter)} style={{ padding: '8px 14px' }}>
                  {/* own caret in a fixed box: the two glyphs differ in width, and the letter would shift on toggle */}
                  <span aria-hidden="true" style={{ flex: '0 0 10px', fontSize: 'var(--t-10)', lineHeight: 1, color: 'var(--label-ink)' }}>{open ? '⌄' : '›'}</span>
                  <Heading strong={600} size={17} style={{ flex: '0 0 18px' }}>{letter}</Heading>
                  <Mono style={{ color: 'var(--good)' }}>({rows.length})</Mono>
                  {alarms > 0 && <span title={plural(alarms, { one: '# company needs attention', other: '# companies need attention' })} style={{ fontSize: 11, color: 'var(--warn)' }}>▲</span>}
                </SectionHead>
              </Card>
              {open && rows.map((c) => (
                <CompanyRow key={c.id} c={c} cols={cols} showTick={showAll} health={healthOf(c)} resumeLine={resumeNames(c)} downReason={downMap[c.id]}
                  scraping={scraping[c.id]} testing={testingId === c.id} testBusy={testBusy}
                  menuOpen={menuId === c.id} onMenu={(show) => setMenuId(show ? c.id : null)}
                  onOpen={openDrawer} onPatch={patchCompany} onHide={setHidden} onRun={runScrape} onTest={runTest} onDelete={deleteCompany} />
              ))}
            </React.Fragment>
          )
        })}
        {/* room to scroll the last row up to the middle of the pane */}
        {sections.length > 0 && <div aria-hidden="true" style={{ height: '45vh' }} />}
        {/* no "Loading companies…" row — the table keeps its container and stays empty until the settle, then draws once */}
        {/* loadErr is checked separately so a failed GET never reads as "nothing matches your search", where Clear filters would fix nothing */}
        {ready && loadErr && companies.length === 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '44px 28px' }}>
            <span style={{ fontSize: 13, color: 'var(--bad)' }}><Trans>Couldn’t load companies</Trans></span>
            <Helper>{loadErr}</Helper>
            <Link onClick={() => setReload((n) => n + 1)} style={{ paddingTop: 2 }}><Trans>Try again</Trans></Link>
          </div>
        )}
        {ready && filtered.length === 0 && hiddenMatches > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '44px 28px' }}>
            <span style={{ fontSize: 13, color: 'var(--text-2)' }}>{plural(hiddenMatches, { one: 'Only # hidden company matches', other: 'Only # hidden companies match' })}</span>
            <Link onClick={() => setShowAll(true)} style={{ paddingTop: 2 }}><Trans>Show all</Trans></Link>
          </div>
        )}
        {ready && filtered.length === 0 && hiddenMatches === 0 && !(loadErr && companies.length === 0) && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '44px 28px' }}>
            <span style={{ fontSize: 13, color: 'var(--text-2)' }}>{companies.length === 0 ? t`No companies yet` : t`No companies match`}</span>
            <Helper>{companies.length === 0 ? t`Add one with + Add company — its career page is scraped and the jobs appear in the Feed.` : query.trim() ? t`Nothing matches "${query}" in names, aliases, URLs or ATS.` : t`No companies in ${tiers.map((t) => (t === null || t === 'none' || t === 'untiered' ? 'Untiered' : tierLabel(t, { long: true }))).join(', ')}.`}</Helper>
            {companies.length > 0 && <Link onClick={clearFilters} style={{ paddingTop: 2 }}><Trans>Clear filters</Trans></Link>}
          </div>
        )}
      </div>

      {/* drawer.company is a snapshot from openDrawer and goes stale on any refetch (Save, status
          pill, bulk, /monitor poll); re-read the row by id each render, keep only `draft` in state. */}
      {drawer && (() => {
        const live = companies.find((c) => c.id === drawer.company.id) || drawer.company
        return <Drawer state={{ ...drawer, company: live }} setState={setDrawer} onClose={closeDrawer} resumes={resumes} personaPopulated={personaPopulated} onSave={patchCompany} onDelete={deleteCompany} onTest={runTest} testingId={testingId} downReason={downMap[live.id]} onAcknowledge={acknowledgeCompany} />
      })()}
      {confirm && <ConfirmDialog {...confirm} onCancel={() => setConfirm(null)} />}
      {addOpen && <AddModal onClose={() => setAddOpen(false)} resumes={resumes} personaPopulated={personaPopulated} onCreated={(name) => { openLetter(name); fetchCompanies() }} pushToast={pushToast} />}
      {test && <TestModal test={test} onClose={() => setTest(null)} showShots={showShots} setShowShots={setShowShots} />}
      <ToastStack toasts={toasts} onClose={dismissToast} />
    </div>
  )
}
