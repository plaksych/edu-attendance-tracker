import { useId, useRef, useState } from 'react'

type Props = {
  options: Map<string, string>
  value: string
  onChange: (id: string) => void
  label: string
  placeholder: string
  all?: string
  required?: boolean
  compact?: boolean
}

const collator = new Intl.Collator('ru', { numeric: true, sensitivity: 'base' })

export function SearchField({ options, label, placeholder, value, onChange, all, required, compact }: Props) {
  const id = useId()
  const list = useRef<HTMLDivElement>(null)
  const [draft, setDraft] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [index, setIndex] = useState(0)
  const query = draft?.trim().toLowerCase() ?? ''
  const rank = (name: string) => name.toLowerCase() === query ? 0 : name.toLowerCase().startsWith(query) ? 1 : 2
  const matches = [...options].filter(([, name]) => name.toLowerCase().includes(query))
    .sort(([, a], [, b]) => rank(a) - rank(b) || collator.compare(a, b))
  if (all && !query) matches.unshift(['', all])
  const visible = open && (options.size > 0 || !!all)
  const active = matches[index]

  function select(key: string) {
    setOpen(false)
    setDraft(null)
    if (key !== value) onChange(key)
  }

  return <div className="field search-field">
    {!compact && <label htmlFor={id}>{label}</label>}
    <input id={id} className="input" required={required} role="combobox" autoComplete="off"
      aria-label={compact ? label : undefined}
      placeholder={all && !value ? all : placeholder} value={draft ?? options.get(value) ?? ''}
      aria-autocomplete="list" aria-expanded={visible}
      aria-controls={visible ? id + '-options' : undefined}
      aria-activedescendant={visible && active ? id + '-' + active[0] : undefined}
      onFocus={e => { e.target.select(); setIndex(0); setOpen(true) }}
      onClick={() => setOpen(true)}
      onBlur={() => { setOpen(false); if (value || !required) setDraft(null) }}
      onChange={e => {
        const text = e.target.value
        setDraft(text)
        setIndex(0)
        setOpen(true)
        if (list.current) list.current.scrollTop = 0
        if (required) {
          const exact = [...options].filter(([, name]) => name.toLowerCase() === text.trim().toLowerCase())
          onChange(exact.length === 1 ? exact[0][0] : '')
        } else if (all && !text && value) onChange('')
      }}
      onKeyDown={e => {
        if (e.nativeEvent.isComposing) return
        if (e.key === 'Escape' && visible) {
          e.stopPropagation()
          setDraft(null)
          setOpen(false)
        } else if (e.key === 'Enter' && visible) {
          e.preventDefault()
          if (active) select(active[0])
        } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault()
          setOpen(true)
          const next = !visible ? 0 : Math.max(0, Math.min(matches.length - 1, index + (e.key === 'ArrowDown' ? 1 : -1)))
          setIndex(next)
          list.current?.children[next]?.scrollIntoView?.({ block: 'nearest' })
        }
      }} />
    {visible && <div ref={list} className="search-results" role="listbox" id={id + '-options'} aria-label={label}>
      {matches.map(([key, name], i) =>
        <div key={key} role="option" id={id + '-' + key} aria-selected={index === i}
          onMouseDown={e => e.preventDefault()} onClick={() => select(key)}>{name}</div>)}
      {!matches.length && <div role="status">{label} не найдена</div>}
    </div>}
  </div>
}

type GroupProps = Pick<Props, 'value' | 'onChange' | 'compact'> & {
  groups: { id: number; name: string }[]
  allowAll?: boolean
}

export function GroupSearch({ groups, allowAll, ...props }: GroupProps) {
  return <SearchField {...props} label="Группа" placeholder="Введите название группы"
    options={new Map(groups.map(g => [String(g.id), g.name]))} all={allowAll ? 'Все группы' : undefined} />
}
