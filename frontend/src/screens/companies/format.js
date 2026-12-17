import { t } from '@lingui/core/macro'

export const ago = (iso) => {
  if (!iso) return 'never'
  const m = Math.floor((Date.now() - new Date(iso).getTime()) / 60000)
  if (m < 1) return t`just now`
  if (m < 60) return t`${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return t`${h}h ago`
  const d = Math.floor(h / 24)
  return t`${d}d ago`
}

// A paused company's last-run state stays on the row as muted "inactive" history rather than
// driving the ▲/attention count/rail dot; same for an acknowledged warning until a newer run fails.
export const warnTextOf = (c, downReason) => c.last_error || downReason
  || (c.last_run_warning ? t`last run found nothing · ${ago(c.last_scraped_at)}` : null)
export const warnMuted = (c) => !c.active || !!c.warning_acknowledged
export const isAlarming = (c, downReason) => !!warnTextOf(c, downReason) && !warnMuted(c)
// FastAPI's `detail` is a plain string for HTTPException; append it when present. Coded
// errors ({detail: 'name_taken', message}) carry their sentence in `message`.
export const errSuffix = (e) => {
  const d = e?.response?.data
  if (typeof d?.message === 'string' && d.message) return ' — ' + d.message
  return typeof d?.detail === 'string' ? ' — ' + d.detail : ''
}

export const tierKey = (c) => (c.tier == null ? 'none' : String(c.tier))
export const tierSlug = (key) => 'cc-tier' + (key === 'none' ? 'none' : key)
// Company.tier is stored as an integer 1/2/3 (nullable) — backend/models/db.py.
// The UI shows priority tiers as letters; tierLabel(1) -> 'A', tierLabel(1, { long: true }) -> 'Tier A'.
const TIER_LETTERS = { 1: 'A', 2: 'B', 3: 'C' }
export const tierLabel = (tier, { long = false } = {}) => {
  const letter = TIER_LETTERS[tier]
  if (!letter) return long ? t`Untiered` : '—'
  return long ? t`Tier ${letter}` : letter
}
