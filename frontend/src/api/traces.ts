export type RunSummary = {
  id: number
  asked_by: string | null
  question: string
  status: string
  sim_time: string
  model_calls: number
  tool_calls: number
  retries: number
  tokens: number
  latency_ms: number
}

export type TraceStep = {
  seq: number
  kind: 'model' | 'tool' | 'approval' | 'error' | 'retry'
  model: string | null
  tool_name: string | null
  prompt_tokens: number | null
  completion_tokens: number | null
  latency_ms: number | null
  error: string | null
  text: string | null
  calls: { name: string; arguments: string }[]
  created_at: string
}

export type Trace = {
  run: RunSummary
  answer: string | null
  error: string | null
  steps: TraceStep[]
}

/** Never throws: null means it could not be loaded. */
async function load<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(path)
    return res.ok ? ((await res.json()) as T) : null
  } catch {
    return null
  }
}

export const fetchRuns = () => load<RunSummary[]>('/api/traces')
export const fetchTrace = (id: number) => load<Trace>(`/api/traces/${id}`)
