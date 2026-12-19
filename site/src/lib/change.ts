// How the figures of one section changed between two revisions. Used at build time and in the browser.

/** A figure with the range it was measured in. Exact counts have a range of one value. */
export type Figure = [value: number, min: number, max: number]

export interface Kind {
  /** Which direction is an improvement. */
  better: 'lower' | 'higher'
  /** Times depend on the machine, counts don't. */
  timed: boolean
}

export interface Pair {
  kind: Kind
  from: Figure | null
  to: Figure | null
  /** The engine has the same version in both runs, so any difference comes from something else. */
  sameVersion: boolean
}

export interface Change {
  text: string
  clear: boolean
}

export function changes(pairs: Pair[], sameMachine: boolean): Change[] {
  // Engines that did not change show how much faster or slower the machine itself was.
  const drift = pairs.filter((p) => p.kind.timed && p.sameVersion && p.from && p.to).map((p) => p.to![0] / p.from![0])
  return pairs.map((pair) => change(pair, sameMachine, Math.min(1, ...drift), Math.max(1, ...drift)))
}

function change({ kind, from, to, sameVersion }: Pair, sameMachine: boolean, fastest: number, slowest: number): Change {
  const no = (text: string) => ({ text, clear: false })
  if (!from || !to) return no('')
  if (kind.timed && !sameMachine) return no('other machine')
  if (from[0] === to[0]) return no('same')
  if (from[1] <= to[2] && to[1] <= from[2]) return no('within noise')
  const ratio = to[0] / from[0]
  const lower = ratio < 1
  const amount = kind.timed
    ? `${(lower ? 1 / ratio : ratio).toFixed(2)}x ${lower ? 'faster' : 'slower'}`
    : `${lower ? '-' : '+'}${Math.abs(to[0] - from[0]).toLocaleString('en-US')}`
  if (sameVersion) return no(`${amount}, same version`)
  if (kind.timed) return ratio >= fastest && ratio <= slowest ? no(`${amount}, like the others`) : { text: amount, clear: true }
  return { text: `${amount} ${lower === (kind.better === 'lower') ? 'better' : 'worse'}`, clear: true }
}
