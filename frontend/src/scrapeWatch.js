// Run types that add jobs to the feed. A finished one means the counts may have moved.
export const SCRAPE_TYPES = ['scrape_all', 'search_run', 'company_scrape', 'linkedin_import']

// The latest run of each type, reduced to the ones that have finished.
// A run still in progress has no finished_at and is left out, so it never fires on its own.
export const finishedKeys = (runs) => new Set(
  runs.filter((r) => r && r.finished_at).map((r) => `${r.id}@${r.finished_at}`),
)

// True when `next` holds a finished run that `prev` did not.
// `prev` is null on the first read, which only records what is already there.
export const scrapeFinished = (prev, next) => prev != null && [...next].some((k) => !prev.has(k))
