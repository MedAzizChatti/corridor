/**
 * The small part of Markdown that an answer needs: paragraphs, lists, **bold** and `code`.
 *
 * Links, images and HTML are not recognised, so they stay visible text. An image address could
 * carry data to a stranger as soon as the browser loads it (ADR 0025).
 */
export type Piece = { kind: 'text' | 'bold' | 'code'; text: string }
export type Block = { kind: 'paragraph' | 'bullets' | 'numbers'; lines: Piece[][] }

const ITEM = /^\s*(?:([-*•])|\d+[.)])\s+(.*)$/

export function parseAnswer(text: string): Block[] {
  const blocks: Block[] = []
  let open = false // an empty line ends a paragraph or a list
  for (const line of text.split('\n')) {
    if (line.trim() === '') {
      open = false
      continue
    }
    const item = ITEM.exec(line)
    const kind = item === null ? 'paragraph' : item[1] ? 'bullets' : 'numbers'
    const pieces = parseLine(item === null ? line.replace(/^#+\s+/, '') : item[2])
    const last = blocks.at(-1)
    if (open && last?.kind === kind) last.lines.push(pieces)
    else blocks.push({ kind, lines: [pieces] })
    open = true
  }
  return blocks
}

function parseLine(line: string): Piece[] {
  return line
    .split(/(\*\*[^*]+\*\*|`[^`]+`)/)
    .filter((part) => part !== '')
    .map((part) => {
      if (/^\*\*[^*]+\*\*$/.test(part)) return { kind: 'bold', text: part.slice(2, -2) }
      if (/^`[^`]+`$/.test(part)) return { kind: 'code', text: part.slice(1, -1) }
      return { kind: 'text', text: part }
    })
}
