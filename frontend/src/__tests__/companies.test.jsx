// Companies screen: sections by first letter, and hidden companies.
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react'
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
const letter = (l) => screen.getByRole('button', { name: new RegExp(`^${l} ?\\(\\d+\\)`) })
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

  const toggleAll = () => fireEvent.click(screen.getByText('Show all'))

  it('boxes appear only with Show all, and their column keeps its width', async () => {
    await mount([company('Alan')])
    fireEvent.click(letter('A'))
    const tickCell = () => screen.getByText('Alan').closest('.v2-crow').firstElementChild
    const off = tickCell().style.flex
    expect(off).toBeTruthy()
    expect(screen.queryByRole('checkbox')).toBeNull()
    toggleAll()
    expect(tick('Alan').getAttribute('aria-checked')).toBe('true')
    expect(tickCell().style.flex).toBe(off)
  })

  it('unticking hides the company once Show all is off, and Undo restores its active state', async () => {
    await mount([company('Alan', { active: true }), company('Azur')])
    fireEvent.click(letter('A'))
    toggleAll()
    fireEvent.click(tick('Alan'))
    await waitFor(() => expect(tick('Alan').getAttribute('aria-checked')).toBe('false'))
    expect(screen.getByText(/· 1 hidden$/)).toBeTruthy()
    expect(screen.queryByText('Save changes')).toBeNull()   // the drawer stayed closed
    toggleAll()
    expect(screen.queryByText('Alan')).toBeNull()
    expect(screen.getByText('Azur')).toBeTruthy()
    fireEvent.click(screen.getByText('Undo'))
    expect(await screen.findByText('Alan')).toBeTruthy()
    expect(patches()).toEqual([['alan', { hidden: true }], ['alan', { hidden: false, active: true }]])
  })

  it('a key press on the tick does not open the drawer', async () => {
    await mount([company('Alan')])
    fireEvent.click(letter('A'))
    toggleAll()
    fireEvent.keyDown(tick('Alan'), { key: 'Enter' })
    await waitFor(() => expect(patches()).toEqual([['alan', { hidden: true }]]))
    expect(screen.queryByText('Save changes')).toBeNull()
  })

  it('Show all adds the hidden companies and leaves the letters as they are', async () => {
    await mount([company('Alan'), company('Azur', { hidden: true }), company('Beta', { hidden: true }), company('Cisco')])
    fireEvent.click(letter('A'))
    expect(screen.queryByRole('button', { name: /^B ?\(\d/ })).toBeNull()
    toggleAll()
    expect(screen.getByText('Azur')).toBeTruthy()
    expect(letter('B').getAttribute('aria-expanded')).toBe('false')
    expect(letter('C').getAttribute('aria-expanded')).toBe('false')
    toggleAll()
    expect(screen.getByText('Alan')).toBeTruthy()
    expect(screen.queryByText('Azur')).toBeNull()
    expect(JSON.parse(localStorage.getItem('company_open_letters'))).toEqual(['A'])
  })

  it('Show all ignores the tier filter, locks its buttons, and brings the filter back when turned off', async () => {
    await mount([company('Alan', { tier: 1 }), company('Azur', { tier: 2 }), company('Axa', { tier: null })])
    fireEvent.click(letter('A'))
    const tierA = () => screen.getByRole('button', { name: /^Tier A/ })
    fireEvent.click(tierA())
    expect(screen.queryByText('Azur')).toBeNull()
    toggleAll()
    expect(screen.getByText('Azur')).toBeTruthy()
    expect(screen.getByText('Axa')).toBeTruthy()
    for (const name of [/^Tier A/, /^Tier B/, /^Tier C/, /^Untiered/]) {
      const pill = screen.getByRole('button', { name })
      expect(pill.getAttribute('aria-disabled')).toBe('true')
      expect(pill.getAttribute('aria-pressed')).toBe('false')
    }
    fireEvent.click(screen.getByRole('button', { name: /^Tier B/ }))
    toggleAll()
    expect(tierA().getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByText('Alan')).toBeTruthy()
    expect(screen.queryByText('Azur')).toBeNull()
  })

  it('Show all stays as it was after leaving the screen and coming back', async () => {
    const list = [company('Alan'), company('Beta', { hidden: true })]
    const pressed = () => screen.getByText('Show all').getAttribute('aria-pressed')
    await mount(list)
    expect(pressed()).toBe('false')
    toggleAll()
    cleanup()
    await mount(list)
    expect(pressed()).toBe('true')
    expect(letter('B')).toBeTruthy()
    toggleAll()
    cleanup()
    await mount(list)
    expect(pressed()).toBe('false')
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
