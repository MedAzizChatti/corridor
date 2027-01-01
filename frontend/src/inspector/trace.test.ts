import { expect, test } from 'vitest'

import type { TraceStep } from '../api/traces'
import { duration, prettyArguments, runInHash, stepTitle } from './trace'

const step = (change: Partial<TraceStep>) => ({ kind: 'model', calls: [], ...change }) as TraceStep

test('steps are named by what they did', () => {
  const call = { name: 'get_hazards', arguments: '{}' }
  expect(stepTitle(step({ calls: [call, { ...call, name: 'plan_reroute' }] }))).toBe(
    'Asked for get_hazards, plan_reroute',
  )
  expect(stepTitle(step({}))).toBe('Wrote the answer')
  expect(stepTitle(step({ kind: 'tool', tool_name: 'get_hazards' }))).toBe('Ran get_hazards')
})

test('durations and arguments are readable, and broken JSON stays as it is', () => {
  expect([duration(340), duration(5230), duration(null)]).toEqual(['340 ms', '5.2 s', ''])
  expect(prettyArguments('{"a":1}')).toBe('{\n  "a": 1\n}')
  expect(prettyArguments('{broken')).toBe('{broken')
})

test('the address decides which page is shown', () => {
  expect(runInHash('#runs/12')).toBe(12)
  expect(runInHash('#runs')).toBe(null)
  expect(runInHash('')).toBe(undefined)
  expect(runInHash('#runs/x')).toBe(undefined)
})
