import type { TraceStep } from '../api/traces'

/** What happened in this step, in a few words. */
export function stepTitle(step: TraceStep): string {
  switch (step.kind) {
    case 'model':
      if (step.calls.length === 0) return 'Wrote the answer'
      return `Asked for ${step.calls.map((call) => call.name).join(', ')}`
    case 'tool':
      return `Ran ${step.tool_name}`
    case 'approval':
      return 'A person decided'
    case 'error':
      return 'The provider refused the tool call'
    case 'retry':
      return 'The provider did not answer'
  }
}

export function duration(ms: number | null): string {
  if (ms === null) return ''
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

/** Broken JSON is shown as it is: it is exactly what the model wrote. */
export function prettyArguments(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

/** "#runs/12" → 12, "#runs" → null, anything else → undefined (not this page). */
export function runInHash(hash: string): number | null | undefined {
  const match = /^#runs(?:\/(\d+))?$/.exec(hash)
  if (!match) return undefined
  return match[1] ? Number(match[1]) : null
}
