// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { UploadDialog } from '../src/pages/RecognitionPage'
import { api } from '../src/api/client'
import { managementApi } from '../src/api/management'
import type { SessionDetail, RecognitionUpload } from '../src/api/types'
import { today } from '../src/lib/format'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

function open(path = '/') {
  const lesson = {
    id: 8, date: today(), status: 'scheduled',
    schedule: { classroom: { id: 5, number: '315' }, group: { name: 'ИВТ' },
      discipline: { name: 'Базы данных' }, starts_at: '09:00', ends_at: '10:30' },
    measurements: ['06:10','07:20'].map((time, i) => ({ id: i+1, type: i ? 'before_end' : 'after_start',
      planned_at: today() + 'T' + time + ':00Z', captures: [], status: 'scheduled' })),
  } as SessionDetail
  vi.spyOn(api, 'getSession').mockResolvedValue(lesson)
  vi.spyOn(api, 'getSessions').mockResolvedValue([lesson])
  vi.spyOn(managementApi, 'capabilities').mockResolvedValue({
    profile: 'test', max_size_bytes: 1000, max_duration_seconds: 600, max_video_dimension: 4096,
    max_pixels: 8000000, formats: ['mp4'], sample_rate_fps: { min: 1, max: 4 }, confidence: { min: 0.1, max: 0.9 },
  })
  const send = vi.spyOn(api, 'uploadRecognition').mockResolvedValue({ id: 1 } as RecognitionUpload)
  render(<MemoryRouter initialEntries={[path]}><UploadDialog onClose={vi.fn()} onCreated={vi.fn()} /></MemoryRouter>)
  return send
}

it('selects the nearest measurement for the recording and submits the binding', async () => {
  const send = open()
  expect(screen.queryByLabelText(/Порог/)).toBeNull()
  fireEvent.click(screen.getByLabelText('Учесть в посещаемости'))
  const room = screen.getByLabelText('Аудитория')
  fireEvent.change(room, { target: { value: '15' } })
  fireEvent.click(await screen.findByRole('option', { name: '315' }))
  expect(room).toHaveValue('315')
  fireEvent.change(screen.getByLabelText(/Занятие/), { target: { value: '8' } })
  fireEvent.change(await screen.findByLabelText(/Время записи/), { target: { value: '10:17' } })
  expect(screen.getByLabelText(/Замер/)).toHaveValue('2')
  fireEvent.change(screen.getByLabelText('Видео или изображение'), { target: { files: [new File(['video'], 'test.mp4')] } })
  fireEvent.click(screen.getByText('Отправить'))
  await waitFor(() => expect(send).toHaveBeenCalledWith(expect.objectContaining({
    label: `Ауд. 315 · ИВТ · Базы данных · ${today().split('-').reverse().join('.')} 10:17`,
    recording_time: '10:17', classroom_id: 5, session_id: 8, measurement_id: 2,
  })))
})

it('prefills from a session and clears stale selection when date changes', async () => {
  open('/?session_id=8')
  expect(await screen.findByLabelText(/Время записи/)).toHaveValue('09:10')
  fireEvent.change(screen.getByLabelText('Дата записи'), { target: { value: '' } })
  expect(screen.queryByLabelText(/Время записи/)).toBeNull()
  expect(screen.getByText('Отправить')).toBeDisabled()
  fireEvent.click(screen.getByLabelText('Учесть в посещаемости'))
  expect(screen.getByText('Отправить')).toBeEnabled()
})

it('filters rooms, accepts Enter and resets the lesson when the number changes', async () => {
  open('/?session_id=8')
  await screen.findByLabelText(/Время записи/)
  const room = screen.getByLabelText('Аудитория')
  await waitFor(() => expect(room).toHaveValue('315'))
  fireEvent.change(room, { target: { value: '999' } })
  expect(screen.getByText('Аудитория не найдена')).toBeInTheDocument()
  expect(screen.getByLabelText(/Занятие/)).toBeDisabled()
  expect(screen.queryByLabelText(/Время записи/)).toBeNull()
  fireEvent.change(room, { target: { value: '31' } })
  fireEvent.keyDown(room, { key: 'Enter' })
  expect(room).toHaveValue('315')
  expect(screen.queryByRole('listbox')).toBeNull()
  expect(screen.getByLabelText(/Занятие/)).toHaveValue('')
  fireEvent.change(screen.getByLabelText('Дата записи'), { target: { value: '' } })
  expect(screen.getByLabelText('Аудитория')).toHaveValue('')
})

it('keeps a custom title until reset and drops the lesson title when unlinked', async () => {
  open('/?session_id=8')
  const clock = await screen.findByLabelText(/Время записи/)
  const title = screen.getByLabelText('Название материала')
  const prefix = `Ауд. 315 · ИВТ · Базы данных · ${today().split('-').reverse().join('.')}`
  expect(title).toHaveValue(prefix + ' 09:10')
  fireEvent.change(title, { target: { value: 'Свой заголовок' } })
  fireEvent.change(clock, { target: { value: '10:15' } })
  expect(title).toHaveValue('Свой заголовок')
  fireEvent.click(screen.getByText('Вернуть название по расписанию'))
  expect(title).toHaveValue(prefix + ' 10:15')
  fireEvent.click(screen.getByLabelText('Учесть в посещаемости'))
  expect(title).toHaveValue('')
  expect(title).toBeEnabled()
})
