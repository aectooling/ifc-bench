/// <summary>Triangles, signed volume and bounds of one product, for the .NET adapters; mirrors adapters/python/common.py.</summary>
class Product(string typeName)
{
    public string type { get; } = typeName.ToUpperInvariant();
    public int triangles { get; private set; }
    public double volume { get; private set; }
    public double[] min { get; } = [double.MaxValue, double.MaxValue, double.MaxValue];
    public double[] max { get; } = [double.MinValue, double.MinValue, double.MinValue];
    double[]? centre; // one per product: a closed shape may arrive as several open meshes

    public static Product Of(Dictionary<string, Product> products, object id, string typeName)
    {
        var key = id.ToString()!;
        return products.TryGetValue(key, out var found) ? found : products[key] = new(typeName);
    }

    public static Dictionary<string, Product> Result(Dictionary<string, Product> products) =>
        products.Where(p => p.Value.triangles > 0).ToDictionary(p => p.Key, p => p.Value);

    /// <param name="vertices">x, y, z in world metres, Z up</param>
    /// <param name="indices">three per triangle</param>
    public void Add(double[] vertices, uint[] indices)
    {
        if (indices.Length == 0) return;
        var used = indices.Distinct().ToArray();
        var middle = new double[3];
        foreach (var index in used)
            for (var axis = 0; axis < 3; axis++)
            {
                var value = vertices[index * 3 + axis];
                middle[axis] += value / used.Length;
                min[axis] = Math.Min(min[axis], value);
                max[axis] = Math.Max(max[axis], value);
            }
        var origin = centre ??= middle; // avoids cancellation far from the origin
        double At(int corner, int axis) => vertices[indices[corner] * 3 + axis] - origin[axis];
        for (var i = 0; i < indices.Length; i += 3)
            volume += (At(i, 0) * (At(i + 1, 1) * At(i + 2, 2) - At(i + 1, 2) * At(i + 2, 1))
                + At(i, 1) * (At(i + 1, 2) * At(i + 2, 0) - At(i + 1, 0) * At(i + 2, 2))
                + At(i, 2) * (At(i + 1, 0) * At(i + 2, 1) - At(i + 1, 1) * At(i + 2, 0))) / 6;
        triangles += indices.Length / 3;
    }
}
