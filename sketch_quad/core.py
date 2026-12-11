# SPDX-License-Identifier: GPL-3.0-or-later
"""Quad grids from lines drawn on a body. Everything here works in world space."""
import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def surface_tree(obj, depsgraph):
    """A BVH of the object as it is shown (modifiers and pose included), in world space."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    matrix = evaluated.matrix_world
    verts = [matrix @ v.co for v in mesh.vertices]
    polys = [tuple(p.vertices) for p in mesh.polygons]
    evaluated.to_mesh_clear()
    return BVHTree.FromPolygons(verts, polys)


def units_per_metre(obj):
    """How many of the scene's units make a metre, judged from the body's size: bodies come in m, cm or mm."""
    size = max(obj.dimensions)
    return 1000.0 if size > 400.0 else 100.0 if size > 40.0 else 10.0 if size > 4.0 else 1.0


def length(points):
    return sum((b - a).length for a, b in zip(points, points[1:]))


def resample(points, count):
    """count + 1 points spread evenly along the polyline, ends kept."""
    total = length(points)
    if total <= 0.0:
        return [points[0].copy() for _ in range(count + 1)]
    out = [points[0].copy()]
    done = 0.0
    i = 0
    for k in range(1, count):
        want = total * k / count
        while done + (points[i + 1] - points[i]).length < want:
            done += (points[i + 1] - points[i]).length
            i += 1
        step = (points[i + 1] - points[i]).length
        out.append(points[i].lerp(points[i + 1], (want - done) / step if step else 0.0))
    out.append(points[-1].copy())
    return out


def corners_of(loop, how_many=4, forced=()):
    """Indices of the sharpest turns of a closed loop, kept well apart; evenly spread where it has none."""
    n = len(loop)
    reach = max(2, n // 40)
    turn = []
    for i in range(n):
        a = loop[i] - loop[i - reach]
        b = loop[(i + reach) % n] - loop[i]
        turn.append(a.angle(b, 0.0))
    chosen = list(forced)
    apart = n // 8
    for i in sorted(range(n), key=lambda k: -turn[k]):
        if turn[i] < math.radians(30.0):
            break
        if all(min(abs(i - c), n - abs(i - c)) > apart for c in chosen):
            chosen.append(i)
        if len(chosen) == how_many:
            break
    while len(chosen) < how_many:
        if not chosen:
            chosen = [0]
            continue
        # split the longest stretch between corners
        s = sorted(chosen)
        gaps = [((s[(k + 1) % len(s)] - s[k]) % n or n, s[k]) for k in range(len(s))]
        gap, start = max(gaps)
        chosen.append((start + gap // 2) % n)
    return sorted(chosen)


def sides_from_segments(segments):
    """Four sides, head to tail, from what was drawn: four strokes are the four sides; otherwise the whole outline
    is split at its four sharpest corners."""
    if len(segments) == 4:
        sides = [list(s) for s in segments]
        # make each side start where the one before it ended
        for k in range(1, 4):
            end = sides[k - 1][-1]
            if (sides[k][-1] - end).length < (sides[k][0] - end).length:
                sides[k].reverse()
            sides[k][0] = end.copy()
        sides[3][-1] = sides[0][0].copy()
        return sides
    loop = []
    for seg in segments:
        loop.extend(seg)
    loop.append(loop[0].copy())
    loop = resample(loop, 240)[:-1]
    c = corners_of(loop)
    n = len(loop)
    return [[loop[i % n].copy() for i in range(c[k], c[(k + 1) % 4] + (n if k == 3 else 0) + 1)] for k in range(4)]


def panel_grid(tree, segments, quad, unit, relax=30):
    """A grid filling the outline: (rows of points, closed=False)."""
    s0, s1, s2, s3 = sides_from_segments(segments)
    nu = max(1, round((length(s0) + length(s2)) * 0.5 / quad))
    nv = max(1, round((length(s1) + length(s3)) * 0.5 / quad))
    bottom = resample(s0, nu)
    right = resample(s1, nv)
    top = resample(s2, nu)[::-1]
    left = resample(s3, nv)[::-1]

    def normal_at(p):
        return tree.find_nearest(p)[1]

    nb = [normal_at(p) for p in bottom]
    nt = [normal_at(p) for p in top]
    rows = []
    for j in range(nv + 1):
        v = j / nv
        row = []
        for i in range(nu + 1):
            u = i / nu
            if j == 0:
                row.append(bottom[i].copy())
                continue
            if j == nv:
                row.append(top[i].copy())
                continue
            if i == 0:
                row.append(left[j].copy())
                continue
            if i == nu:
                row.append(right[j].copy())
                continue
            p = (bottom[i] * (1 - v) + top[i] * v + left[j] * (1 - u) + right[j] * u
                 - bottom[0] * (1 - u) * (1 - v) - bottom[nu] * u * (1 - v)
                 - top[0] * (1 - u) * v - top[nu] * u * v)
            # drop onto the surface from the side the outline faces
            n = (nb[i] * (1 - v) + nt[i] * v).normalized()
            hit = tree.ray_cast(p + n * 0.15 * unit, -n, 0.3 * unit)
            row.append(hit[0] if hit[0] is not None else tree.find_nearest(p)[0])
        rows.append(row)
    for _ in range(relax):
        for j in range(1, nv):
            for i in range(1, nu):
                p = (rows[j - 1][i] + rows[j + 1][i] + rows[j][i - 1] + rows[j][i + 1]) * 0.25
                rows[j][i] = tree.find_nearest(p)[0]
    return rows, False


def tube_grid(tree, ring_a, ring_b, quad, hug, unit):
    """A tube between two closed rings (a sleeve, a skirt, a trouser leg). Points never sink into the body; with
    hug 1 they lie on it, with hug 0 they run straight from ring to ring."""
    def closed(r):
        return list(r) + [r[0]]

    n = max(6, round(max(length(closed(ring_a)), length(closed(ring_b))) / quad))
    a = resample(closed(ring_a), n)[:-1]
    b = resample(closed(ring_b), n)[:-1]
    ca = sum(a, Vector()) / n
    cb = sum(b, Vector()) / n
    # run both rings the same way round and start them side by side
    best = None
    for flip in (False, True):
        c = b[::-1] if flip else b
        for shift in range(n):
            cost = sum(((a[i] - ca) - (c[(i + shift) % n] - cb)).length_squared for i in range(n))
            if best is None or cost < best[0]:
                best = (cost, [c[(i + shift) % n] for i in range(n)])
    b = best[1]
    height = sum((q - p).length for p, q in zip(a, b)) / n
    m = max(1, round(height / quad))
    rows = []
    for j in range(m + 1):
        v = j / m
        centre = ca.lerp(cb, v)
        row = []
        for i in range(n):
            p = a[i].lerp(b[i], v)
            if 0 < j < m:
                out = p - centre
                reach = out.length
                if reach > 1e-6 * unit:
                    out /= reach
                    # the outermost surface near this point, seen from outside
                    hit = tree.ray_cast(centre + out * (reach + 0.06 * unit), -out, reach + 0.06 * unit)
                    if hit[0] is not None:
                        surface = (hit[0] - centre).length
                        p = centre + out * (surface if surface > reach else reach + (surface - reach) * hug)
            row.append(p)
        rows.append(row)
    return rows, True


def build_mesh(name, tree, rows, closed, offset):
    """A mesh object from the grid, pushed off the surface by offset, faces turned outward."""
    verts = []
    for row in rows:
        for p in row:
            hit, normal = tree.find_nearest(p)[:2]
            if (p - hit).dot(normal) < 0.0:
                p = hit
            verts.append(p + normal * offset)
    width = len(rows[0])
    faces = []
    for j in range(len(rows) - 1):
        for i in range(width if closed else width - 1):
            k = (i + 1) % width
            faces.append((j * width + i, j * width + k, (j + 1) * width + k, (j + 1) * width + i))
    outward = 0.0
    for f in faces:
        pts = [verts[i] for i in f]
        centre = sum(pts, Vector()) / 4
        normal = (pts[2] - pts[0]).cross(pts[3] - pts[1])
        hit, surface_normal = tree.find_nearest(centre)[:2]
        outward += normal.normalized().dot(surface_normal)
    if outward < 0.0:
        faces = [f[::-1] for f in faces]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    for p in mesh.polygons:
        p.use_smooth = True
    mesh.update()
    return mesh


def make(tree, kind, segments, rings, quad, offset, hug, unit, name="SketchQuad"):
    """quad and offset are in metres; unit is the scene units in a metre."""
    quad, offset = quad * unit, offset * unit
    if kind == 'TUBE':
        rows, closed = tube_grid(tree, rings[0], rings[1], quad, hug, unit)
    else:
        rows, closed = panel_grid(tree, segments, quad, unit)
    return build_mesh(name, tree, rows, closed, offset)
