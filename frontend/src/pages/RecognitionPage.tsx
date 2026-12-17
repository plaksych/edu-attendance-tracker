import { lessonRooms } from '../lib/classrooms'
import { TransferList, useUploads, type UploadInput } from '../components/UploadProvider'
import { SearchField } from '../components/SearchField'
import { FormEvent, lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, isStaticData } from '../api/client'
import type {
  RecognitionEvaluationSummary,
  RecognitionStatus,
  RecognitionUpload,
  RecognitionUploadMedia,
} from '../api/types'
import { IconImage, IconRecognition, IconRefresh, IconUpload, IconVideo } from '../components/icons'
import { ProvenanceBadge } from '../components/Provenance'
import { RecognitionHistory } from '../components/RecognitionHistory'
import { managementApi, type Capabilities } from '../api/management'
import type { Session, SessionDetail } from '../api/types'
const LocalRecognitionDialog = import.meta.env.VITE_STATIC_DATA === 'true'
  ? lazy(() => import('../components/LocalRecognitionDialog').then(m => ({ default: m.LocalRecognitionDialog })))
  : null
import { Modal } from '../components/Modal'
import { StatCard } from '../components/StatCard'
import { fmtBytes, fmtClock, fmtTime, today } from '../lib/format'

const ACTIVE_STATUSES = new Set<RecognitionStatus>(['pending', 'processing', 'retry_wait'])

const STATUS_LABEL: Record<RecognitionStatus, string> = {
  pending: 'В очереди',
  processing: 'Обработка',
  retry_wait: 'Повтор',
  completed: 'Готово',
  failed: 'Ошибка',
  cancelled: 'Отменено',
}

const STATUS_TONE: Record<RecognitionStatus, string> = {
  pending: 'gray',
  processing: 'blue',
  retry_wait: 'amber',
  completed: 'green',
  failed: 'red',
  cancelled: 'gray',
}


function Status({ status }: { status: RecognitionStatus }) {
  return <span className={`pill pill--${STATUS_TONE[status]}`}>{STATUS_LABEL[status]}</span>
}

function pct(value: number | null): string {
  return value === null ? '—' : `${Math.round(value * 100)}%`
}

export function FramePreview({ upload, media, refresh }: { upload: RecognitionUpload; media: RecognitionUploadMedia | null; refresh: () => void }) {
  const [annotated, setAnnotated] = useState(true)
  const [broken, setBroken] = useState<string[]>([])
  const [zoom, setZoom] = useState(1)
  const viewport = useRef<HTMLDivElement>(null)
  const center = useRef({ x: 0.5, y: 0.5 })
  const drag = useRef<{ id: number; x: number; y: number } | null>(null)
  const [aspectRatio, setAspectRatio] = useState<number>()
  function changeZoom(next: number) {
    const view = viewport.current
    if (view && view.scrollWidth && view.scrollHeight) {
      center.current = {
        x: (view.scrollLeft + view.clientWidth / 2) / view.scrollWidth,
        y: (view.scrollTop + view.clientHeight / 2) / view.scrollHeight,
      }
    }
    setZoom(next)
  }
  useLayoutEffect(() => {
    const view = viewport.current
    if (!view) return
    view.scrollLeft = zoom === 1 ? 0 : center.current.x * view.scrollWidth - view.clientWidth / 2
    view.scrollTop = zoom === 1 ? 0 : center.current.y * view.scrollHeight - view.clientHeight / 2
  }, [zoom, aspectRatio])
  const frame = media?.annotated_url
  const original = media?.source_url
  const showFrame = !!frame && !broken.includes(frame) && (annotated || !original || broken.includes(original))
  const source = showFrame ? frame : original && !broken.includes(original) ? original : null
  const video = !showFrame && upload.media_type === 'video'
  const failed = () => { if (source) setBroken(urls => [...urls, source]) }
  return (
    <>{broken.length > 0 && <p role="alert">Не удалось открыть {broken.includes(frame ?? '') ? 'размеченный кадр' : 'исходный файл'}. <button className="btn btn--ghost btn--sm" onClick={refresh}>Обновить ссылки</button></p>}
    {source ? <><div className="media-controls">
      {!isStaticData && frame && original && !broken.length && <div className="preview-switch" role="group" aria-label="Вид кадра">
        <button type="button" aria-pressed={!showFrame} onClick={() => setAnnotated(false)}>Оригинал</button>
        <button type="button" aria-pressed={showFrame} onClick={() => setAnnotated(true)}>Разметка</button>
      </div>}
      {!isStaticData && <span>{showFrame ? 'Размеченный кадр' : video ? 'Исходное видео' : 'Исходное изображение'}</span>}
      <label>Масштаб <input aria-label="Масштаб кадра" type="range" min="1" max="3" step="0.25" value={zoom} onChange={e => changeZoom(Number(e.target.value))} /> {Math.round(zoom * 100)}%</label>
      <button className="btn btn--ghost btn--sm" onClick={() => changeZoom(1)}>Сбросить масштаб</button>
    </div>
    <div ref={viewport} className={`media-viewport${zoom > 1 && !video ? ' media-viewport--pan' : ''}`}
      style={{ aspectRatio }} tabIndex={0} role="region" aria-label="Просмотр материала"
      onPointerDown={event => {
        if (zoom === 1 || video || event.button !== 0 || event.pointerType === 'touch') return
        const view = event.currentTarget
        view.setPointerCapture(event.pointerId)
        drag.current = { id: event.pointerId, x: view.scrollLeft + event.clientX, y: view.scrollTop + event.clientY }
      }}
      onPointerMove={event => {
        if (drag.current?.id !== event.pointerId) return
        event.currentTarget.scrollLeft = drag.current.x - event.clientX
        event.currentTarget.scrollTop = drag.current.y - event.clientY
      }}
      onLostPointerCapture={() => { drag.current = null }}>
      <div className="recognition-frame" style={{ width: `${zoom * 100}%`, maxWidth: 'none' }}>
      {video ? <video src={source} onLoadedMetadata={({ currentTarget: v }) => { if (v.videoHeight) setAspectRatio(v.videoWidth / v.videoHeight) }} controls preload="metadata" onError={failed} aria-label={upload.filename} /> :
        <img key={source} src={source} draggable={false} onLoad={({ currentTarget: img }) => { if (img.naturalHeight) setAspectRatio(img.naturalWidth / img.naturalHeight) }} onError={failed} alt={`${isStaticData ? 'Синтетическая схема, не результат инференса' : showFrame ? 'Контрольный кадр' : 'Исходное изображение'}: ${upload.label ?? upload.filename}`} />}
    </div></div></> : <div className="recognition-frame__empty">{media?.source_unavailable_reason ?? media?.annotated_unavailable_reason ?? 'Предпросмотр недоступен'}</div>}</>
  )
}

function freeMeasurements(session: SessionDetail) {
  return session.measurements.filter(m => !m.has_upload && !m.captures.length &&
    (m.status === 'scheduled' || m.status === 'recognizing'))
}

function minutes(clock: string) {
  const [hours, mins] = clock.split(':').map(Number)
  return hours * 60 + mins
}

const labelLimit = 160

function sessionLabel(session: SessionDetail, time: string, room: string) {
  const { group, discipline } = session.schedule
  const classroom = lessonRooms(session.schedule).find(item => String(item.id) === room)
  if (!classroom) return ''
  const prefix = `Ауд. ${classroom.number} · ${group.name} · `
  const suffix = ` · ${session.date.split('-').reverse().join('.')}${time ? ' ' + time : ''}`
  const space = labelLimit - prefix.length - suffix.length
  const subject = discipline.name.length > space
    ? discipline.name.slice(0, space - 1).trimEnd() + '…'
    : discipline.name
  return prefix + subject + suffix
}

export function UploadDialog({ onClose, onSubmit }: { onClose: () => void; onSubmit: (input: UploadInput) => void }) {
  const [params] = useSearchParams()
  const [linked, setLinked] = useState(params.has('session_id'))
  const [day, setDay] = useState(today)
  const [room, setRoom] = useState('')
  const [lessons, setLessons] = useState<Session[] | null>(null)
  const [session, setSession] = useState<SessionDetail | null>(null)
  const [sessionId, setSessionId] = useState(params.get('session_id') ?? '')
  const [measurementId, setMeasurementId] = useState(params.get('measurement_id') ?? '')
  const [time, setTime] = useState('')
  const [lookupError, setLookupError] = useState('')
  const [detailError, setDetailError] = useState('')
  const rooms = new Map(lessons?.flatMap(item =>
    lessonRooms(item.schedule).map(r => [String(r.id), r.number] as const)))
  const options = lessons?.filter(item => lessonRooms(item.schedule).some(r => String(r.id) === room)) ?? []
  const selectedRoom = session && lessonRooms(session.schedule).find(r => String(r.id) === room)
  const available = session ? freeMeasurements(session) : []
  const ready = !linked || (!!session && session.date === day && !!room && !!time &&
    options.some(item => item.id === session.id) && available.some(m => String(m.id) === measurementId))

  function chooseLesson(id: string) {
    setCustomLabel(null)
    setSessionId(id)
    setSession(null)
    setMeasurementId('')
    setTime('')
    setDetailError('')
    setError(null)
  }
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)
  const [configRevision, setConfigRevision] = useState(0)
  const pending = useRef(false)
  const [file, setFile] = useState<File | null>(null)
  const [customLabel, setCustomLabel] = useState<string | null>(null)
  const [standaloneLabel, setStandaloneLabel] = useState('')
  const automaticLabel = linked && session ? sessionLabel(session, time, room) : ''
  const label = linked ? customLabel ?? automaticLabel : standaloneLabel
  const submittedLabel = label.trim() || automaticLabel || undefined
  const [reference, setReference] = useState('')
  const [sampleRate, setSampleRate] = useState('1')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    setConfigError(null)
    managementApi.capabilities().then(value => { if (active) setCapabilities(value) }).catch(e => { if (active) setConfigError(e.message) })
    return () => { active = false }
  }, [configRevision])
  useEffect(() => {
    let active = true
    if (!linked || !day) return
    api.getSessions(day).then(items => {
      if (active) setLessons(items.filter(item => item.status !== 'cancelled'))
    }).catch(e => { if (active) setLookupError(e.message) })
    return () => { active = false }
  }, [linked, day, configRevision])

  useEffect(() => {
    let active = true
    if (!linked || !sessionId) return
    api.getSession(Number(sessionId)).then(value => {
      if (!active) return
      setSession(value)
      setDay(value.date)
      setRoom(current => lessonRooms(value.schedule).some(r => String(r.id) === current)
        ? current : String(value.schedule.classroom?.id ?? ''))
      const free = freeMeasurements(value)
      const first = free.find(m => m.id === Number(params.get('measurement_id')) && sessionId === params.get('session_id'))
        ?? free.find(m => m.type === 'after_start') ?? free[0]
      setMeasurementId(first ? String(first.id) : '')
      setTime(first ? fmtClock(first.planned_at) : '')
    }).catch(e => { if (active) setDetailError(e.message) })
    return () => { active = false }
  }, [linked, sessionId, params, configRevision])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (pending.current || !capabilities) return
    if (!file) {
      setError('Выберите видео или изображение')
      return
    }
    const referencePeopleCount = reference === '' ? undefined : Number(reference)
    if (file.size === 0 || file.size > capabilities.max_size_bytes) { setError(`Допустимый размер: от 1 байта до ${fmtBytes(capabilities.max_size_bytes)}`); return }
    if (!capabilities.formats.includes(file.name.split('.').pop()?.toLowerCase() ?? '')) { setError('Формат файла не поддерживается'); return }
    if (!ready) { setError('Укажите доступное занятие или удалите связь'); return }
    if (referencePeopleCount !== undefined && (!Number.isInteger(referencePeopleCount) || referencePeopleCount < 0)) {
      setError('Эталонное число должно быть целым неотрицательным числом')
      return
    }
    pending.current = true
    onSubmit({
      file,
      idempotency_key: crypto.randomUUID(),
      classroom_id: linked ? Number(room) : undefined,
      recording_time: linked ? time : undefined,
      session_id: linked ? Number(sessionId) : undefined,
      measurement_id: linked ? Number(measurementId) : undefined,
      label: submittedLabel,
      reference_people_count: referencePeopleCount,
      sample_rate_fps: Number(sampleRate),
    })
    onClose()
  }

  return (
    <Modal title="Новый материал" onClose={() => { if (!pending.current) onClose() }}>
      <form className="modal__form" onSubmit={submit}>
        {configError && <div role="alert" className="alert alert--error">{configError}<button type="button" className="btn btn--ghost" onClick={() => setConfigRevision(n => n + 1)}>Повторить</button></div>}
        {!capabilities && !configError && <p role="status">Получение допустимых форматов и лимитов…</p>}
        {capabilities && <p className="metric-note">До {fmtBytes(capabilities.max_size_bytes)} · видео до {capabilities.max_duration_seconds} с · до {capabilities.max_video_dimension} px по стороне · до {capabilities.max_pixels.toLocaleString('ru-RU')} пикселей. Форматы: {capabilities.formats.join(', ')}.</p>}
        <div className="field">
          <label htmlFor="recognition-file">Видео или изображение</label>
          <input
            id="recognition-file"
            className="input file-input"
            type="file"
            disabled={!capabilities}
            accept={capabilities?.formats.map(format => `.${format}`).join(',')}
            onChange={event => setFile(event.target.files?.[0] ?? null)}
          />
          {file && <span className="field__hint">{file.name} · {fmtBytes(file.size)}</span>}
        </div>
        <label className="upload-toggle">
          <input type="checkbox" checked={linked} onChange={e => {
            setLinked(e.target.checked)
            chooseLesson('')
            setRoom('')
            setLessons(null)
            setLookupError('')
          }} />
          Учесть в посещаемости
        </label>
        {linked && <fieldset className="upload-binding">
          <label className="field">Дата записи
            <input required className="input" type="date" value={day} onChange={e => {
              setDay(e.target.value)
              setLessons(null)
              setLookupError('')
              setRoom('')
              chooseLesson('')
            }} />
          </label>
          <SearchField key={day} required label="Аудитория" placeholder="Введите номер" options={rooms} value={room}
            onChange={id => { setRoom(id); chooseLesson('') }} />
          <label className="field upload-span">Занятие
            <select required className="select" disabled={!room} value={sessionId} onChange={e => chooseLesson(e.target.value)}>
              <option value="">Выберите занятие</option>
              {options.map(({ id, schedule: s }) => <option key={id} value={id}>
                {fmtTime(s.starts_at)}–{fmtTime(s.ends_at)} · {s.group.name} · {s.discipline.name}
              </option>)}
            </select>
          </label>
          {(lookupError || detailError) ? <div role="alert" className="upload-span">{lookupError || detailError}
            <button type="button" className="btn btn--ghost" onClick={() => {
              setLookupError(''); setDetailError(''); setConfigRevision(n => n + 1)
            }}>Повторить</button>
          </div> : day && !lessons ? <span className="upload-span">Загрузка занятий…</span>
            : day && !rooms.size ? <span className="upload-span">На эту дату нет созданных занятий с аудиторией.</span>
            : session && !room ? <span className="upload-span">У занятия не указана аудитория.</span>
            : session && !available.length ? <span className="upload-span">Нет свободных замеров. Выберите другое занятие.</span>
            : session && <>
              <span className="upload-span field__hint">{session.schedule.group.name} · {session.schedule.discipline.name}</span>
              {selectedRoom && <span className="upload-span field__hint">Профиль распознавания · {selectedRoom.lecture_hall ? 'Лекционный' : 'Обычный'}</span>}
              <label className="field">Время записи (МСК)
                <input required className="input" type="time" value={time} min={fmtTime(session.schedule.starts_at)}
                  max={fmtTime(session.schedule.ends_at)} onChange={e => {
                    const clock = e.target.value
                    setTime(clock)
                    if (!clock) return
                    const distance = (m: typeof available[number]) => Math.abs(minutes(fmtClock(m.planned_at)) - minutes(clock))
                    const closest = available.reduce((a, b) => distance(a) <= distance(b) ? a : b)
                    setMeasurementId(String(closest.id))
                  }} />
              </label>
              <label className="field">Замер
                <select required className="select" value={measurementId} onChange={e => {
                  setMeasurementId(e.target.value)
                  const next = available.find(m => String(m.id) === e.target.value)
                  if (next && available.some(m => fmtClock(m.planned_at) === time)) setTime(fmtClock(next.planned_at))
                }}>
                  {available.map(m => <option key={m.id} value={m.id}>{m.type === 'after_start' ? 'Первый' : 'Второй'} · {fmtClock(m.planned_at)}</option>)}
                </select>
              </label>
              <span className="upload-span field__hint">Один файл на замер. Результат учитывается не раньше планового времени замера.</span>
            </>}
        </fieldset>}
        <div className="field">
          <label htmlFor="recognition-label">Название материала</label>
          <input id="recognition-label" className="input" value={label} maxLength={labelLimit}
            placeholder={automaticLabel || (linked ? 'Выберите занятие' : 'Необязательно')}
            disabled={linked && !session}
            onChange={event => linked ? setCustomLabel(event.target.value) : setStandaloneLabel(event.target.value)} />
          {automaticLabel && (customLabel === null
            ? <span className="field__hint">Название составлено по расписанию. Его можно изменить.</span>
            : <button type="button" className="btn btn--ghost btn--sm"
                onClick={() => setCustomLabel(null)}>Вернуть название по расписанию</button>)}
        </div>
        <div className="recognition-form-grid">
          <div className="field">
            <label htmlFor="recognition-reference">Эталон, человек</label>
            <input id="recognition-reference" className="input" type="number" min="0" step="1" value={reference} onChange={(event) => setReference(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="recognition-rate">Выборка, кадр/с</label>
            <input id="recognition-rate" className="input" required type="number" min={capabilities?.sample_rate_fps.min} max={capabilities?.sample_rate_fps.max} step="0.1" value={sampleRate} onChange={(event) => setSampleRate(event.target.value)} />
          </div>
        </div>
        {error && <div className="alert alert--error">{error}</div>}
        <div className="modal__actions">
          <button type="button" className="btn btn--ghost" onClick={onClose}>Отмена</button>
          <button className="btn" disabled={!capabilities || !ready}>Отправить</button>
        </div>
      </form>
    </Modal>
  )
}

export function RecognitionPage() {
  const [params] = useSearchParams()
  const { transfers, latest, send } = useUploads()
  const seen = useRef(latest)
  const sequence = useRef(0)
  const [uploads, setUploads] = useState<RecognitionUpload[] | null>(null)
  const [summary, setSummary] = useState<RecognitionEvaluationSummary | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [media, setMedia] = useState<(RecognitionUploadMedia & { uploadId: number; jobId: number }) | null>(null)
  const [loadingMedia, setLoadingMedia] = useState(false)
  const [mediaError, setMediaError] = useState<string | null>(null)
  const [mediaRevision, setMediaRevision] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [dialogOpen, setDialogOpen] = useState(params.has('session_id'))
  const [retrying, setRetrying] = useState(false)
  const retryKeys = useRef(new Map<number, string>())

  const load = useCallback(async () => {
    const requestId = ++sequence.current
    try {
      const [items, nextSummary] = await Promise.all([
        api.getRecognitionUploads(),
        api.getRecognitionEvaluationSummary(),
      ])
      if (requestId !== sequence.current) return
      setUploads(items)
      setSummary(nextSummary)
      setSelectedId(current => items.some(item => item.id === current) ? current : isStaticData ? items[0]?.id ?? null : null)
      setError(null)
    } catch (requestError) {
      if (requestId === sequence.current) setError((requestError as Error).message)
    }
  }, [])

  useEffect(() => {
    if (latest && latest !== seen.current) {
      seen.current = latest
      setUploads(items => [latest, ...(items ?? []).filter(item => item.id !== latest.id)])
      setSelectedId(current => current ?? latest.id)
    }
    void load()
  }, [load, latest])

  const selected = uploads?.find(item => item.id === selectedId) ?? null
  const groups = new Map<string, RecognitionUpload[]>()
  for (const item of uploads ?? []) {
    const key = item.session_id ? 'session-' + item.session_id : 'file-' + item.id
    const group = groups.get(key)
    if (group) group.push(item)
    else groups.set(key, [item])
  }
  const selectedGroup = selected?.session_id ? groups.get('session-' + selected.session_id) : null
  const currentMedia = media && media.uploadId === selected?.id && media.jobId === selected.job.id ? media : null

  useEffect(() => {
    if (!selected) {
      setLoadingMedia(false)
      setMedia(null)
      return
    }
    setLoadingMedia(true)
    setMediaError(null)
    setMedia(null)
    const controller = new AbortController()
    const urls: string[] = []
    const { signal } = controller
    // Keep only this selection in memory. Signed links expire even while the viewer is open.
    async function imageUrl(url: string | null) {
      if (!url?.startsWith('/_media/')) return url
      try {
        const response = await fetch(url, { signal, credentials: 'omit', cache: 'no-store' })
        if (!response.ok || !response.headers.get('content-type')?.startsWith('image/')) return url
        const blob = await response.blob()
        if (signal.aborted) return null
        const local = URL.createObjectURL(blob)
        urls.push(local)
        return local
      } catch {
        return url
      }
    }
    api.getRecognitionUploadMedia(selected.id)
      .then(async value => {
        if (signal.aborted) return
        const [annotated_url, source_url] = await Promise.all([
          imageUrl(value.annotated_url),
          selected.media_type === 'video' ? value.source_url : imageUrl(value.source_url),
        ])
        if (!signal.aborted) setMedia({ ...value, annotated_url, source_url, uploadId: selected.id, jobId: selected.job.id })
      })
      .catch(() => { if (!signal.aborted) setMediaError('Не удалось получить ссылки на медиафайлы.') })
      .finally(() => { if (!signal.aborted) setLoadingMedia(false) })
    return () => {
      controller.abort()
      urls.forEach(url => URL.revokeObjectURL(url))
    }
  }, [selected?.id, selected?.job.status, selected?.job.id, mediaRevision])

  useEffect(() => {
    if (!uploads?.some((item) => ACTIVE_STATUSES.has(item.job.status))) return
    const timer = window.setInterval(() => void load(), 8000)
    return () => window.clearInterval(timer)
  }, [uploads, load])

  const completed = useMemo(
    () => uploads?.filter((item) => item.job.status === 'completed') ?? [],
    [uploads],
  )
  const confidences = completed.map(item => item.job.result?.average_confidence).filter((value): value is number => value !== null && value !== undefined)
  const meanConfidence = confidences.length
    ? confidences.reduce((sum, value) => sum + value, 0) / confidences.length
    : null
  const toleranceRate = summary && summary.checked_materials > 0
    ? summary.within_tolerance_count / summary.checked_materials
    : null

  return (
    <>
      <header className="page-header">
        <div>
          <h1>Распознавание</h1>
          <p>Очередь материалов, контрольные кадры и проверка точности относительно ручного подсчёта</p>
        </div>
        <div className="page-header__actions">
          <button className="icon-button" type="button" aria-label="Обновить данные" title="Обновить данные" onClick={() => void load()}>
            <IconRefresh />
          </button>
          <button className="btn" type="button" onClick={event => { event.currentTarget.focus(); setDialogOpen(true) }}>
            <IconUpload />
            {isStaticData ? 'Проверить файл' : 'Добавить материал'}
          </button>
        </div>
      </header>

      {isStaticData && <div className="recognition-mode">Учебный пример: синтетическая схема и заранее заданное число, без инференса. Проверка своего файла выполняется отдельно в браузере.</div>}
      {error && <div className="alert alert--error" role="alert">{error}</div>}

      <section className="grid grid--stats recognition-stats">
        <StatCard label="Материалов" value={uploads?.length ?? '—'} hint={`${completed.length} завершено`} icon={<IconRecognition />} tone="teal" />
        <StatCard label="В допуске" value={pct(toleranceRate)} hint={summary ? `${summary.within_tolerance_count} из ${summary.checked_materials} · ±15%, минимум 1 чел.` : 'нет разметки'} icon={<IconRecognition />} tone="green" />
        <StatCard label="Средняя ошибка" value={summary?.mean_absolute_error?.toFixed(1) ?? '—'} hint={summary?.max_absolute_error !== null && summary?.max_absolute_error !== undefined ? `максимум ${summary.max_absolute_error} чел.` : 'нет разметки'} icon={<IconRecognition />} tone="amber" />
        <StatCard label="Средняя уверенность" value={pct(meanConfidence)} hint="по завершённым заданиям" icon={<IconRecognition />} tone="blue" />
      </section>

      <section className="recognition-workspace">
        <div className="card recognition-list">
          <div className="recognition-list__head">
            <div>
              <h2>Занятия и материалы</h2>
              <span>{uploads?.length ?? 0} в журнале</span>
            </div>
          </div>
          <TransferList />
          {uploads === null ? (
            <div className="loading">Загрузка…</div>
          ) : uploads.length === 0 ? (
            !transfers.length && <div className="empty">Материалы ещё не добавлены</div>
          ) : (
            <div className="recognition-list__items">
              {Array.from(groups, ([key, group]) => {
                const current = group.find(item => item.id === selectedId)
                const upload = current ?? group[0]
                const result = upload.job.result
                const active = upload.id === selected?.id
                return (
                  <button
                    type="button"
                    className={`recognition-item${active ? ' recognition-item--active' : ''}`}
                    key={key}
                    aria-pressed={active}
                    onClick={() => {
                      if (active) setMediaRevision(n => n + 1)
                      else setSelectedId(upload.id)
                    }}
                  >
                    <span className="recognition-item__icon">{upload.media_type === 'video' ? <IconVideo /> : <IconImage />}</span>
                    <span className="recognition-item__body">
                      <span className="recognition-item__title">{upload.label ?? upload.filename}</span>
                      <span className="recognition-item__meta">{upload.session_id ? `Занятие №${upload.session_id} · материалов: ${group.length}` : upload.filename}</span>
                    </span>
                    <span className="recognition-item__result">
                      <Status status={upload.job.status} />
                      {result && <strong>{result.people_count} чел.</strong>}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <div className="card recognition-inspector">
          {selected ? (
            <>
              <div className="recognition-inspector__head">
                <div>
                  <div className="recognition-inspector__eyebrow">Контрольный кадр</div>
                  <h2>{selected.label ?? selected.filename}</h2>
                </div>
                <Status status={selected.job.status} />
              </div>
              {selected.job.result ? <ProvenanceBadge source={selected.provenance} /> : <span className="provenance">Серверная обработка · результат ещё не получен</span>}
              {selectedGroup && selectedGroup.length > 1 && <label className="field">Материал занятия
                <select className="select" value={selected.id} onChange={e => setSelectedId(Number(e.target.value))}>
                  {selectedGroup.map(item => <option key={item.id} value={item.id}>
                    {item.recorded_at && fmtClock(item.recorded_at)} · {item.filename}
                  </option>)}
                </select>
              </label>}
              {loadingMedia || (!currentMedia && !mediaError) ? <div className="loading">Загрузка кадра…</div> : mediaError ? <div role="alert">{mediaError} <button className="btn btn--ghost" onClick={() => setMediaRevision(n => n + 1)}>Повторить</button></div> : <FramePreview key={`frame-${selected.id}-${selected.job.id}`} upload={selected} media={currentMedia} refresh={() => setMediaRevision(n => n + 1)} />}
              <div className="recognition-inspector__facts">
                <span>{selected.media_type === 'video' ? 'Видео' : 'Изображение'} · {fmtBytes(selected.size_bytes)}</span>
                {selected.session_id && <Link to={`/sessions/${selected.session_id}`}>Занятие №{selected.session_id}
                  {selected.recorded_at && ` · ${fmtClock(selected.recorded_at)}`}</Link>}
                {!isStaticData && <span>{selected.job.lecture_hall ? 'Лекционный' : 'Обычный'} профиль · порог {pct(selected.job.confidence_threshold)}</span>}
                <span>модель {selected.job.model_name} v{selected.job.model_version}</span>
              </div>
              {selected.job.result && (
                <dl className="recognition-metrics">
                  <div><dt>Результат</dt><dd>{selected.job.result.people_count}<small>чел.</small></dd></div>
                  <div><dt>Эталон</dt><dd>{selected.reference_people_count ?? '—'}{selected.reference_people_count !== null && <small>чел.</small>}</dd></div>
                  <div><dt>Ошибка</dt><dd>{selected.job.result.absolute_error ?? '—'}{selected.job.result.absolute_error !== null && <small>чел.</small>}</dd></div>
                  <div><dt>Относительная ошибка</dt><dd>{pct(selected.job.result.relative_error)}</dd></div>
                  <div><dt>Уверенность</dt><dd>{pct(selected.job.result.average_confidence)}</dd></div>
                  <div><dt>Разброс</dt><dd>{selected.job.result.count_stddev.toFixed(2)}</dd></div>
                  <div><dt>Кадров</dt><dd>{selected.job.result.sampled_frames}<small>из {selected.job.result.source_frames}</small></dd></div>
                  <div><dt>Позиция</dt><dd>{Math.round(selected.job.result.representative_frame_ms / 1000)}<small>с</small></dd></div>
                </dl>
              )}
              {selected.job.error && <div className="capture__error">{selected.job.error}</div>}
              <p className="metric-note">Уверенность детектора не равна точности подсчёта. Подсчёт не устанавливает личность.</p>
              {!isStaticData && ['failed', 'completed', 'cancelled'].includes(selected.job.status) && <button className="btn btn--ghost" disabled={retrying} onClick={async () => {
                if (retrying) return
                setRetrying(true)
                const key = retryKeys.current.get(selected.id) ?? crypto.randomUUID()
                retryKeys.current.set(selected.id, key)
                try { const next = await managementApi.retry(selected.id, key); setUploads(items => items?.map(item => item.id === next.id ? next : item) ?? [next]); retryKeys.current.delete(selected.id) }
                catch (e) { setError((e as Error).message) }
                finally { setRetrying(false) }
              }}>{retrying ? 'Создание версии…' : 'Повторить обработку'}</button>}
              <div className="recognition-inspector__footer">
                {!isStaticData && <span>Материал № {selected.id}</span>}
                <span>Создано {fmtClock(selected.created_at)}</span>
                {selected.media_type === 'video' && currentMedia?.source_url && <a href={currentMedia.source_url} target="_blank" rel="noopener noreferrer">Открыть видео</a>}
              </div>
              {!isStaticData && <RecognitionHistory key={`history-${selected.id}`} uploadId={selected.id} jobId={selected.job.id} hasResult={!!selected.job.result} />}
            </>
          ) : <div className="empty">Выберите занятие или материал в списке, чтобы открыть кадр.</div>}
        </div>
      </section>

      {dialogOpen && (LocalRecognitionDialog ? (
        <Suspense fallback={<div className="loading" role="status">Подготовка локальной проверки…</div>}><LocalRecognitionDialog onClose={() => setDialogOpen(false)} /></Suspense>
      ) : (
        <UploadDialog onClose={() => setDialogOpen(false)} onSubmit={send} />
      ))}
    </>
  )
}
