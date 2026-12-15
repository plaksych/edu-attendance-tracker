import { useEffect, useRef, useState } from 'react'
import { api, isStaticData } from '../api/client'
import type { Group, ImportPreview, ImportResult, ScheduleItem, UnscheduledLesson, WeekType } from '../api/types'
import { managementApi } from '../api/management'
import { Modal } from '../components/Modal'
import { WeekBadge } from '../components/WeekBadge'
import { fmtTime } from '../lib/format'
import { useSession } from '../auth/SessionProvider'
import { mayOperate } from '../auth/permissions'

const WEEKDAYS = [
  'Понедельник',
  'Вторник',
  'Среда',
  'Четверг',
  'Пятница',
  'Суббота',
  'Воскресенье',
]

const PREVIEW_ROW_LIMIT = 100
const PAGE_SIZE = 200
type ScheduleView = 'recurring' | 'dated' | 'unscheduled'

function formatScheduleDate(date: string) {
  return date.split('-').reverse().join('.')
}

function downloadReport(exclusions: [string, number[]][], overlapping: number[]) {
  const rows = [
    ...exclusions.flatMap(([reason, numbers]) =>
      numbers.map((number) => ({ number, reason, status: 'Пропущена' }))),
    ...overlapping.map((number) => ({ number, reason: 'Пересечение в расписании', status: 'Будет внесена' })),
  ].sort((a, b) => a.number - b.number)
  const csv = [
    'Строка;Результат;Причина',
    ...rows.map(({ number, reason, status }) => `${number};${status};${reason}`),
  ].join('\r\n')
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'schedule-import-report.csv'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function SchedulePage() {
  const { user } = useSession()
  const [items, setItems] = useState<ScheduleItem[] | null>(null)
  const [unplaced, setUnplaced] = useState<UnscheduledLesson[] | null>(null)
  const [view, setView] = useState<ScheduleView>('recurring')
  const [dateFilter, setDateFilter] = useState('')
  const [unplacedQuery, setUnplacedQuery] = useState('')
  const [displayLimit, setDisplayLimit] = useState(PAGE_SIZE)
  const [groups, setGroups] = useState<Group[]>([])
  const [groupFilter, setGroupFilter] = useState<number | ''>('')
  const [weekFilter, setWeekFilter] = useState<'all' | WeekType>('all')
  const [error, setError] = useState<string | null>(null)
  const [importResult, setImportResult] = useState<ImportResult | null>(null)
  const [uploading, setUploading] = useState(false)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    api
      .getGroups()
      .then(setGroups)
      .catch((e: Error) => setError(e.message))
  }, [])

  useEffect(() => {
    setItems(null)
    api
      .getSchedule(groupFilter === '' ? undefined : { group_id: groupFilter })
      .then(setItems)
      .catch((e: Error) => setError(e.message))
  }, [groupFilter])

  useEffect(() => {
    if (view === 'unscheduled' && unplaced === null) {
      managementApi.unscheduledSchedule().then(setUnplaced).catch((e: Error) => setError(e.message))
    }
  }, [view, unplaced])

  const handleUpload = async (file: File) => {
    setUploading(true)
    setError(null)
    setImportResult(null)
    try {
      setPreview(await managementApi.previewSchedule(file))
      setConfirmError(null)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setUploading(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  const confirmImport = async () => {
    if (!preview || uploading) return
    setUploading(true); setConfirmError(null)
    try {
      setImportResult(await managementApi.confirmSchedule(preview.preview_id))
      setPreview(null)
      const [nextItems, nextGroups] = await Promise.all([api.getSchedule(groupFilter === '' ? undefined : { group_id: groupFilter }), api.getGroups()])
      setItems(nextItems)
      setGroups(nextGroups)
      setUnplaced(null)
    } catch (e) { setConfirmError((e as Error).message) }
    finally { setUploading(false) }
  }

  const dates = [...new Set((items ?? []).flatMap((item) => item.on_date ? [item.on_date] : []))].sort()
  const visible = (items ?? []).filter((item) => view === 'dated'
    ? item.on_date && (dateFilter === '' || dateFilter === item.on_date)
    : !item.on_date && (weekFilter === 'all' || item.week_type === 'every' || item.week_type === weekFilter))
  const byDay = new Map<string, ScheduleItem[]>()
  for (const item of visible.slice(0, displayLimit)) {
    const key = item.on_date ?? String(item.weekday)
    const list = byDay.get(key) ?? []
    list.push(item)
    byDay.set(key, list)
  }
  const search = unplacedQuery.trim().toLowerCase()
  const visibleUnplaced = (unplaced ?? []).filter((item) => `${item.group} ${item.discipline}`.toLowerCase().includes(search))
  const exclusions = Object.entries(preview?.excluded ?? {})
  const overlapping = preview?.overlapping_rows ?? []

  return (
    <>
      <header className="page-header">
        <div>
          <h1>Расписание</h1>
          <p>Регулярные и разовые занятия</p>
        </div>
        <div className="page-header__actions">
          {!isStaticData && <select
            aria-label="Вид расписания"
            className="select"
            value={view}
            onChange={(e) => {
              setView(e.target.value as ScheduleView)
              setDisplayLimit(PAGE_SIZE)
            }}
          >
            <option value="recurring">Регулярные</option>
            <option value="dated">Разовые</option>
            <option value="unscheduled">Без времени</option>
          </select>}
          {view !== 'unscheduled' && <select
            aria-label="Группа"
            className="select"
            value={groupFilter}
            onChange={(e) => {
              setGroupFilter(e.target.value === '' ? '' : Number(e.target.value))
              setDateFilter('')
              setDisplayLimit(PAGE_SIZE)
            }}
          >
            <option value="">Все группы</option>
            {groups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.name}
              </option>
            ))}
          </select>}
          {view === 'recurring' && <select
            aria-label="Неделя"
            className="select"
            value={weekFilter}
            onChange={(e) => {
              setWeekFilter(e.target.value as 'all' | WeekType)
              setDisplayLimit(PAGE_SIZE)
            }}
          >
            <option value="all">Обе недели</option>
            <option value="white">Белая неделя</option>
            <option value="green">Зелёная неделя</option>
          </select>}
          {view === 'dated' && <select
            aria-label="Дата занятия"
            className="select"
            value={dateFilter}
            onChange={(e) => {
              setDateFilter(e.target.value)
              setDisplayLimit(PAGE_SIZE)
            }}
          >
            <option value="">Все даты</option>
            {dates.map((date) => <option key={date} value={date}>{formatScheduleDate(date)}</option>)}
          </select>}
          {view === 'unscheduled' && <input
            aria-label="Поиск по группе или дисциплине"
            className="select"
            placeholder="Группа или дисциплина"
            value={unplacedQuery}
            onChange={(e) => {
              setUnplacedQuery(e.target.value)
              setDisplayLimit(PAGE_SIZE)
            }}
          />}
          {!isStaticData && user && mayOperate(user.role) && (
            <>
              <a className="btn btn--ghost" href="/api/v1/schedule/template" download>
                Шаблон
              </a>
              <input
                ref={fileInput}
                type="file"
                accept=".xls,.xlsx"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (file) handleUpload(file)
                }}
              />
              <button className="btn" disabled={uploading} onClick={() => fileInput.current?.click()}>
                {uploading ? 'Загрузка…' : 'Загрузить из Excel'}
              </button>
            </>
          )}
        </div>
      </header>

      {importResult && (
        <>
          <div className="alert alert--success">
            Импорт завершён: добавлено {importResult.created}, пропущено дублей{' '}
            {importResult.skipped}
            {Boolean(importResult.unscheduled) && `. В списке «Без времени»: ${importResult.unscheduled}.`}
          </div>
          {importResult.errors.length > 0 && (
            <div className="alert alert--error">
              Часть строк не распознана:
              <ul className="upload-errors">
                {importResult.errors.slice(0, 10).map((err) => (
                  <li key={err}>{err}</li>
                ))}
                {importResult.errors.length > 10 && (
                  <li>… и ещё {importResult.errors.length - 10}</li>
                )}
              </ul>
            </div>
          )}
        </>
      )}
      {preview && <Modal title="Предпросмотр импорта" wide onClose={() => { if (!uploading) setPreview(null) }}>
        <p>
          В расписание: {preview.created}. В список «Без времени»: {preview.unscheduled ?? 0}.
          {' '}Дубликатов: {preview.skipped}. Расписание пока не изменено.
        </p>
        <p className="metric-note">Подтверждение доступно до {new Date(preview.expires_at).toLocaleString('ru-RU')}.</p>
        {(exclusions.length > 0 || overlapping.length > 0) && <div className="alert">
          {exclusions.length > 0 && <>
            <p>Строки, которые не войдут в импорт</p>
            <ul>{exclusions.map(([reason, rows]) => <li key={reason}>{reason} — {rows.length}</li>)}</ul>
          </>}
          {overlapping.length > 0 && <p>Пересечения в {overlapping.length} строках сохранятся по исходной выгрузке.</p>}
          <button type="button" className="btn btn--ghost" onClick={() => downloadReport(exclusions, overlapping)}>Скачать отчёт по строкам</button>
        </div>}
        {preview.errors.length > 0 && <div className="alert alert--error" role="alert"><p>Исправьте ошибки в исходном файле. Импорт не применён.</p><ul>{preview.errors.map((message, i) => <li key={i}>{message}</li>)}</ul></div>}
        {preview.rows.length > PREVIEW_ROW_LIMIT && <p className="metric-note">Показаны первые {PREVIEW_ROW_LIMIT} из {preview.rows.length} строк.</p>}
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Строки импорта">
          <table className="table">
            <thead><tr><th>Группа</th><th>Дисциплина</th><th>Преподаватель</th><th>Аудитория</th><th>День</th><th>Время</th></tr></thead>
            <tbody>{preview.rows.slice(0, PREVIEW_ROW_LIMIT).map((row, i) => <tr key={i}>
              <td>{row.group}</td><td>{row.discipline}</td><td>{row.teacher ?? '—'}</td><td>{row.classroom ?? '—'}</td>
              <td>{row.on_date ? formatScheduleDate(row.on_date) : WEEKDAYS[row.weekday - 1]}</td>
              <td>{fmtTime(row.starts_at)} — {fmtTime(row.ends_at)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {confirmError && <p className="alert alert--error" role="alert">{confirmError}</p>}
        <div className="modal__actions">
          <button className="btn btn--ghost" disabled={uploading} onClick={() => setPreview(null)}>Отмена</button>
          <button className="btn" disabled={uploading || preview.errors.length > 0 || (preview.created === 0 && !preview.unscheduled) || new Date(preview.expires_at).getTime() <= Date.now()} onClick={() => void confirmImport()}>
            {uploading ? 'Применение…' : 'Подтвердить импорт'}
          </button>
        </div>
      </Modal>}

      {error && <div className="alert alert--error" role="alert">{error}</div>}
      {view === 'unscheduled' ? (
        unplaced === null ? <div className="loading">Загрузка…</div> : visibleUnplaced.length === 0 ? <div className="empty">Занятий без времени не найдено</div> : <>
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Группа</th><th>Дисциплина</th><th>Тип</th><th>Преподаватель</th><th>Аудитория</th><th>Известный слот</th><th>Неделя</th></tr></thead>
              <tbody>{visibleUnplaced.slice(0, displayLimit).map((item) => <tr key={item.id}>
                <td>{item.group}</td><td>{item.discipline}</td><td>{item.lesson_type ?? '—'}</td><td>{item.teacher ?? '—'}</td><td>{item.classroom ?? '—'}</td>
                <td>{[item.on_date ? formatScheduleDate(item.on_date) : item.weekday ? WEEKDAYS[item.weekday - 1] : '', item.starts_at ? fmtTime(item.starts_at) : ''].filter(Boolean).join(' · ') || '—'}</td>
                <td>{item.week_label ?? '—'}</td>
              </tr>)}</tbody>
            </table>
          </div>
          {visibleUnplaced.length > displayLimit && <button className="btn btn--ghost" onClick={() => setDisplayLimit(displayLimit + PAGE_SIZE)}>Показать ещё</button>}
        </>
      ) : items === null ? (
        <div className="loading">Загрузка…</div>
      ) : visible.length === 0 ? (
        <div className="card empty">
          По выбранным условиям занятий нет
          <button className="btn btn--ghost" onClick={() => { setGroupFilter(''); setWeekFilter('all'); setDateFilter('') }}>Сбросить фильтры</button>
        </div>
      ) : (
        <>
          {[...byDay.entries()].sort(([left], [right]) => left.localeCompare(right)).map(([day, dayItems]) => (
            <section key={day} className="section">
              <h2>{view === 'dated' ? formatScheduleDate(day) : WEEKDAYS[Number(day) - 1]}</h2>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Время</th>
                      <th>Группа</th>
                      <th>Дисциплина</th>
                      {view === 'recurring' && <th>Неделя</th>}
                      <th>Преподаватель</th>
                      <th>Аудитория</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dayItems.map((item) => (
                      <tr key={item.id}>
                        <td className="num">
                          {fmtTime(item.starts_at)}–{fmtTime(item.ends_at)}
                        </td>
                        <td className="cell-main">{item.group.name}</td>
                        <td>
                          {item.discipline.name}
                          {item.lesson_type && (
                            <span style={{ color: 'var(--text-faint)', fontSize: 12.5 }}>
                              {' '}
                              ({item.lesson_type})
                            </span>
                          )}
                        </td>
                        {view === 'recurring' && <td>
                          <WeekBadge week={item.week_type} />
                          {item.week_phase && <small> Неделя {item.week_phase} цикла</small>}
                        </td>}
                        <td>{item.teacher?.full_name ?? '—'}</td>
                        <td>{item.classroom?.number ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
          {visible.length > displayLimit && <button className="btn btn--ghost" onClick={() => setDisplayLimit(displayLimit + PAGE_SIZE)}>Показать ещё</button>}
        </>
      )}
    </>
  )
}
