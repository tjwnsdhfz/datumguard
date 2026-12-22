from __future__ import annotations

import base64
import json
import math
import sys
import tempfile
from pathlib import Path
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Message import Message, Message_Gravity
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape

from .solid_models import (
    AngleBracketSolid,
    FlangeSolid,
    MountingPlateSolid,
    SolidPartContract,
)

MAX_PREVIEW_TRIANGLES = 3500


def _parts(shape: Any, kind: Any) -> Any:
    parts = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, parts)
    return parts


def _cylinder(x: float, y: float, z: float, diameter: float, height: float) -> Any:
    axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
    return BRepPrimAPI_MakeCylinder(axis, diameter / 2, height).Shape()


def _drill(shape: Any, holes: list[tuple[float, float, float]], height: float) -> Any:
    if not holes:
        return shape
    bases = TopTools_ListOfShape()
    bases.Append(shape)
    cutters = TopTools_ListOfShape()
    for x, y, diameter in holes:
        cutters.Append(_cylinder(x, y, -1, diameter, height + 2))
    cut = BRepAlgoAPI_Cut()
    cut.SetArguments(bases)
    cut.SetTools(cutters)
    cut.Build()
    if not cut.IsDone():
        raise ValueError("Could not cut through holes")
    return cut.Shape()


def _build_shape(contract: SolidPartContract) -> Any:
    g = contract.geometry
    if isinstance(g, MountingPlateSolid):
        corner = gp_Pnt(-g.width / 2, -g.depth / 2, 0)
        plate = BRepPrimAPI_MakeBox(corner, g.width, g.depth, g.thickness).Shape()
        if g.corner_radius > 0:
            fillet = BRepFilletAPI_MakeFillet(plate)
            for item in _parts(plate, TopAbs_EDGE):
                edge = TopoDS.Edge_s(item)
                if abs(BRepAdaptor_Curve(edge).Line().Direction().Z()) > 0.99:
                    fillet.Add(g.corner_radius, edge)
            fillet.Build()
            if not fillet.IsDone():
                raise ValueError("Could not round plate corners")
            plate = fillet.Shape()
        return _drill(plate, [(h.center[0], h.center[1], h.diameter) for h in g.holes], g.thickness)
    if isinstance(g, AngleBracketSolid):
        corner = gp_Pnt(-g.width / 2, -g.base_depth / 2, 0)
        base = BRepPrimAPI_MakeBox(corner, g.width, g.base_depth, g.base_thickness).Shape()
        base = _drill(
            base, [(h.center[0], h.center[1], h.diameter) for h in g.base_holes], g.base_thickness
        )
        upright = BRepPrimAPI_MakeBox(
            corner, g.width, g.vertical_thickness, g.vertical_height
        ).Shape()
        union = BRepAlgoAPI_Fuse(base, upright)
        if not union.IsDone():
            raise ValueError("Could not join bracket")
        union.SimplifyResult()
        return union.Shape()
    if isinstance(g, FlangeSolid):
        disk = _cylinder(0, 0, 0, g.outer_diameter, g.thickness)
        holes = [(0.0, 0.0, g.inner_diameter)]
        r = g.bolt_circle_diameter / 2
        for i in range(g.bolt_hole_count):
            a = math.tau * i / g.bolt_hole_count
            holes.append((r * math.cos(a), r * math.sin(a), g.bolt_hole_diameter))
        return _drill(disk, holes, g.thickness)
    raise ValueError("unsupported solid geometry")


def _mesh(shape: Any, diagonal: float) -> dict[str, Any] | None:
    mesher = BRepMesh_IncrementalMesh(shape, max(0.05, diagonal / 250), True, 0.1, False)
    if not mesher.IsDone():
        return None
    vertices: list[tuple[float, ...]] = []
    triangles: list[tuple[int, ...]] = []
    count = 0
    for item in _parts(shape, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        loc = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, loc)
        if mesh is None:
            continue
        count += mesh.NbTriangles()
        indices: dict[int, int] = {}
        for i in range(1, min(mesh.NbTriangles(), MAX_PREVIEW_TRIANGLES - len(triangles)) + 1):
            nodes = mesh.Triangle(i).Get()
            if face.Orientation() == TopAbs_REVERSED:
                nodes = nodes[::-1]
            for node in nodes:
                if node not in indices:
                    xyz = mesh.Node(node).Transformed(loc.Transformation()).Coord()
                    indices[node] = len(vertices)
                    vertices.append(tuple(round(x, 6) for x in xyz))
            triangles.append(tuple(indices[n] for n in nodes))
    if not triangles:
        return None
    return {
        "vertices": vertices,
        "triangles": triangles,
        "truncated": count > len(triangles),
        "source_triangle_count": count,
    }


def _cylinders(shape: Any) -> list[dict[str, Any]]:
    cylinders: list[dict[str, Any]] = []
    for index, item in enumerate(_parts(shape, TopAbs_FACE)):
        face = BRepAdaptor_Surface(TopoDS.Face_s(item))
        if face.GetType() != GeomAbs_Cylinder:
            continue
        cylinder = face.Cylinder()
        axis = cylinder.Axis()
        location = axis.Location()
        direction = axis.Direction()
        cylinders.append(
            {
                "face_index": index,
                "diameter": round(float(cylinder.Radius()) * 2, 6),
                "axis_origin": [
                    round(float(location.X()), 6),
                    round(float(location.Y()), 6),
                    round(float(location.Z()), 6),
                ],
                "axis_direction": [
                    round(float(direction.X()), 6),
                    round(float(direction.Y()), 6),
                    round(float(direction.Z()), 6),
                ],
            }
        )
    return cylinders


def _generate_solid(payload: dict[str, Any]) -> dict[str, Any]:
    contract = SolidPartContract.model_validate(payload["contract"])
    shape = _build_shape(contract)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "solid.step"
        writer = STEPControl_Writer()
        Interface_Static.SetCVal_s("write.step.unit", "MM")
        if (
            writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone
            or writer.Write(str(path)) != IFSelect_RetDone
        ):
            raise ValueError("STEP export failed")
        step_bytes = path.read_bytes()
    return {"step_base64": base64.b64encode(step_bytes).decode("ascii")}


def _audit_step(payload: dict[str, Any]) -> dict[str, Any]:
    step_bytes = base64.b64decode(str(payload["content_base64"]), validate=True)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "artifact.step"
        path.write_bytes(step_bytes)
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise ValueError("Invalid STEP file")
        reader.SetSystemLengthUnit(1.0)
        if not reader.TransferRoots():
            raise ValueError("No transferable STEP roots")
        shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError("Empty STEP shape")
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError("Invalid STEP bounds")
    corners = bounds.Get()
    low, high = corners[:3], corners[3:]
    size = [b - a for a, b in zip(low, high, strict=True)]
    volume = GProp_GProps()
    area = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, volume)
    BRepGProp.SurfaceProperties_s(shape, area)
    center = volume.CentreOfMass() if volume.Mass() else area.CentreOfMass()
    summary = {
        "valid_shape": bool(BRepCheck_Analyzer(shape).IsValid()),
        "solid_count": _parts(shape, TopAbs_SOLID).Extent(),
        "face_count": _parts(shape, TopAbs_FACE).Extent(),
        "edge_count": _parts(shape, TopAbs_EDGE).Extent(),
        "vertex_count": _parts(shape, TopAbs_VERTEX).Extent(),
        "bounding_box_mm": {
            "minimum": [round(x, 6) for x in low],
            "maximum": [round(x, 6) for x in high],
            "size": [round(x, 6) for x in size],
        },
        "center_of_mass_mm": [round(x, 6) for x in center.Coord()],
        "volume_mm3": round(volume.Mass(), 6),
        "surface_area_mm2": round(area.Mass(), 6),
        "cylindrical_surfaces": _cylinders(shape),
    }
    return {"summary": summary, "preview_mesh": _mesh(shape, math.hypot(*size))}


def main() -> None:
    # Keep native STEP progress reports off the worker JSON channel.
    for printer in Message.DefaultMessenger_s().Printers():
        printer.SetTraceLevel(Message_Gravity.Message_Fail)
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    operation = payload.get("operation")
    if operation == "generate_solid":
        result = _generate_solid(payload)
    elif operation == "audit_step":
        result = _audit_step(payload)
    else:
        raise ValueError("unsupported CAD worker operation")
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
