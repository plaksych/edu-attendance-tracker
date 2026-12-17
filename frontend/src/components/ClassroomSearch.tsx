import { useId, useState } from 'react'

type Props = {
  rooms: Map<string, string>
  value: string
  onChange: (id: string) => void
}

export function ClassroomSearch({ rooms, value, onChange }: Props) {
  const id = useId()
  const [draft, setDraft] = useState('')
  const [open, setOpen] = useState(false)
  const [index, setIndex] = useState(0)
  const query = draft.trim().toLowerCase()
  const matches = [...rooms].filter(([, number]) => number.toLowerCase().includes(query))
    .sort(([, a], [, b]) => {
      const rank = (number: string) => number.toLowerCase() === query ? 0 : number.toLowerCase().startsWith(query) ? 1 : 2
      return rank(a) - rank(b) || a.localeCompare(b, 'ru', { numeric: true })
    })
  const visible = open && rooms.size > 0
  const active = matches[index]

  function select(room: string) {
    setOpen(false)
    setDraft('')
    if (room !== value) onChange(room)
  }

  return <div className="field classroom-search">
    <label htmlFor={id}>Аудитория</label>
    <input id={id} className="input" required role="combobox" autoComplete="off"
      placeholder="Введите номер" value={draft || rooms.get(value) || ''}
      aria-autocomplete="list" aria-expanded={visible}
      aria-controls={visible ? id + '-rooms' : undefined}
      aria-activedescendant={visible && active ? id + '-' + active[0] : undefined}
      onFocus={e => { e.target.select(); setIndex(0); setOpen(true) }}
      onClick={() => setOpen(true)}
      onBlur={() => { setOpen(false); if (value) setDraft('') }}
      onChange={e => {
        const text = e.target.value
        setDraft(text)
        setIndex(0)
        setOpen(true)
        const exact = [...rooms].filter(([, number]) => number.toLowerCase() === text.trim().toLowerCase())
        onChange(exact.length === 1 ? exact[0][0] : '')
      }}
      onKeyDown={e => {
        if (e.key === 'Escape' && visible) {
          e.stopPropagation()
          setOpen(false)
        } else if (e.key === 'Enter' && visible) {
          e.preventDefault()
          if (active) select(active[0])
        } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault()
          setOpen(true)
          const next = !visible ? 0 : Math.max(0, Math.min(matches.length - 1, index + (e.key === 'ArrowDown' ? 1 : -1)))
          setIndex(next)
          document.getElementById(id + '-' + matches[next]?.[0])?.scrollIntoView?.({ block: 'nearest' })
        }
      }} />
    {visible && <div className="classroom-results" role="listbox" id={id + '-rooms'} aria-label="Аудитории">
      {matches.map(([room, number], i) =>
        <div key={room} role="option" id={id + '-' + room} aria-selected={index === i}
          onMouseDown={e => e.preventDefault()} onClick={() => select(room)}>{number}</div>)}
      {!matches.length && <div role="status">Аудитория не найдена</div>}
    </div>}
  </div>
}
