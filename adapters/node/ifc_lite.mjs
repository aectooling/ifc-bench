// ifc-lite, from the versions pinned in package.json. No `rows`: its attribute reader returns references,
// integers and reals all as plain numbers.
import { readFileSync, writeFileSync } from 'node:fs'
import { StepExporter } from '@ifc-lite/export'
import { GeometryProcessor } from '@ifc-lite/geometry'
import { isPlacedGeometryClass } from '@ifc-lite/geometry/geometry-class'
import { renderFrameWorldOffset } from '@ifc-lite/geometry/world-frame'
import { IfcParser, getInheritanceChainAcrossSchemas } from '@ifc-lite/parser'
import { Meshes, run, timed } from './common.mjs'

for (const level of ['log', 'info', 'debug', 'warn']) console[level] = () => {} // don't time its diagnostics

const geometryEngine = new GeometryProcessor()
const LEFT_OUT = new Set(['IFCOPENINGELEMENT', 'IFCSPACE']) // tessellated with the rest, but not counted as items

const bytes = (path) => new Uint8Array(readFileSync(path))

/** Scans with the WASM engine, the faster of the documented ways. */
const open = (content) => new IfcParser().parseColumnar(content.buffer, { wasmApi: geometryEngine.getApi() })

const isProduct = (type) => getInheritanceChainAcrossSchemas(type).includes('IfcProduct')

const products = ({ entities, entityIndex }) =>
  [...entityIndex.byType].filter(([type]) => isProduct(type)).flatMap(([type, ids]) =>
    ids.map((id) => [id, type, entities.getGlobalId(id), entities.getNameOrUndefined(id) ?? null]))

/** Meshes of occurrences; the library also returns the geometry of types that nothing places. */
const tessellate = async (content) => {
  const { meshes, coordinateInfo } = await geometryEngine.process(content)
  return { meshes: meshes.filter((mesh) => isPlacedGeometryClass(mesh.geometryClass)), coordinateInfo }
}

async function data({ file }) {
  await geometryEngine.init()
  const store = await open(bytes(file))
  const types = Object.fromEntries([...store.entityIndex.byType].map(([type, ids]) => [type, ids.length]))
  return { schema: store.schemaVersion, count: store.entityCount, types, products: products(store) }
}

async function geometry({ file }) {
  await geometryEngine.init()
  const content = bytes(file)
  const [{ meshes, coordinateInfo }, ms] = await timed(() => tessellate(content))
  const shift = renderFrameWorldOffset(coordinateInfo)
  const result = new Meshes()
  for (const { expressId, ifcType, positions, indices, origin = [0, 0, 0] } of meshes) {
    const world = new Float64Array(positions.length)
    for (let i = 0; i < positions.length; i += 3) { // Y up to Z up
      world[i] = positions[i] + origin[0] + shift.x
      world[i + 1] = -(positions[i + 2] + origin[2]) + shift.y
      world[i + 2] = positions[i + 1] + origin[1] + shift.z
    }
    result.add(expressId, ifcType, world, indices)
  }
  // Its diagnostics count failures and name only the worst products, so they can't fill `flagged`.
  // Its types call the triangle winding unreliable, so some volumes are too small.
  return { ms, products: result.result(), flagged: null, flagged_truncated: false }
}

// Geometry works from the bytes, not from the parsed model.
async function time({ file, what, warm }) {
  await geometryEngine.init()
  const work = { open, extract: async (content) => products(await open(content)), geometry: tessellate }[what]
  await work(bytes(warm))
  const content = bytes(file)
  const [found, ms] = await timed(() => work(content))
  if (what === 'geometry') {
    const drawn = found.meshes.filter((mesh) => mesh.indices.length && !LEFT_OUT.has(mesh.ifcType.toUpperCase()))
    return { ms, items: new Set(drawn.map((mesh) => mesh.expressId)).size }
  }
  return { ms, items: what === 'open' ? found.entityCount : found.length }
}

async function save({ file, out }) {
  await geometryEngine.init()
  const store = await open(bytes(file))
  writeFileSync(out, new StepExporter(store).export({ schema: store.schemaVersion }).content)
  return {}
}

run({ data, geometry, time, save })
