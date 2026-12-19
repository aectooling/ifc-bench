// How one figure changed between two revisions. Used at build time and in the browser.

/** A figure with the range it was measured in. Exact counts have a range of one value. */
export type Figure = [value: number, min: number, max: number]

export interface Kind {
  /** Which direction is an improvement. */
  better: 'lower' | 'higher'
  /** Times depend on the machine, counts don't. */
  timed: boolean
}

export function change(from: Figure | null, to: Figure | null, kind: Kind, sameMachine: boolean): { text: string; clear: boolean } {
  const no = (text: string) => ({ text, clear: false })
  if (!from || !to) return no('')
  if (kind.timed && !sameMachine) return no('other machine')
  if (from[0] === to[0]) return no('same')
  if (from[1] <= to[2] && to[1] <= from[2]) return no('within noise')
  const lower = to[0] < from[0]
  if (kind.timed) {
    const times = lower ? from[0] / to[0] : to[0] / from[0]
    return { text: `${times.toFixed(2)}x ${lower ? 'faster' : 'slower'}`, clear: true }
  }
  const amount = Math.abs(to[0] - from[0]).toLocaleString('en-US')
  return { text: `${lower ? '-' : '+'}${amount} ${lower === (kind.better === 'lower') ? 'better' : 'worse'}`, clear: true }
}
