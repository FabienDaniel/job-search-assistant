// scrapeWatch.js: when the rail decides a scrape has finished and the counts need a reload.
import { describe, it, expect } from 'vitest'
import { finishedKeys, scrapeFinished } from '../scrapeWatch'

const run = (id, finished_at = '2026-12-10T10:00:00Z') => ({ id, finished_at })

describe('scrapeFinished', () => {
  it('only records on the first read', () => {
    expect(scrapeFinished(null, finishedKeys([run('a')]))).toBe(false)
  })
  it('stays quiet when nothing changed', () => {
    const seen = finishedKeys([run('a'), undefined])
    expect(scrapeFinished(seen, finishedKeys([run('a'), undefined]))).toBe(false)
  })
  it('fires on a newly finished run', () => {
    const seen = finishedKeys([run('a'), undefined])
    expect(scrapeFinished(seen, finishedKeys([run('a'), run('b')]))).toBe(true)
  })
  it('ignores a run still in progress', () => {
    const seen = finishedKeys([run('a')])
    expect(scrapeFinished(seen, finishedKeys([run('b', null)]))).toBe(false)
  })
  it('fires when that run finishes', () => {
    const seen = finishedKeys([run('b', null)])
    expect(scrapeFinished(seen, finishedKeys([run('b')]))).toBe(true)
  })
})
