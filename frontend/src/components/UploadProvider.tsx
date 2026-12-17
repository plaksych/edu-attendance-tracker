import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { api } from '../api/client'
import type { RecognitionUpload } from '../api/types'

export type UploadInput = Parameters<typeof api.uploadRecognition>[0]
type Transfer = { input: UploadInput; percent: number; error?: string }

function useTransfers() {
  const [transfers, setTransfers] = useState<Transfer[]>([])
  const [latest, setLatest] = useState<RecognitionUpload | null>(null)
  const running = useRef(new Set<string>())
  const remove = (key: string) => setTransfers(items => items.filter(t => t.input.idempotency_key !== key))

  async function send(input: UploadInput) {
    const key = input.idempotency_key
    if (running.current.has(key)) return
    running.current.add(key)
    setTransfers(items => [{ input, percent: 0 }, ...items.filter(t => t.input.idempotency_key !== key)])
    const update = (patch: Partial<Transfer>) => setTransfers(items => items.map(t =>
      t.input.idempotency_key === key ? { ...t, ...patch } : t))
    try {
      const upload = await api.uploadRecognition(input, percent => update({ percent }))
      setLatest(upload)
      remove(key)
    } catch (error) {
      update({ error: error instanceof Error ? error.message : 'Не удалось отправить файл' })
    } finally {
      running.current.delete(key)
    }
  }

  const busy = transfers.some(t => !t.error)
  useEffect(() => {
    if (!busy) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy])
  return { transfers, latest, send, remove }
}

const UploadContext = createContext<ReturnType<typeof useTransfers> | null>(null)

export function UploadProvider({ children }: { children: ReactNode }) {
  return <UploadContext.Provider value={useTransfers()}>{children}</UploadContext.Provider>
}

export function useUploads() {
  const context = useContext(UploadContext)
  if (!context) throw new Error('UploadProvider is missing')
  return context
}

export function TransferList() {
  const { transfers, send, remove } = useUploads()
  return transfers.map(({ input, percent, error }) => (
    <div key={input.idempotency_key} className="upload-transfer">
      <strong>{input.label || input.file.name}</strong>
      {error ? <>
        <span role="alert">{error}</span>
        <div>
          <button type="button" className="btn btn--sm" onClick={() => void send(input)}>Повторить отправку</button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => remove(input.idempotency_key)}>Убрать</button>
        </div>
      </> : <>
        <span role="status">{percent === 100 ? 'Сохранение на сервере…' : `Загрузка · ${percent}%`}</span>
        <progress aria-label={input.file.name} value={percent} max={100} />
      </>}
    </div>
  ))
}
