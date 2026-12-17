// Companies screen: sections by first letter, and hidden companies.
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Companies from '../screens/companies/Companies'
import { groupByLetter, letterOf } from '../screens/companies/letters'

vi.mock('../api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))
const api = (await import('../api')).default

const company = (name, over = {}) => ({
  id: name.toLowerCase(), name, tier: 2, active: false, hidden: false, aliases: [], scrape_urls: [],
  detected_scrape_types: {}, selected_resume_ids: [], title_exclude_keywords: [], ...over,
})
let rows
const mount = async (list) => {
  rows = list
  render(<MemoryRouter><Companies /></MemoryRouter>)
  await waitFor(() => expect(screen.getByText(new RegExp(`^${list.length} tracked`))).toBeTruthy())
}
const letter = (l) => screen.getByRole('button', { name: new RegExp(`^${l} ?\\d+`) })
const search = (q) => fireEvent.change(screen.getByLabelText('Search companies'), { target: { value: q } })

beforeEach(() => {
  localStorage.clear()
  api.get.mockReset(); api.patch.mockReset(); api.post.mockReset()
  api.get.mockImplementation(async (path) => ({ data: path === '/companies' ? rows : path === '/resumes' || path === '/monitor/active' ? [] : {} }))
  // the server's rule: hiding pauses, activating shows
  api.patch.mockImplementation(async (path, body) => {
    const id = path.split('/').pop()
    const extra = body.hidden ? { active: false } : body.active ? { hidden: false } : {}
    rows = rows.map((c) => (c.id === id ? { ...c, ...body, ...extra } : c))
    return { data: {} }
  })
  api.post.mockResolvedValue({ data: {} })
})

describe('letterOf', () => {
  it.each([['Alan', 'A'], ['équativ', 'E'], [' Plaid', 'P'], ['3M', '#'], ['', '#'], [null, '#']])('%s -> %s', (name, want) => {
    expect(letterOf(name)).toBe(want)
  })
  it('orders sections alphabetically with # last and keeps the order inside one', () => {
    const list = ['3M', 'Beta', 'Azur', 'Alan'].map((name) => ({ name }))
    expect(groupByLetter(list).map(([l, r]) => [l, r.map((c) => c.name)])).toEqual([['A', ['Azur', 'Alan']], ['B', ['Beta']], ['#', ['3M']]])
  })
})

describe('letter sections', () => {
  it('starts folded and remembers an opened letter', async () => {
    await mount([company('Alan'), company('Beta')])
    expect(screen.queryByText('Alan')).toBeNull()
    fireEvent.click(letter('A'))
    expect(screen.getByText('Alan')).toBeTruthy()
    expect(screen.queryByText('Beta')).toBeNull()
    expect(JSON.parse(localStorage.getItem('company_open_letters'))).toEqual(['A'])
  })

  it('a search opens the matching letters, which can be folded, and clearing it restores the folds', async () => {
    await mount([company('Alan'), company('Beta')])
    search('a')
    expect(screen.getByText('Alan')).toBeTruthy()
    expect(screen.getByText('Beta')).toBeTruthy()
    fireEvent.click(letter('B'))
    expect(screen.queryByText('Beta')).toBeNull()
    search('')
    expect(screen.queryByText('Alan')).toBeNull()
    expect(JSON.parse(localStorage.getItem('company_open_letters'))).toEqual([])
  })

  it('flags a folded letter that holds a failing company', async () => {
    await mount([company('Alan', { active: true, last_error: 'boom' }), company('Beta')])
    expect(screen.getByTitle('1 company needs attention')).toBeTruthy()
  })

  it('opens the letter of a company just added', async () => {
    await mount([company('Alan')])
    fireEvent.click(screen.getByText('+ Add company'))
    rows = [...rows, company('Zed')]
    fireEvent.change(screen.getByLabelText('Company name'), { target: { value: 'Zed' } })
    fireEvent.click(screen.getByText('Save'))
    expect(await screen.findByText('Zed')).toBeTruthy()
  })
})

describe('hidden companies', () => {
  const tick = (name) => screen.getByRole('checkbox', { name: `Show ${name} in the list` })
  const patches = () => api.patch.mock.calls.map(([path, body]) => [path.split('/').pop(), body])

  it('unticking hides the company, and Undo restores its active state', async () => {
    await mount([company('Alan', { active: true }), company('Azur')])
    fireEvent.click(letter('A'))
    fireEvent.click(tick('Alan'))
    await waitFor(() => expect(screen.queryByText('Alan')).toBeNull())
    expect(screen.getByText('Azur')).toBeTruthy()
    expect(screen.getByText(/· 1 hidden$/)).toBeTruthy()
    expect(screen.queryByText('Save changes')).toBeNull()   // the drawer stayed closed
    fireEvent.click(screen.getByText('Undo'))
    expect(await screen.findByText('Alan')).toBeTruthy()
    expect(patches()).toEqual([['alan', { hidden: true }], ['alan', { hidden: false, active: true }]])
  })

  it('a key press on the tick does not open the drawer', async () => {
    await mount([company('Alan')])
    fireEvent.click(letter('A'))
    fireEvent.keyDown(tick('Alan'), { key: 'Enter' })
    await waitFor(() => expect(patches()).toEqual([['alan', { hidden: true }]]))
    expect(screen.queryByText('Save changes')).toBeNull()
  })

  it('Show all opens every letter with the hidden companies, and off restores the folds', async () => {
    await mount([company('Alan'), company('Beta', { hidden: true })])
    expect(screen.queryByRole('button', { name: /^B ?\d/ })).toBeNull()
    fireEvent.click(screen.getByText('Show all'))
    expect(screen.getByText('Alan')).toBeTruthy()
    expect(tick('Beta').getAttribute('aria-checked')).toBe('false')
    expect(tick('Alan').getAttribute('aria-checked')).toBe('true')
    fireEvent.click(tick('Beta'))
    await waitFor(() => expect(tick('Beta').getAttribute('aria-checked')).toBe('true'))
    expect(patches()).toEqual([['beta', { hidden: false }]])
    fireEvent.click(screen.getByText('Show all'))
    expect(screen.queryByText('Alan')).toBeNull()
    expect(letter('B')).toBeTruthy()
  })

  it('a search that only matches hidden companies offers Show all', async () => {
    await mount([company('Alan'), company('Beta', { hidden: true })])
    search('beta')
    expect(screen.getByText('Only 1 hidden company matches')).toBeTruthy()
    fireEvent.click(screen.getAllByText('Show all').pop())
    expect(screen.getByText('Beta')).toBeTruthy()
  })

  it('bulk activation skips hidden companies, even with Show all on', async () => {
    await mount([company('Alan'), company('Beta', { hidden: true })])
    fireEvent.click(screen.getByText('Show all'))
    fireEvent.click(screen.getByText('Make 1 active'))
    await waitFor(() => expect(patches()).toEqual([['alan', { active: true }]]))
  })
})
