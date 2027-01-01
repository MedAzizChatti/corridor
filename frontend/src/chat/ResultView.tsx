import { useState } from 'react'

import type { Artifact, View } from '../api/agent'
import type { World } from '../api/world'
import { Gantt } from './Gantt'
import { MetricsChart } from './MetricsChart'
import { toTable } from './table'

type Props = { view: View; artifact: Artifact; company: World['company'] }

/** One saved result, drawn the way the answer asks for. Every picture also exists as a table. */
export function ResultView({ view, artifact, company }: Props) {
  const [asTable, setAsTable] = useState(false)
  const picture =
    view.type === 'gantt' && artifact.type === 'schedule' ? (
      <Gantt artifact={artifact} timeZone={company.timezone} />
    ) : view.type === 'chart' && artifact.type === 'metrics' ? (
      <MetricsChart data={artifact.data} />
    ) : null
  if (picture === null) return <ResultTable artifact={artifact} company={company} />
  return (
    <div className="space-y-1">
      {asTable ? <ResultTable artifact={artifact} company={company} /> : picture}
      <button
        type="button"
        onClick={() => setAsTable(!asTable)}
        className="cursor-pointer text-xs text-blue-700 hover:underline"
      >
        {asTable ? 'Show as a chart' : 'Show as a table'}
      </button>
    </div>
  )
}

function ResultTable({ artifact, company }: { artifact: Artifact; company: World['company'] }) {
  const { headers, rows } = toTable(artifact, company)
  if (rows.length === 0) return <p className="text-gray-600">Nothing to list.</p>
  return (
    <div className="max-h-72 overflow-auto rounded border border-gray-200" tabIndex={0}>
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-gray-100">
          <tr>
            {headers.map((header) => (
              <th key={header} scope="col" className="px-2 py-1.5 font-semibold">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row[0]} className="border-t border-gray-200 align-top">
              {row.map((cell, i) => (
                <td key={headers[i]} className="px-2 py-1.5">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
