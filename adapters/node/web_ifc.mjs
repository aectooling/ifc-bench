// web-ifc (That Open Company), single-threaded build, from the version pinned in package.json.
import { readFileSync, writeFileSync } from 'node:fs'
import { BINARY, ENUM, IFCPRODUCT, INTEGER, IfcAPI, LABEL, LogLevel, REAL, REF, STRING } from 'web-ifc'
import { Meshes, run, timed } from './common.mjs'

const api = new IfcAPI()
const bytes = (path) => new Uint8Array(readFileSync(path))
const typeName = (code) => api.GetNameFromTypeCode(code).toUpperCase()

/** Default settings. COORDINATE_TO_ORIGIN is off by default, so coordinates are the file's own. */
function open(content) {
  const model = api.OpenModel(content)
  if (model < 0) throw new Error('OpenModel failed')
  return model
}

async function init() {
  await api.Init(undefined, true)
  api.SetLogLevel(LogLevel.LOG_LEVEL_OFF)
}

// Raw lines leave out every `*`. These are the entities that have one: position, how many, attributes in total.
const DERIVED = {
  IFCSIUNIT: [0, 1, 4],
  IFCGEOMETRICREPRESENTATIONSUBCONTEXT: [2, 4, 10],
  IFCORIENTEDEDGE: [0, 2, 4],
  IFCMIRROREDPROFILEDEF: [3, 1, 5],
}

function attributes(model, name, values) {
  const [at, count, total] = DERIVED[name] ?? []
  const all = values.length === total - count ? values.toSpliced(at, 0, ...Array(count).fill(null)) : values
  return all.map((value) => {
    try {
      return encode(model, value)
    } catch (error) {
      return ['!', error.name]
    }
  })
}

function encode(model, token) {
  if (token === null) return null
  if (Array.isArray(token)) return ['l', token.map((item) => encode(model, item))]
  const { type, value } = token
  switch (type) {
    case REF: return ['#', value]
    case STRING: return ['s', value]
    case INTEGER: return ['i', Number(value)]
    case REAL: return ['r', String(Number(value))]
    case BINARY: return ['x', value]
    case ENUM: return typeof value === 'string' ? ['s', value] : ['b', value ?? null] // undefined is .U.
    case LABEL: { // a typed value; web-ifc's own type object knows what it wraps
      const inner = Array.isArray(value) ? value : { type: api.CreateIfcType(model, token.typecode, value).type, value }
      return ['t', typeName(token.typecode), [encode(model, inner)]]
    }
  }
  throw new TypeError(`no encoding for token type ${type}`)
}

const products = (model) =>
  api.GetLines(model, [...api.GetLineIDsWithType(model, IFCPRODUCT, true)])
    .map((line) => [line.expressID, typeName(line.type), line.GlobalId?.value ?? null, line.Name?.value ?? null])

async function data({ file, rows: withRows }) {
  await init()
  const model = open(bytes(file))
  const types = {}, rows = {}
  const ids = [...api.GetAllLines(model)]
  for (const id of ids) {
    const name = typeName(api.GetLineType(model, id))
    types[name] = (types[name] ?? 0) + 1
    if (withRows) rows[id] = [name, attributes(model, name, api.GetRawLineData(model, id).arguments)]
  }
  const result = { schema: api.GetModelSchema(model), count: ids.length, types, products: products(model) }
  return withRows ? { ...result, rows } : result
}

/** Calls `use(product, placement, vertices, indices)` per placed geometry; vertices are x y z nx ny nz, Y up. */
function stream(model, use) {
  api.StreamAllMeshes(model, (mesh) => {
    for (let i = 0; i < mesh.geometries.size(); i++) {
      const placed = mesh.geometries.get(i)
      const geometry = api.GetGeometry(model, placed.geometryExpressID)
      use(mesh.expressID, placed.flatTransformation,
        api.GetVertexArray(geometry.GetVertexData(), geometry.GetVertexDataSize()),
        api.GetIndexArray(geometry.GetIndexData(), geometry.GetIndexDataSize()))
      geometry.delete()
    }
  })
}

async function geometry({ file }) {
  await init()
  const model = open(bytes(file))
  const found = []
  const [, ms] = await timed(() => stream(model, (...mesh) => found.push(mesh)))
  const meshes = new Meshes()
  for (const [product, m, vertices, indices] of found) {
    const world = new Float64Array(vertices.length / 2)
    for (let i = 0, o = 0; i < vertices.length; i += 6, o += 3) {
      const [x, y, z] = [vertices[i], vertices[i + 1], vertices[i + 2]]
      world[o] = m[0] * x + m[4] * y + m[8] * z + m[12]
      world[o + 1] = -(m[2] * x + m[6] * y + m[10] * z + m[14])
      world[o + 2] = m[1] * x + m[5] * y + m[9] * z + m[13]
    }
    const mirrored = m[0] * (m[5] * m[10] - m[6] * m[9]) - m[4] * (m[1] * m[10] - m[2] * m[9]) + m[8] * (m[1] * m[6] - m[2] * m[5]) < 0
    meshes.add(product, typeName(api.GetLineType(model, product)), world, mirrored ? indices.toReversed() : indices)
  }
  return { ms, products: meshes.result(), flagged: null, flagged_truncated: false }
}

const work = {
  extract: (model) => products(model).length,
  geometry: (model) => {
    const found = new Set()
    stream(model, (product, _, vertices, indices) => { if (indices.length) found.add(product) })
    return found.size
  },
}

async function time({ file, what, warm }) {
  await init()
  const from = (content) => {
    const model = open(content)
    return what === 'open' ? model : work[what](model)
  }
  from(bytes(warm))
  const content = bytes(file)
  const [found, ms] = await timed(() => from(content))
  return { ms, items: what === 'open' ? api.GetAllLines(found).size() : found }
}

async function save({ file, out }) {
  await init()
  writeFileSync(out, api.SaveModel(open(bytes(file))))
  return {}
}

run({ data, geometry, time, save })
