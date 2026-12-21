// slopifc through its WebAssembly binding, imported straight from the checkout under test.
import { readFileSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { Meshes, run, timed } from './common.mjs'

const dist = pathToFileURL(`${process.env.SLOPIFC_DIR}/packages/wasm/dist/`)
const { createSlopIfc, INSTANCE_FLAG_MIRRORED } = await import(new URL('index.js', dist))
const runtime = await createSlopIfc({ wasmBinary: readFileSync(new URL('slopifc.wasm', dist)) })

const exact = (bigint) => JSON.rawJSON(String(bigint)) // Number would round above 2^53

function encode(value) {
  switch (value.kind) {
    case 'integer': return ['i', exact(value.value)]
    case 'real': return ['r', String(value.value)]
    case 'string':
    case 'enum': return ['s', value.value]
    case 'ref': return ['#', exact(value.expressID)]
    case 'list': return ['l', value.values.map(encode)]
    case 'typed': return ['t', value.typeName.toUpperCase(), value.values.map(encode)]
    case 'binary': return ['x', stepBinary(value.value, value.bitLength)]
    default: return null // omitted, derived
  }
}

/** STEP text: the unused bit count, then hex digits padded on the left. */
function stepBinary(bytes, bits) {
  if (!bits) return '0'
  const unused = (4 - (bits % 4)) % 4
  const number = BigInt(`0x${Buffer.from(bytes).toString('hex')}`) >> BigInt(bytes.length * 8 - bits)
  return unused + number.toString(16).toUpperCase().padStart((bits + unused) / 4, '0')
}

/** One bulk projection; the type name is looked up once per type. */
async function products(model) {
  const prepared = await model.prepare({
    render: false,
    metadata: { entityTypes: ['IFCPRODUCT'], includeSubtypes: true, attributes: ['GlobalId', 'Name'] },
  })
  const table = prepared.getMetadata()
  const guids = table.column('GlobalId')
  const names = table.column('Name')
  const entities = model.getEntities()
  const types = new Map()
  const rows = []
  for (let i = 0; i < table.count; i++) {
    const id = table.typeIDs[i]
    if (!types.has(id)) types.set(id, entities.at(table.entityIndices[i]).getTypeName())
    rows.push([Number(table.expressIDs[i]), types.get(id), guids?.get(i) ?? null, names?.get(i) ?? null])
  }
  return rows
}

async function data(args) {
  const model = await runtime.open(readFileSync(args.file))
  const entities = model.getEntities()
  const types = {}
  const rows = {}
  for (let i = 0; i < model.getEntitySlotCount(); i++) {
    const entity = entities.at(i)
    const type = entity.getTypeName().toUpperCase()
    types[type] = (types[type] ?? 0) + 1
    if (args.rows) {
      rows[entity.getExpressID()] = [type, Array.from({ length: entity.getAttributeCount() }, (_, index) => encode(entity.get(index)))]
    }
  }
  const result = { schema: model.getSchema(), count: model.getEntityCount(), types, products: await products(model) }
  return args.rows ? { ...result, rows } : result
}

async function geometry(args) {
  const model = await runtime.open(readFileSync(args.file))
  const curveQuality = { chordErrorMetres: 0.0005, maxAngleRadians: 0.35 } // docs/protocol.md
  const render = { curveQuality, diagnostics: 'best_effort', diagnosticCapacity: 4000 }
  const [prepared, ms] = await timed(() => model.prepare({ render, metadata: false }))
  const { renderData: d, report } = prepared
  const { geometries: g, instances } = d
  const meshes = new Meshes()
  const entities = model.getEntities()
  for (let i = 0; i < instances.count; i++) {
    const id = d.entities.expressIDs[instances.entityIndices[i]]
    const index = instances.geometryIndices[i]
    const start = g.vertexOffsets[index]
    const matrix = multiply(d.worldFromModel, instances.matrices.subarray(i * 16, i * 16 + 16))
    const vertices = place(matrix, d.vertexChunks[g.vertexChunkIndices[index]], d.vertexStride, start, g.vertexCounts[index])
    const first = g.indexOffsets[index]
    const triangles = d.indexChunks[g.indexChunkIndices[index]].slice(first, first + g.indexCounts[index]).map((v) => v - start)
    if (instances.flags[i] & INSTANCE_FLAG_MIRRORED) triangles.reverse() // a reflected placement turns the winding inside out
    meshes.add(id, entities.get(id).getTypeName(), vertices, triangles)
  }
  const flagged = [...new Set(report.records.map((record) => Number(record.product_id)))].sort((a, b) => a - b)
  return { ms, products: meshes.result(), flagged, flagged_truncated: report.truncated }
}

/** Column-major 4x4 product. */
function multiply(a, b) {
  return Float64Array.from({ length: 16 }, (_, i) => {
    const row = i % 4
    const column = i - row
    return a[row] * b[column] + a[row + 4] * b[column + 1] + a[row + 8] * b[column + 2] + a[row + 12] * b[column + 3]
  })
}

function place(m, chunk, stride, start, count) {
  const out = new Float64Array(count * 3)
  for (let i = 0; i < count; i++) {
    const at = (start + i) * stride
    const [x, y, z] = [chunk[at], chunk[at + 1], chunk[at + 2]]
    for (let axis = 0; axis < 3; axis++) out[i * 3 + axis] = m[axis] * x + m[axis + 4] * y + m[axis + 8] * z + m[axis + 12]
  }
  return out
}

async function time(args) {
  const work = {
    open: (model) => model,
    extract: products,
    geometry: (model) => model.prepare({ metadata: false }),
  }[args.what]
  await work(await runtime.open(new Uint8Array(readFileSync(args.warm))))
  const raw = new Uint8Array(readFileSync(args.file))
  const [found, ms] = await timed(async () => work(await runtime.open(raw)))
  const items = { open: () => found.getEntityCount(), extract: () => found.length, geometry: () => new Set(found.renderData.instances.entityIndices).size }
  return { ms, items: items[args.what]() }
}

async function save(args) {
  const model = await runtime.open(readFileSync(args.file))
  writeFileSync(args.out, model.edit.save())
  return {}
}

async function ids(args) {
  const { compileIds } = await import(new URL('ids/index.js', dist))
  let program
  try {
    program = compileIds(readFileSync(args.ids, 'utf8').replace(/^\uFEFF/, ''))
  } catch (error) {
    throw Object.assign(error, { extra: { invalid: true } })
  }
  const session = await runtime.openSession(readFileSync(args.file), { worker: false })
  const report = await session.runIds(program)
  return { specifications: report.specifications.map((specification) => specification.status) }
}

await run({ data, geometry, time, save, ids })
