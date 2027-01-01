import { expect, test } from 'vitest'

import { parseAnswer } from './markdown'

const text = (value: string) => ({ kind: 'text', text: value })

test('paragraphs, lists, bold and code', () => {
  const answer = 'Two trucks:\n\n- **S001** to `WH-PHL`\n- S004\n\n1. First'
  expect(parseAnswer(answer)).toEqual([
    { kind: 'paragraph', lines: [[text('Two trucks:')]] },
    {
      kind: 'bullets',
      lines: [
        [{ kind: 'bold', text: 'S001' }, text(' to '), { kind: 'code', text: 'WH-PHL' }],
        [text('S004')],
      ],
    },
    { kind: 'numbers', lines: [[text('First')]] },
  ])
})

test('images, links and HTML stay visible text', () => {
  for (const attack of [
    '![x](https://example.com/?d=secret)',
    '[click](javascript:alert(1))',
    '<img src=x onerror=alert(1)>',
  ]) {
    expect(parseAnswer(attack)).toEqual([{ kind: 'paragraph', lines: [[text(attack)]] }])
  }
})

test('unfinished marks are just text', () => {
  expect(parseAnswer('2 ** 3 and `x')).toEqual([
    { kind: 'paragraph', lines: [[text('2 ** 3 and `x')]] },
  ])
})
