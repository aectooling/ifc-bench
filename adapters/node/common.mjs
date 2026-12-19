// Shared by the Node adapters: arguments, result line and mesh statistics. See docs/protocol.md.
import { parseArgs } from 'node:util'

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    rows: { type: 'boolean', default: false },
    origin: { type: 'boolean', default: false },
    what: { type: 'string' },
    warm: { type: 'string' },
    out: { type: 'string' },
    ids: { type: 'string' },
  },
})

export const args = { operation: positionals[0], file: positionals[1], ...values }

/** Runs `operations[args.operation](args)`, prints the result line and exits. */
export async function run(operations) {
  let result
  try {
    result = { ok: true, ...(await operations[args.operation](args)) }
  } catch (error) {
    result = { ok: false, error: `${error?.name ?? 'Error'}: ${error?.message ?? error}`.slice(0, 400), ...error?.extra }
  }
  process.stdout.write(`\n@@${JSON.stringify(result)}\n`, () => process.exit(0))
}

/** [value, milliseconds] */
export async function timed(work) {
  const started = performance.now()
  const value = await work()
  return [value, performance.now() - started]
}

/** Accumulates triangles, signed volume and bounds per product. Vertices are flat xyz, world metres, Z up. */
export class Meshes {
  products = {}
  centres = {} // one per product: a closed shape may arrive as several open meshes

  add(product, typeName, vertices, triangles) {
    const entry = (this.products[product] ??= {
      type: typeName.toUpperCase(), triangles: 0, volume: 0, min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity],
    })
    if (!triangles.length) return
    const middle = [0, 0, 0]
    const used = new Set(triangles)
    for (const index of used) {
      for (let axis = 0; axis < 3; axis++) {
        const value = vertices[index * 3 + axis]
        middle[axis] += value / used.size
        entry.min[axis] = Math.min(entry.min[axis], value)
        entry.max[axis] = Math.max(entry.max[axis], value)
      }
    }
    // Relative to a centre: avoids cancellation far from the origin.
    const centre = (this.centres[product] ??= middle)
    const at = (corner, axis) => vertices[triangles[corner] * 3 + axis] - centre[axis]
    let sixfold = 0
    for (let i = 0; i < triangles.length; i += 3) {
      const [ax, ay, az] = [at(i, 0), at(i, 1), at(i, 2)]
      const [bx, by, bz] = [at(i + 1, 0), at(i + 1, 1), at(i + 1, 2)]
      const [cx, cy, cz] = [at(i + 2, 0), at(i + 2, 1), at(i + 2, 2)]
      sixfold += ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
    }
    entry.volume += sixfold / 6
    entry.triangles += triangles.length / 3
  }

  result() {
    return Object.fromEntries(Object.entries(this.products).filter(([, entry]) => entry.triangles))
  }
}
