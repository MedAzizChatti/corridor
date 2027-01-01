import { expect, test } from 'vitest'

import type { ScheduleRow } from '../api/agent'
import { barLengths, delay, groupLabel, metricValue, timeScale } from './charts'

test('numbers are written for people', () => {
  expect([delay(88), delay(-5), delay(0)]).toEqual(['+88 min', '−5 min', 'on time'])
  expect(metricValue(0.667, 'on_time_rate')).toBe('67%')
  expect(metricValue(12.4, 'average_delay')).toBe('12 min')
  expect(groupLabel('2026-10-28', 'day')).toBe('Wed, Oct 28')
})

test('a rate is drawn against 100%, a count against the largest', () => {
  expect(barLengths([0.5, 0.25], 'on_time_rate')).toEqual([50, 25])
  expect(barLengths([20, 10], 'deliveries')).toEqual([100, 50])
  expect(barLengths([-3, 6], 'average_delay')).toEqual([0, 100])
  expect(barLengths([0], 'deliveries')).toEqual([0])
})

test('the time scale covers whole hours and has few ticks', () => {
  const row = {
    planned_departure: '2026-10-29T12:20:00Z',
    departure: '2026-10-29T12:21:00Z',
    planned_arrival: '2026-10-29T17:00:00Z',
    expected_arrival: '2026-10-29T21:40:00Z',
  } as ScheduleRow
  const scale = timeScale([row])
  expect(scale.at('2026-10-29T12:00:00Z')).toBe(0)
  expect(scale.at('2026-10-29T17:00:00Z')).toBe(50)
  expect(scale.at('2026-10-29T22:00:00Z')).toBe(100)
  expect(scale.ticks.map((t) => t.slice(11, 13))).toEqual(['12', '14', '16', '18', '20'])
})
