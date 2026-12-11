# SPDX-License-Identifier: GPL-3.0-or-later
"""The body as a solid thing: no part of a piece of cloth may be inside it, faces included.

Keeping vertices outside is not enough, because a flat quad between two outside vertices can still cut through a
curved body. So the body is tested against the cloth: from every body vertex under it, the cloth has to be found at
least the gap further out, and the face found short of that is pushed outward."""
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import core

DEPTH = 0.04   # metres: how deep under the body surface a face is still looked for
ROUNDS = 40
SPARE = 0.0003  # metres: pushed this much further than needed, so that rounding never leaves it short


class Body:
    def __init__(self, obj, depsgraph):
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        matrix = evaluated.matrix_world
        normal_matrix = matrix.to_3x3().inverted_safe().transposed()
        self.verts = [matrix @ v.co for v in mesh.vertices]
        self.normals = [(normal_matrix @ v.normal).normalized() for v in mesh.vertices]
        self.tree = BVHTree.FromPolygons(self.verts, [tuple(p.vertices) for p in mesh.polygons])
        evaluated.to_mesh_clear()
        self.array = np.array(self.verts, dtype=np.float64)
        self.unit = core.units_per_metre(obj)
        self.centre = matrix.translation.copy()
        self.side = (matrix.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()  # the way a Mirror modifier flips

    def near(self, points, margin):
        """The body vertices (with their normals) in the box around points."""
        a = np.array(points, dtype=np.float64)
        low, high = a.min(0) - margin, a.max(0) + margin
        inside = np.nonzero(((self.array >= low) & (self.array <= high)).all(1))[0]
        return [(self.verts[i], self.normals[i]) for i in inside]

    def mirrored(self, p, n):
        s = self.side
        return p - s * 2.0 * (p - self.centre).dot(s), n - s * 2.0 * n.dot(s)


def separate(body, points, faces, gap, snap=False, mirror=False):
    """points (world space, changed in place) of a mesh with these faces, kept gap or more outside the body.
    snap first lays every point on the body at that height. Returns how many body vertices were still closer."""
    unit = body.unit
    gap = max(gap, 0.0005 * unit)
    depth, spare = DEPTH * unit, SPARE * unit

    def lift(i):
        hit, normal = body.tree.find_nearest(points[i])[:2]
        if snap_now or (points[i] - hit).dot(normal) < gap:
            points[i] = hit + normal * gap

    snap_now = snap
    for i in range(len(points)):
        lift(i)
    snap_now = False
    probes = body.near(points, depth + gap)
    if mirror:
        probes = probes + [body.mirrored(p, n) for p, n in body.near([body.mirrored(p, p)[0] for p in points],
                                                                     depth + gap)]
    for _ in range(ROUNDS):
        cloth = BVHTree.FromPolygons(points, faces)
        push = {}
        short = 0
        for p, n in probes:
            start = p - n * depth
            hit, face_normal, face = cloth.ray_cast(start, n, depth + gap)[:3]
            # a face looking the other way is the cloth on the far side of a limb
            if hit is None or face_normal.dot(n) <= 0.1:
                continue
            need = (p + n * gap - hit).dot(n)
            if need <= 1e-7 * unit:
                continue
            short += 1
            move = n * (need + spare)
            for i in faces[face]:
                if i not in push or push[i].length_squared < move.length_squared:
                    push[i] = move
        if not short:
            return 0
        for i, move in push.items():
            points[i] = points[i] + move
            lift(i)
    return short
