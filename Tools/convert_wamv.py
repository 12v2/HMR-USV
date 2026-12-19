"""Port the pinned upstream WAM-V Collada mesh to Unity's OBJ import coordinates."""
import argparse
from pathlib import Path
from xml.etree import ElementTree as ET


def convert(source, target):
    model = ET.parse(source)
    unit = float(model.find(".//{*}unit").get("meter"))
    matrix = list(map(float, model.find(".//{*}node[@id='WamV']/{*}matrix").text.split()))
    assert matrix[0] == matrix[5] == matrix[10] == 100 and all(
        matrix[i] == 0 for i in (1, 2, 4, 6, 8, 9)
    ), "Unexpected model transform"
    mesh = model.find(".//{*}geometry[@id='WamV-lib']/{*}mesh")

    def values(name, stride, transform):
        array = mesh.find(f".//{{*}}float_array[@id='{name}']").text.split()
        values = map(float, array)
        return [transform(*row) for row in zip(*([values] * stride), strict=True)]

    # The OBJ importer mirrors X. Remap source +X front, +Y port, +Z up to OBJ +Z, +X, +Y.
    positions = values("WamV-POSITION-array", 3, lambda x, y, z: (
        (matrix[5] * y + matrix[7]) * unit,
        (matrix[10] * z + matrix[11]) * unit,
        (matrix[0] * x + matrix[3]) * unit,
    ))
    triangles = mesh.find("{*}triangles")
    sources = {element.get("semantic"): element.get("source")[1:] for element in triangles.findall("{*}input")}
    offsets = {element.get("semantic"): int(element.get("offset")) for element in triangles.findall("{*}input")}
    assert offsets == {"VERTEX": 0, "NORMAL": 1, "TEXCOORD": 2}, offsets

    def array_id(semantic):
        return mesh.find(f"{{*}}source[@id='{sources[semantic]}']/{{*}}float_array").get("id")

    normals = values(array_id("NORMAL"), 3, lambda x, y, z: (y, z, x))
    uvs = values(array_id("TEXCOORD"), 2, lambda u, v: (u, v))
    indices = map(int, triangles.find("{*}p").text.split())
    corners = [f"{v + 1}/{uv + 1}/{n + 1}" for v, n, uv in zip(*([indices] * 3), strict=True)]
    with target.open("w", encoding="ascii", newline="\n") as output:
        output.write("# VRX WAM-V, Apache-2.0. Source mesh re-encoded with meter units and remapped axes.\no WAM-V\n")
        for prefix, records in (("v", positions), ("vn", normals), ("vt", uvs)):
            for record in records:
                output.write(prefix + " " + " ".join(f"{value:.8g}" for value in record) + "\n")
        for face in zip(*([iter(corners)] * 3), strict=True):
            output.write("f " + " ".join(face) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    convert(args.source, args.target)
