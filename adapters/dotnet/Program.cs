// slopifc through its .NET binding, referenced as a project from the checkout under test. See docs/protocol.md.
using System.Diagnostics;
using System.Globalization;
using System.Numerics;
using System.Text.Json;
using SlopIfc;

var options = new Dictionary<string, string>();
for (var i = 2; i < args.Length; i++)
    options[args[i]] = args[i] is "--rows" ? "" : args[++i];
var file = args[1];
GeometrySnapshot? scene = null; // filled by Time

object result;
try
{
    result = args[0] switch
    {
        "data" => Data(),
        "geometry" => Geometry(),
        "time" => Time(),
        "save" => Save(),
        "ids" => Ids(),
        _ => throw new ArgumentException($"unknown operation {args[0]}"),
    };
}
catch (InvalidIdsException error) { result = new { ok = false, invalid = true, error = error.Message }; }
catch (Exception error) { result = new { ok = false, error = $"{error.GetType().Name}: {error.Message}" }; }
using var stdout = Console.OpenStandardOutput();
stdout.Write("\n@@"u8);
JsonSerializer.Serialize(stdout, result, new JsonSerializerOptions { MaxDepth = 256 });
stdout.Write("\n"u8);

object Data()
{
    using var model = IfcModel.Open(file);
    var types = model.GetTypeCounts().ToDictionary(t => t.Type.ToUpperInvariant(), t => t.Count);
    var products = Products(model).Select(p => new object?[] { p.Id, p.Type, p.GlobalId, p.Name });
    if (!options.ContainsKey("--rows"))
        return new { ok = true, schema = model.Schema, count = model.Count, types, products };
    var rows = new Dictionary<ulong, object>();
    for (ulong i = 0; i < model.Count; i++)
    {
        var entity = model.EntityAt(i);
        var attributes = Enumerable.Range(0, (int)entity.AttributeCount).Select(index => Encode(entity, (ulong)index)).ToArray();
        rows[entity.ExpressId] = new object[] { entity.TypeName.ToUpperInvariant(), attributes };
    }
    return new { ok = true, schema = model.Schema, count = model.Count, types, products, rows };
}

// One bulk call for types and GlobalIds; the binding has none for Name.
static List<(ulong Id, string Type, string? GlobalId, string? Name)> Products(IfcModel model)
{
    var entities = model.QueryType("IFCPRODUCT");
    var metadata = model.ProjectMetadata(entities.Select(e => e.ExpressId).ToArray());
    var rows = new List<(ulong, string, string?, string?)>(entities.Count);
    for (var i = 0; i < entities.Count; i++)
    {
        var name = entities[i].GetAttribute(2);
        rows.Add((metadata.ExpressIds[i], metadata.GetTypeName(i), metadata.GetGlobalId(i), name.Kind == IfcValueKind.Omitted ? null : name.Text));
    }
    return rows;
}

static object?[]? Encode(IfcEntityRef entity, params ulong[] path)
{
    var value = entity.GetAttribute(path);
    object?[] Children() => Enumerable.Range(0, (int)value.ChildCount).Select(i => (object?)Encode(entity, [.. path, (ulong)i])).ToArray();
    return value.Kind switch
    {
        IfcValueKind.Omitted or IfcValueKind.Derived => null,
        IfcValueKind.Integer => ["i", value.Integer],
        IfcValueKind.Real => ["r", value.Real.ToString("R", CultureInfo.InvariantCulture)],
        IfcValueKind.String or IfcValueKind.Enumeration => ["s", value.Text],
        IfcValueKind.Reference => ["#", value.ReferenceId],
        IfcValueKind.List => ["l", Children()],
        IfcValueKind.TypedWrapper => ["t", value.Text.ToUpperInvariant(), Children()],
        IfcValueKind.Binary => ["x", StepBinary(value.Binary, (int)value.BitLength)],
        _ => throw new NotSupportedException($"value kind {value.Kind}"),
    };
}

// STEP text: the unused bit count, then hex digits padded on the left.
static string StepBinary(byte[] bytes, int bits)
{
    if (bits == 0) return "0";
    var unused = (4 - bits % 4) % 4;
    var number = new BigInteger(bytes, isUnsigned: true, isBigEndian: true) >> (bytes.Length * 8 - bits);
    return unused + number.ToString("X").TrimStart('0').PadLeft((bits + unused) / 4, '0');
}

object Geometry()
{
    using var model = IfcModel.Open(file);
    var watch = Stopwatch.StartNew();
    using var prepared = model.PrepareGeometry(new()
    {
        CurveQuality = new() { ChordErrorMetres = 0.0005, MaxAngleRadians = 0.35 }, // docs/protocol.md
        Diagnostics = GeometryDiagnosticMode.BestEffort,
        DiagnosticCapacity = 4000,
    });
    var g = prepared.CopySnapshot();
    var ms = watch.Elapsed.TotalMilliseconds;
    var meshes = new Dictionary<string, Product>();
    for (var i = 0; i < g.InstanceGeometryIndices.Length; i++)
    {
        var id = g.EntityExpressIds[g.InstanceEntityIndices[i]];
        var index = g.InstanceGeometryIndices[i];
        var start = g.GeometryVertexOffsets[index];
        var matrix = Multiply(g.WorldFromModel, g.InstanceMatrices.AsSpan(i * 16, 16));
        var vertices = Place(matrix, g.VertexChunks[g.GeometryVertexChunkIndices[index]], (int)g.VertexStride, (int)start, (int)g.GeometryVertexCounts[index]);
        var triangles = g.IndexChunks[g.GeometryIndexChunkIndices[index]]
            .AsSpan((int)g.GeometryIndexOffsets[index], (int)g.GeometryIndexCounts[index]).ToArray();
        for (var t = 0; t < triangles.Length; t++) triangles[t] -= start;
        if ((g.InstanceFlags[i] & 1) != 0) Array.Reverse(triangles); // a reflected placement turns the winding inside out
        Product.Of(meshes, id, model.Find(id)!.Value.TypeName).Add(vertices, triangles);
    }
    var flagged = g.Report!.Records.Select(r => ulong.Parse(r.ProductId, CultureInfo.InvariantCulture)).Distinct().Order();
    return new { ok = true, ms, products = Product.Result(meshes), flagged, flagged_truncated = g.Report.Truncated };
}

// Column-major 4x4 product.
static double[] Multiply(double[] a, ReadOnlySpan<float> b)
{
    var result = new double[16];
    for (var column = 0; column < 16; column += 4)
        for (var row = 0; row < 4; row++)
            for (var k = 0; k < 4; k++) result[column + row] += a[k * 4 + row] * b[column + k];
    return result;
}

static double[] Place(double[] m, float[] chunk, int stride, int start, int count)
{
    var result = new double[count * 3];
    for (var i = 0; i < count; i++)
    {
        var at = (start + i) * stride;
        for (var axis = 0; axis < 3; axis++)
            result[i * 3 + axis] = m[axis] * chunk[at] + m[axis + 4] * chunk[at + 1] + m[axis + 8] * chunk[at + 2] + m[axis + 12];
    }
    return result;
}

object Time()
{
    var what = options["--what"];
    Func<byte[], ulong> work = what switch
    {
        "open" => bytes => { using var model = IfcModel.Open(bytes); return model.Count; },
        "extract" => bytes => { using var model = IfcModel.Open(bytes); return (ulong)Products(model).Count; },
        "geometry" => bytes =>
        {
            using var model = IfcModel.Open(bytes);
            using var prepared = model.PrepareGeometry();
            scene = prepared.CopySnapshot(); // the binding's only way to reach the triangles
            return 0;
        },
        _ => throw new ArgumentException($"unknown --what {what}"),
    };
    work(File.ReadAllBytes(options["--warm"]));
    var content = File.ReadAllBytes(file);
    var watch = Stopwatch.StartNew();
    var items = work(content);
    var ms = watch.Elapsed.TotalMilliseconds;
    return new { ok = true, ms, items = what == "geometry" ? (ulong)scene!.InstanceEntityIndices.Distinct().Count() : items };
}

object Save()
{
    using var model = IfcEditModel.Open(file);
    using var saved = model.Save(options["--out"]);
    return new { ok = true };
}

object Ids()
{
    IfcIdsProgram program;
    try { program = IfcIdsProgram.Compile(File.ReadAllText(options["--ids"])); }
    catch (ArgumentException error) { throw new InvalidIdsException(error.Message); }
    using var model = IfcEditModel.Open(file);
    return new { ok = true, specifications = model.EvaluateIds(program).Specifications.Select(s => s.Status) };
}

class InvalidIdsException(string message) : Exception(message);
