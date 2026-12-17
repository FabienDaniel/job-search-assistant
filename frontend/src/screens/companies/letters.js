// The table's sections: one per first letter, accents ignored. Anything outside A-Z goes under '#'.
export const letterOf = (name) => {
  const first = (name || '').trim().normalize('NFD')[0]?.toUpperCase() || ''
  return /[A-Z]/.test(first) ? first : '#'
}

// [[letter, companies]] in alphabetical order with '#' last. Each section keeps the order of `list`.
export const groupByLetter = (list) => {
  const groups = new Map()
  list.forEach((c) => {
    const l = letterOf(c.name)
    if (!groups.has(l)) groups.set(l, [])
    groups.get(l).push(c)
  })
  return [...groups].sort(([a], [b]) => (a === '#') - (b === '#') || a.localeCompare(b))
}
