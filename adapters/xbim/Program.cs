// xBIM Toolkit, from the NuGet versions pinned in xbim.csproj. See docs/protocol.md.
using System.Collections;
using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using Xbim.Common;
using Xbim.Common.Configuration;
using Xbim.Common.Geometry;
using Xbim.Common.XbimExtensions;
using Xbim.Ifc4.Interfaces;
using Xbim.IO.Memory;
using Xbim.IO.Step21;
using Xbim.ModelGeometry.Scene;

object result;
try
{
    XbimServices.Current.ConfigureServices(s => s.AddXbimToolkit(c => c.AddMemoryModel().AddGeometryServices()));
    var file = args[1];
    string? Option(string name) => Array.IndexOf(args, name) is var i and >= 0 ? args[i + 1] : null;
    result = args[0] switch
    {
        "data" => Data(file, args.Contains("--rows")),
        "geometry" => Geometry(file),
        "time" => Time(file, Option("--what")!, Option("--warm")!),
        "save" => Save(file, Option("--out")!),
        _ => throw new ArgumentException($"unknown operation {args[0]}"),
    };
}
catch (Exception error)
{
    var text = $"{error.GetType().Name}: {error.Message}";
    result = new { ok = false, error = text[..Math.Min(text.Length, 400)] };
}
Console.Out.Write("\n@@" + JsonSerializer.Serialize(result) + "\n");

static MemoryModel Open(byte[] bytes) => MemoryModel.OpenReadStep21(new MemoryStream(bytes));

static (T Value, double Ms) Timed<T>(Func<T> work)
{
    var clock = Stopwatch.StartNew();
    var value = work();
    return (value, clock.Elapsed.TotalMilliseconds);
}

static object Data(string file, bool withRows)
{
    using var model = Open(File.ReadAllBytes(file));
    var types = new SortedDictionary<string, int>();
    var rows = new Dictionary<int, object?[]>();
    foreach (var entity in model.Instances)
    {
        var name = entity.ExpressType.ExpressNameUpper;
        types[name] = types.GetValueOrDefault(name) + 1;
        if (withRows) rows[entity.EntityLabel] = [name, Attributes(entity)];
    }
    var products = model.Instances.OfType<IIfcProduct>()
        .Select(p => new object?[] { p.EntityLabel, p.ExpressType.ExpressNameUpper, (string)p.GlobalId, (string?)p.Name }).ToList();
    var result = new Dictionary<string, object>
    {
        ["ok"] = true, ["schema"] = model.SchemaVersion.ToString().ToUpperInvariant(),
        ["count"] = model.Instances.Count, ["types"] = types, ["products"] = products,
    };
    if (withRows) result["rows"] = rows;
    return result;
}

static object?[] Attributes(IPersistEntity entity) => entity.ExpressType.Properties.Values.Select(property =>
{
    // xBIM computes these; the file has `*`.
    if (property.EntityAttribute.State == EntityAttributeState.DerivedOverride) return null;
    try
    {
        var declared = property.PropertyInfo.PropertyType;
        var value = property.PropertyInfo.GetValue(entity);
        // A plain LOGICAL is a bool? in xBIM, with null for unknown.
        if (value is null && declared == typeof(bool?) && property.EntityAttribute.IsMandatory) return ["b", null];
        return Encode(declared, value);
    }
    catch (Exception error)
    {
        return ["!", (error.InnerException ?? error).GetType().Name];
    }
}).ToArray<object?>();

static object?[]? Encode(Type declared, object? value)
{
    switch (value)
    {
        case null: return null;
        case IOptionalItemSet { Initialized: false }: return null;
        case IPersistEntity entity: return ["#", entity.EntityLabel];
        case IExpressBinaryType:
            using (var text = new StringWriter())
            {
                Part21Writer.WriteProperty(value.GetType(), value, text, null, null);
                return Typed(declared, value, ["x", text.ToString().Trim('"')]);
            }
        case IExpressLogicalType { Value: null }: return Typed(declared, value, ["b", null]);
        case IExpressValueType express: return Typed(declared, value, Encode(express.UnderlyingSystemType, express.Value));
        case bool flag: return ["b", flag];
        case int or long: return ["i", value];
        case double real: return ["r", real.ToString("R", CultureInfo.InvariantCulture)];
        case string or Enum: return ["s", value.ToString()];
        case IEnumerable list:
            var element = declared.IsGenericType ? declared.GetGenericArguments()[0] : typeof(object);
            return ["l", list.Cast<object?>().Select(item => Encode(element, item)).ToArray()];
        default: throw new NotSupportedException(value.GetType().Name);
    }
}

// Only a SELECT, an interface in xBIM, needs the type name to say what the value is.
static object?[]? Typed(Type declared, object value, object?[]? inner) =>
    declared.IsInterface ? ["t", value.GetType().Name.ToUpperInvariant(), new[] { inner }] : inner;

// adjustWcs moves the model away from its world coordinates.
static Xbim3DModelContext Tessellate(IModel model, bool adjustWcs)
{
    var threads = Environment.GetEnvironmentVariable("IFC_BENCH_THREADS") ?? "1";
    var context = new Xbim3DModelContext(model) { MaxThreads = int.Parse(threads) };
    if (!context.CreateContext(null, adjustWcs)) throw new InvalidOperationException("CreateContext returned false");
    return context;
}

// Products with their openings cut, as xBIM's own wexBIM export selects them.
static IEnumerable<XbimShapeInstance> Instances(Xbim3DModelContext context) =>
    context.ShapeInstances().Where(i => i.RepresentationType == XbimGeometryRepresentationType.OpeningsAndAdditionsIncluded);

static XbimShapeTriangulation Triangulation(XbimShapeGeometry shape)
{
    using var reader = new BinaryReader(new MemoryStream(((IXbimShapeGeometryData)shape).ShapeData));
    return reader.ReadShapeTriangulation();
}

// xBIM stores cut products in world coordinates as 32-bit floats, so far from the origin they are coarse.
static object Geometry(string file)
{
    using var model = Open(File.ReadAllBytes(file));
    var (context, ms) = Timed(() => Tessellate(model, adjustWcs: false));
    var products = new Dictionary<string, Product>();
    foreach (var instance in Instances(context))
    {
        var shape = context.ShapeGeometry(instance);
        var mesh = Triangulation(shape);
        var entry = products.TryGetValue(instance.IfcProductLabel.ToString(), out var found) ? found
            : products[instance.IfcProductLabel.ToString()] = new(model.Instances[instance.IfcProductLabel].ExpressType.ExpressNameUpper);
        entry.Add(mesh.Vertices.Select(v => World(instance.Transformation.Transform(v), model.ModelFactors.OneMetre)).ToArray(),
            mesh.Faces.SelectMany(f => f.Indices).ToArray());
    }
    return new
    {
        ok = true, ms, products = products.Where(p => p.Value.triangles > 0).ToDictionary(p => p.Key, p => p.Value),
        flagged = (int[]?)null, flagged_truncated = false,
    };
}

static double[] World(XbimPoint3D point, double metre) => [point.X / metre, point.Y / metre, point.Z / metre];

static object Time(string file, string what, string warm)
{
    var bytes = File.ReadAllBytes(file);
    using (var small = Open(File.ReadAllBytes(warm)))
    {
        if (what == "extract") Extract(small);
        if (what == "geometry") Mesh(small);
    }
    var (model, ms) = Timed(() => Open(bytes));
    var items = (int)model.Instances.Count;
    if (what == "extract") (items, ms) = Timed(() => Extract(model));
    if (what == "geometry")
    {
        ((var context, var filled), ms) = Timed(() => Mesh(model));
        items = Instances(context).Where(i => filled.Contains(i.ShapeGeometryLabel)).Select(i => i.IfcProductLabel).Distinct().Count();
    }
    return new { ok = true, ms, items };
}

static int Extract(IModel model) => model.Instances.OfType<IIfcProduct>()
    .Select(p => (p.ExpressType.ExpressNameUpper, (string)p.GlobalId, (string?)p.Name)).ToList().Count;

// Tessellates and reads every shape once; returns the shapes that have triangles.
static (Xbim3DModelContext, HashSet<int>) Mesh(IModel model)
{
    var context = Tessellate(model, adjustWcs: true); // xBIM's default
    var filled = new HashSet<int>();
    foreach (var shape in context.ShapeGeometries())
        if (Triangulation(shape).Faces.Any(f => f.TriangleCount > 0)) filled.Add(shape.ShapeLabel);
    return (context, filled);
}

static object Save(string file, string path)
{
    using var model = Open(File.ReadAllBytes(file));
    using var output = File.Create(path);
    model.SaveAsStep21(output);
    return new { ok = true };
}

/// <summary>Triangles, signed volume and bounds of one product. Vertices are world metres, Z up.</summary>
class Product(string typeName)
{
    public string type { get; } = typeName;
    public int triangles { get; private set; }
    public double volume { get; private set; }
    public double[] min { get; } = [double.PositiveInfinity, double.PositiveInfinity, double.PositiveInfinity];
    public double[] max { get; } = [double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity];

    public void Add(double[][] vertices, int[] indices)
    {
        if (indices.Length == 0) return;
        var used = indices.Distinct().Select(i => vertices[i]).ToArray();
        var centre = new double[3];
        for (var axis = 0; axis < 3; axis++)
        {
            centre[axis] = used.Average(v => v[axis]);
            min[axis] = Math.Min(min[axis], used.Min(v => v[axis]));
            max[axis] = Math.Max(max[axis], used.Max(v => v[axis]));
        }
        // Relative to the centre: avoids cancellation far from the origin.
        double At(int corner, int axis) => vertices[indices[corner]][axis] - centre[axis];
        for (var i = 0; i < indices.Length; i += 3)
            volume += (At(i, 0) * (At(i + 1, 1) * At(i + 2, 2) - At(i + 1, 2) * At(i + 2, 1))
                + At(i, 1) * (At(i + 1, 2) * At(i + 2, 0) - At(i + 1, 0) * At(i + 2, 2))
                + At(i, 2) * (At(i + 1, 0) * At(i + 2, 1) - At(i + 1, 1) * At(i + 2, 0))) / 6;
        triangles += indices.Length / 3;
    }
}
