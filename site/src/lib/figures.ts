// The figures the Versions page follows from one revision to the next.
import type { Figure, Kind } from './change'
import { number, time } from './format'
import { engine, OPERATIONS, type Run } from './runs'

export interface Entry extends Kind {
  key: string
  section: string
  label: string
  detail: string
  /** What was measured: the commit for slopifc, the release for the others. */
  version: string | null
  figure: Figure | null
  text: string
}

const exact = (value: number): Figure => [value, value, value]

export function figures(run: Run): Entry[] {
  const found: Entry[] = []
  const add = (section: string, name: string, extra: string, kind: Kind, figure: Figure | null, text: string) => {
    const { label, language, slopifc, version } = engine(run, name)
    found.push({ key: [section, name, extra].join('|'), section, label, detail: [language, extra].filter(Boolean).join(', '), ...kind, version: slopifc ? run.slopifc.commit : version, figure, text })
  }

  for (const { what, name: title } of OPERATIONS) {
    const all = run.speed.models.map((model) => model.rows.filter((r) => r.what === what))
    for (const { engine: name, threads } of all[0] ?? []) {
      // The sum over all models; one failure leaves nothing to compare.
      const rows = all.map((rows) => rows.find((r) => r.engine === name && r.threads === threads))
      const failed = rows.find((r) => !r?.ms)
      const sum = (i: number) => rows.reduce((total, r) => total + (r?.ms?.[i] ?? 0), 0)
      const figure: Figure | null = rows.some((r) => !r?.ms) ? null : [sum(0), sum(1), sum(2)]
      add(`${title}, all ${all.length} models`, name, threads ? `${threads} thread${threads > 1 ? 's' : ''}` : '', { better: 'lower', timed: true },
        figure, figure ? time(figure[0]) : (failed?.why ?? 'not run'))
    }
  }
  for (const [name, correct] of Object.entries(run.ids.engines)) {
    add(`IDS checks, correct of ${run.ids.cases}`, name, '', { better: 'higher', timed: false }, exact(correct), number(correct))
  }
  for (const [kind, title] of [['missing', 'draws nothing'], ['differs', 'another shape']] as const) {
    for (const [name, counts] of Object.entries(run.geometry.engines)) {
      add(`Geometry, ${title}`, name, '', { better: 'lower', timed: false }, exact(counts[kind]), number(counts[kind]))
    }
  }
  return found
}
