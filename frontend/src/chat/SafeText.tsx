import { parseAnswer, type Piece } from './markdown'

/** Model output. React escapes every piece, and no piece can become a link or an image. */
export function SafeText({ text }: { text: string }) {
  return (
    <div className="space-y-2 break-words">
      {parseAnswer(text).map((block, i) => {
        if (block.kind === 'paragraph') {
          return (
            <p key={i} className="whitespace-pre-wrap">
              {block.lines.map((line, j) => (
                <span key={j}>
                  {j > 0 && '\n'}
                  <Pieces pieces={line} />
                </span>
              ))}
            </p>
          )
        }
        const List = block.kind === 'bullets' ? 'ul' : 'ol'
        return (
          <List
            key={i}
            className={`space-y-1 pl-5 ${block.kind === 'bullets' ? 'list-disc' : 'list-decimal'}`}
          >
            {block.lines.map((line, j) => (
              <li key={j}>
                <Pieces pieces={line} />
              </li>
            ))}
          </List>
        )
      })}
    </div>
  )
}

function Pieces({ pieces }: { pieces: Piece[] }) {
  return pieces.map((piece, i) => {
    if (piece.kind === 'bold') return <strong key={i}>{piece.text}</strong>
    if (piece.kind === 'code') {
      return (
        <code key={i} className="rounded bg-gray-100 px-1">
          {piece.text}
        </code>
      )
    }
    return <span key={i}>{piece.text}</span>
  })
}
