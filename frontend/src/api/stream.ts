const RETRY_MS = 3000

/**
 * An EventSource that survives a backend restart. The browser only retries when the network
 * breaks: after an HTTP error (the proxy's 502, our 401) it gives up, so we open a new one.
 * Returns a function that closes it.
 */
export function openStream(
  url: string,
  listen: (source: EventSource) => void,
  onConnection: (connected: boolean) => void = () => {},
): () => void {
  let source: EventSource
  let timer: ReturnType<typeof setTimeout> | undefined
  function open() {
    source = new EventSource(url)
    source.onopen = () => onConnection(true)
    source.onerror = () => {
      onConnection(false)
      if (source.readyState === EventSource.CLOSED) timer = setTimeout(open, RETRY_MS)
    }
    listen(source)
  }
  open()
  return () => {
    clearTimeout(timer)
    source.close()
  }
}
