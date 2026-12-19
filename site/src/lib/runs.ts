// The published runs, newest first. Each file is written by `bench publish` (ifc_bench/publish.py).

export interface Engine {
  name: string
  label: string
  language: string
  slopifc: boolean
  version: string | null
}

export interface Row {
  engine: string
  what: string
  threads: number | null
  items: number | null
  ms: [median: number, min: number, max: number] | null
  peak_mb: number | null
  why: string | null
}

export interface Model {
  name: string
  bytes: number
  rows: Row[]
}

export interface Explanation {
  count: number
  verdict: string
  reason: string
}

export interface Run {
  id: string
  /** Added by hand when a figure needs a caveat. */
  note?: string
  created: string
  slopifc: { version: string; commit: string; committed: string }
  machine: { os: string; cpu: string; cores: number; python: string }
  engines: Engine[]
  corpora: { name: string; repo: string; commit: string; licence: string; about: string }[]
  data: {
    files: number
    reference: string
    engines: Record<string, { values: number; unexplained: number }>
    refused: { by: string; opened_by: string; files: number }[]
    explanations: Explanation[]
  }
  geometry: {
    files: number
    votes: Record<string, number>
    engines: Record<string, { missing: number; reported: number; differs: number; extra: number }>
    explanations: Explanation[]
  }
  ids: { cases: number; engines: Record<string, number> }
  roundtrip: {
    models: number
    engines: Record<string, { reader: string; preserved: number; changed: number; failed: number; unreadable: number }>
  }
  speed: { repeat: number; models: Model[] }
}

const files = import.meta.glob<Omit<Run, 'id'>>('../data/runs/*.json', { eager: true, import: 'default' })

export const runs: Run[] = Object.entries(files)
  .map(([path, run]) => ({ ...run, id: path.split('/').pop()!.replace('.json', '') }))
  .sort((a, b) => b.created.localeCompare(a.created))

export const revision = (run: Run) => `${run.slopifc.version} / ${run.slopifc.commit.slice(0, 7)}`

export const day = (iso: string) => iso.slice(0, 10)

export const engine = (run: Run, name: string): Engine =>
  run.engines.find((e) => e.name === name) ?? { name, label: name, language: '', slopifc: false, version: null }

/** Engines are only compared within the language they are called from. */
const LANGUAGES = ['Python', '.NET', 'WebAssembly', 'Native']

/** Every language in which slopifc has an opponent among `names`, and the languages in which it has none. */
export function byLanguage(run: Run, names: string[]) {
  const all = LANGUAGES.map((language) => ({ language, engines: names.map((n) => engine(run, n)).filter((e) => e.language === language) }))
  const opposed = (group: { engines: Engine[] }) => group.engines.some((e) => e.slopifc) && group.engines.some((e) => !e.slopifc)
  return {
    groups: all.filter(opposed),
    alone: all.filter((group) => group.engines.some((e) => e.slopifc) && !opposed(group)).map(({ language }) => (language === 'Native' ? 'native code' : language)),
  }
}

/** One row per engine where its bindings share the result: slopifc is represented by its first binding. */
export function oneEach(run: Run, names: string[]): Engine[] {
  const engines = names.map((n) => engine(run, n))
  const first = engines.find((e) => e.slopifc)
  return engines.filter((e) => !e.slopifc || e === first)
}

const MODELS: Record<string, string> = {
  'AC20-FZK-Haus': 'FZK-Haus',
  dental_clinic: 'Dental clinic',
  schependomlaan: 'Schependomlaan',
  ISSUE_098_R8_F1_MAB_AR_M3_XX_XXX_MO_7000: 'ISSUE_098',
}
export const modelName = (model: Model) => MODELS[model.name] ?? model.name

export const OPERATIONS = [
  { what: 'extract', name: 'Read products', about: 'From the file to the type, GlobalId and name of every product.' },
  { what: 'geometry', name: 'Build geometry', about: 'From the file to triangles for every product.' },
] as const

/** Times can only be ranked when the engines of every compared language found the same number of items. */
export function sameWork(run: Run, rows: Row[]): boolean {
  return byLanguage(run, [...new Set(rows.map((r) => r.engine))]).groups.every(({ engines }) => {
    const counts = rows.filter((r) => r.ms && engines.some((e) => e.name === r.engine)).map((r) => r.items)
    return new Set(counts).size <= 1
  })
}
