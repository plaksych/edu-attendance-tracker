// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { UploadProvider } from '../src/components/UploadProvider'
import { FramePreview, RecognitionPage } from '../src/pages/RecognitionPage'
import { api } from '../src/api/client'
import { managementApi } from '../src/api/management'
import type { RecognitionUpload } from '../src/api/types'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
it.each(['image', 'video'] as const)('shows the pending %s before inference', type => {
  const upload = { media_type: type, filename: 'input', job: { result: null } } as RecognitionUpload
  const media = { source_url: '/source', annotated_url: null, annotated_unavailable_reason: null, source_unavailable_reason: null, expires_in_seconds: 120 }
  const { container } = render(<FramePreview upload={upload} media={media} refresh={vi.fn()} />)
  expect(container.querySelector(type === 'image' ? 'img' : 'video[controls]')).toHaveAttribute('src', '/source')
})
it('falls back to the original on a broken annotation and offers fresh links', () => {
  const refresh = vi.fn()
  const upload = { media_type: 'image', filename: 'input' } as RecognitionUpload
  const media = { source_url: '/source', annotated_url: '/frame', annotated_unavailable_reason: null, source_unavailable_reason: null, expires_in_seconds: 120 }
  render(<FramePreview upload={upload} media={media} refresh={refresh} />)
  expect(screen.getByRole('img')).toHaveAttribute('src', '/frame')
  fireEvent.error(screen.getByRole('img'))
  expect(screen.getByRole('img')).toHaveAttribute('src', '/source')
  fireEvent.click(screen.getByText('Обновить ссылки'))
  expect(refresh).toHaveBeenCalledOnce()
})
function prepare() {
  vi.spyOn(api, 'getRecognitionUploads').mockResolvedValue([])
  vi.spyOn(api, 'getRecognitionEvaluationSummary').mockResolvedValue({ checked_materials: 0, within_tolerance_count: 0, mean_absolute_error: null, median_absolute_error: null, max_absolute_error: null, mean_relative_error: null })
  vi.spyOn(managementApi, 'capabilities').mockResolvedValue({ profile: 'server_inference', formats: ['png'], max_size_bytes: 1000, max_pixels: 1000000, max_duration_seconds: 10, max_video_dimension: 1920, sample_rate_fps: { min: .1, max: 10 }, confidence: { min: .05, max: .95 } })
  render(<MemoryRouter><UploadProvider><RecognitionPage /></UploadProvider></MemoryRouter>)
  fireEvent.click(screen.getByRole('button', { name: 'Добавить материал' }))
}
it('waits for capabilities, rejects oversized file, and never submits it', async () => {
  const upload = vi.spyOn(api, 'uploadRecognition')
  prepare()
  await waitFor(() => expect(screen.getByLabelText('Видео или изображение')).toBeEnabled())
  fireEvent.change(screen.getByLabelText('Видео или изображение'), { target: { files: [new File(['x'.repeat(1001)], 'frame.png')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  await screen.findByText(/Допустимый размер/)
  expect(upload).not.toHaveBeenCalled()
})
it('reuses the idempotency key after an uncertain network result', async () => {
  const upload = vi.spyOn(api, 'uploadRecognition').mockRejectedValueOnce(new Error('Соединение прервано')).mockResolvedValueOnce({ id: 1, job: { id: 1, status: 'pending', result: null, confidence_threshold: .35 }, filename: 'frame.png', size_bytes: 4, media_type: 'image' } as RecognitionUpload)
  vi.spyOn(api, 'getRecognitionUploadMedia').mockResolvedValue({ source_url: null, annotated_url: null, source_unavailable_reason: null, annotated_unavailable_reason: null, expires_in_seconds: 0 })
  vi.spyOn(managementApi, 'history').mockResolvedValue({ jobs: [], corrections: [] })
  prepare()
  await waitFor(() => expect(screen.getByLabelText('Видео или изображение')).toBeEnabled())
  fireEvent.change(screen.getByLabelText('Видео или изображение'), { target: { files: [new File(['test'], 'frame.png')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  await screen.findByText('Соединение прервано')
  expect(upload).toHaveBeenCalledOnce()
  const key = upload.mock.calls[0][0].idempotency_key
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Повторить отправку' }))
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(2))
  expect(upload.mock.calls[1][0].idempotency_key).toBe(key)
  expect(key).toMatch(/^[a-f\d-]{36}$/)
})

it('opens one selected session, switches annotation and chooses another recording', async () => {
  const items = [1, 2, 3].map(id => ({
    id, session_id: id === 3 ? 9 : 8, filename: 'room-' + id + '.png', size_bytes: 45,
    media_type: 'image', created_at: '2026-12-17T09:00:00Z',
    job: { id, status: 'failed', result: null },
  } as RecognitionUpload))
  vi.spyOn(api, 'getRecognitionUploads').mockResolvedValue(items)
  vi.spyOn(api, 'getRecognitionEvaluationSummary').mockResolvedValue({ checked_materials: 0, within_tolerance_count: 0, mean_absolute_error: null, median_absolute_error: null, max_absolute_error: null, mean_relative_error: null })
  vi.spyOn(managementApi, 'history').mockResolvedValue({ jobs: [], corrections: [] })
  const media = vi.spyOn(api, 'getRecognitionUploadMedia').mockImplementation(async id => ({
    source_url: '/source/' + id, annotated_url: '/frame/' + id, annotated_unavailable_reason: null, source_unavailable_reason: null, expires_in_seconds: 120,
  }))
  render(<MemoryRouter><UploadProvider><RecognitionPage /></UploadProvider></MemoryRouter>)
  const first = await screen.findByRole('button', { name: /Занятие №8/ })
  expect(media).not.toHaveBeenCalled()
  fireEvent.click(first)
  expect(await screen.findByRole('img')).toHaveAttribute('src', '/frame/1')
  fireEvent.click(screen.getByRole('button', { name: 'Оригинал' }))
  expect(screen.getByRole('img')).toHaveAttribute('src', '/source/1')
  fireEvent.click(screen.getByRole('button', { name: 'Разметка' }))
  expect(screen.getByRole('img')).toHaveAttribute('src', '/frame/1')
  fireEvent.change(screen.getByLabelText('Материал занятия'), { target: { value: '2' } })
  expect(await screen.findByRole('img')).toHaveAttribute('src', '/frame/2')
  fireEvent.click(screen.getByRole('button', { name: /Занятие №9/ }))
  expect(await screen.findByRole('img')).toHaveAttribute('src', '/frame/3')
  expect(screen.queryByLabelText('Материал занятия')).toBeNull()
})
