# SPDX-License-Identifier: GPL-3.0-or-later
"""Layers (one per drawing), joining them into a garment with sewn seams, and draping it with cloth simulation."""
import bmesh
import bpy
from bpy.app.handlers import persistent
from mathutils import Vector
from mathutils.kdtree import KDTree

from . import core, solid

FABRICS = {  # mass per vertex (kg), tension, compression, shear, bending, air damping
    'SILK': (0.15, 5.0, 5.0, 5.0, 0.05, 1.0),
    'COTTON': (0.3, 15.0, 15.0, 15.0, 0.5, 1.0),
    'DENIM': (1.0, 40.0, 40.0, 40.0, 10.0, 1.0),
    'LEATHER': (0.4, 80.0, 80.0, 80.0, 150.0, 1.0),
}
FRAMES = 120
DEEP = 0.02  # metres: a sewing thread whose middle is further inside the body than this is not made
CLEARANCE = 0.006  # metres: the cloth starts at least this far out, so no part of it starts inside the body
REST = "sketch_quad_rest"  # where the vertices were before the simulation


def layers(scene):
    return [o for o in scene.objects if o.type == 'MESH' and "sketch_quad" in o]


def next_layer_name(scene):
    used = {o.name for o in scene.objects}
    n = 1
    while "Layer %d" % n in used:
        n += 1
    return "Layer %d" % n


def stick(obj, body, tube, gap):
    """Keeps the piece on the body while it is worked on. gap is in scene units."""
    mod = obj.modifiers.get("Stick to body")
    if mod is None:
        mod = obj.modifiers.new("Stick to body", 'SHRINKWRAP')
        obj.modifiers.move(len(obj.modifiers) - 1, 0)
    mod.target = body
    mod.wrap_method = 'NEAREST_SURFACEPOINT'
    # live while editing: vertices never go inside. Faces are seen to by collide() once the edit is done
    mod.wrap_mode = 'OUTSIDE'
    mod.offset = gap
    collide(obj, body, gap, snap=not tube)


_done = {}  # object name -> its vertices as last left by collide()
_waiting = set()
_bodies = {}


def signature(mesh):
    return len(mesh.vertices), hash(tuple(round(c, 6) for v in mesh.vertices for c in v.co))


def body_data(body):
    key = body.name, signature(body.data), tuple(round(c, 6) for row in body.matrix_world for c in row)
    if key not in _bodies:
        _bodies.clear()
        _bodies[key] = solid.Body(body, bpy.context.evaluated_depsgraph_get())
    return _bodies[key]


def collide(obj, body, gap, snap=False):
    """Moves the mesh so that none of it, faces included, is inside the body or closer than gap (scene units).
    Returns how many body vertices are still too close."""
    data = body_data(body)
    matrix = obj.matrix_world
    back = matrix.inverted_safe()
    mesh = obj.data
    points = [matrix @ v.co for v in mesh.vertices]
    faces = [tuple(p.vertices) for p in mesh.polygons]
    middle = [i for i, v in enumerate(mesh.vertices) if abs((points[i] - data.centre).dot(data.side)) < 1e-4 * data.unit]
    mirror = obj.modifiers.get("Mirror") is not None
    left = solid.separate(data, points, faces, gap, snap, mirror)
    for i, v in enumerate(mesh.vertices):
        p = points[i]
        if mirror and i in middle:
            p = p - data.side * (p - data.centre).dot(data.side)  # the mirror line stays closed
        v.co = back @ p
    mesh.update()
    _done[obj.name] = signature(mesh)
    return left


def smooth(obj, body, gap, rounds=60):
    """Evens out the quads and takes the bumps out of the surface, keeping the body outside. Quads bigger than a
    centimetre are cut into four first, so that there is something to be smooth with."""
    data = body_data(body)
    unit = data.unit
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if bm.edges and sum(e.calc_length() for e in bm.edges) / len(bm.edges) > 0.012 * unit:
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    rim = {v.index: [e.other_vert(v).index for e in v.link_edges if e.is_boundary]
           for v in bm.verts if v.is_boundary}
    around = [rim[v.index] if v.index in rim else [e.other_vert(v).index for e in v.link_edges if e.link_faces]
              for v in bm.verts]
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    matrix = obj.matrix_world
    points = [matrix @ v.co for v in obj.data.vertices]
    held = []
    if obj.modifiers.get("Mirror"):
        held = [i for i, p in enumerate(points) if abs((p - data.centre).dot(data.side)) < 1e-4 * unit]
    # the outline keeps its shape: it only gets its small kinks eased, and its real corners stay
    sharp = {i for i, near in rim.items()
             if len(near) != 2 or (points[near[0]] - points[i]).angle(points[near[1]] - points[i], 0.0) < 2.3}
    for step in range(rounds):
        moved = []
        for i, p in enumerate(points):
            near = around[i]
            if i in rim:
                if step < 4 and i not in sharp:
                    p = p.lerp((points[near[0]] + points[near[1]]) / 2, 0.4)
            elif len(near) > 1:
                p = p.lerp(sum((points[j] for j in near), Vector()) / len(near), 0.6)
            hit, normal = data.tree.find_nearest(p)[:2]
            if (p - hit).dot(normal) < gap:
                p = hit + normal * gap
            moved.append(p)
        for i in held:
            moved[i] = moved[i] - data.side * (moved[i] - data.centre).dot(data.side)
        points = moved
    back = matrix.inverted_safe()
    for v, p in zip(obj.data.vertices, points):
        v.co = back @ p
    obj.data.update()
    # faces: push out what still cuts into the body, spreading each push over its surroundings so it leaves no bump
    for spread in (6, 4, 2):
        before = [matrix @ v.co for v in obj.data.vertices]
        collide(obj, body, gap)
        push = [matrix @ v.co - p for v, p in zip(obj.data.vertices, before)]
        for _ in range(spread):
            push = [max([push[i]] + [sum((push[j] for j in around[i]), Vector()) / len(around[i])],
                        key=lambda d: d.length_squared) if around[i] else push[i] for i in range(len(push))]
        for i, v in enumerate(obj.data.vertices):
            v.co = back @ (before[i] + push[i])
        obj.data.update()
    left = collide(obj, body, gap)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return left


def gap_of(obj, body):
    return obj.sketch_quad_gap / 100.0 * core.units_per_metre(body)


def body_of(obj):
    mod = obj.modifiers.get("Stick to body")
    return mod.target if mod else None


def gap_changed(obj, context):
    body = body_of(obj)
    if body:
        stick(obj, body, '"kind": "TUBE"' in obj.get("sketch_quad", ""), gap_of(obj, body))


def settle():
    """After a hand edit: back on the body, and nothing inside it."""
    names, _waiting_now = list(_waiting), _waiting.clear()
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None or obj.mode != 'OBJECT' or obj.type != 'MESH':
            continue
        body = body_of(obj)
        if body and _done.get(name) != signature(obj.data):
            stick(obj, body, '"kind": "TUBE"' in obj.get("sketch_quad", ""), gap_of(obj, body))
    return None


@persistent
def watch(scene, depsgraph):
    for update in depsgraph.updates:
        obj = update.id
        if isinstance(obj, bpy.types.Object) and update.is_updated_geometry and "sketch_quad" in obj \
                and obj.mode == 'OBJECT':
            _waiting.add(obj.name)
    if _waiting and not bpy.app.timers.is_registered(settle):
        bpy.app.timers.register(settle, first_interval=0.1)


def combine(context, body, pieces, seam):
    """One mesh from the pieces; open edges of different pieces closer than seam (scene units) are sewn."""
    depsgraph = context.evaluated_depsgraph_get()
    verts, faces, rim = [], [], []
    for number, piece in enumerate(pieces):
        evaluated = piece.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        start = len(verts)
        verts.extend(evaluated.matrix_world @ v.co for v in mesh.vertices)
        used = {}
        for p in mesh.polygons:
            faces.append([start + i for i in p.vertices])
            for key in p.edge_keys:
                used[key] = used.get(key, 0) + 1
        for key, count in used.items():
            if count == 1:
                rim.extend((start + i, number) for i in key)
        evaluated.to_mesh_clear()
    rim = sorted(set(rim))
    tree = KDTree(len(rim))
    for k, (i, _) in enumerate(rim):
        tree.insert(verts[i], k)
    tree.balance()
    body_tree = core.surface_tree(body, depsgraph)
    unit = core.units_per_metre(body)
    seams = set()
    for i, number in rim:
        near = tree.find(verts[i], filter=lambda k: rim[k][1] != number)
        if near[1] is not None and near[2] <= seam:
            j = rim[near[1]][0]
            # a seam may round the side of the body, but a thread right through it would drag the cloth inside
            middle = (verts[i] + verts[j]) / 2
            hit, normal = body_tree.find_nearest(middle)[:2]
            if (hit - middle).dot(normal) < DEEP * unit:
                seams.add(tuple(sorted((i, j))))
    mesh = bpy.data.meshes.new("Garment")
    mesh.from_pydata(verts, sorted(seams), faces)
    for p in mesh.polygons:
        p.use_smooth = True
    mesh.update()
    obj = bpy.data.objects.new("Garment", mesh)
    context.collection.objects.link(obj)
    obj["sketch_quad_garment"] = body.name
    obj.show_wire = True
    obj.show_all_edges = True
    return obj, len(seams)


def add_cloth(context, garment, body, fabric, hold_top, quad):
    """Cloth on the garment, collision on the body. quad is the quad size in scene units."""
    unit = core.units_per_metre(body)
    remove_cloth(garment)
    if not any(m.type == 'COLLISION' for m in body.modifiers):
        body.modifiers.new("Collision", 'COLLISION')
    body.collision.thickness_outer = 0.001 * unit
    body.collision.cloth_friction = 15.0
    mesh = garment.data
    tree = core.surface_tree(body, context.evaluated_depsgraph_get())
    gap = max([gap_of(o, body) for o in layers(context.scene)] + [0.001 * unit])
    rest = mesh.attributes.new(REST, 'FLOAT_VECTOR', 'POINT')
    for v in mesh.vertices:
        rest.data[v.index].vector = v.co
        hit, normal = tree.find_nearest(v.co)[:2]
        if (v.co - hit).dot(normal) < CLEARANCE * unit:
            v.co = hit + normal * CLEARANCE * unit
    mesh.update()
    collide(garment, body, max(CLEARANCE * unit, gap))
    group = garment.vertex_groups.get("hold") or garment.vertex_groups.new(name="hold")
    group.remove(range(len(garment.data.vertices)))
    if hold_top:
        highest = max(v.co.z for v in garment.data.vertices)
        group.add([v.index for v in garment.data.vertices if v.co.z > highest - quad * 0.75], 1.0, 'REPLACE')
    mod = garment.modifiers.new("Cloth", 'CLOTH')
    mass, tension, compression, shear, bending, air = FABRICS[fabric]
    s = mod.settings
    s.quality = 8
    s.mass = mass
    s.tension_stiffness, s.compression_stiffness, s.shear_stiffness = tension, compression, shear
    s.bending_stiffness = bending
    s.air_damping = air
    s.effector_weights.gravity = unit
    s.vertex_group_mass = "hold" if hold_top else ""
    s.use_sewing_springs = True
    s.sewing_force_max = 5.0 * unit
    c = mod.collision_settings
    c.collision_quality = 4
    c.distance_min = 0.002 * unit
    c.use_self_collision = True
    c.self_distance_min = 0.002 * unit
    guard = garment.modifiers.new("Stick to body", 'SHRINKWRAP')  # after the cloth: no vertex inside, ever
    guard.target = body
    guard.wrap_method = 'NEAREST_SURFACEPOINT'
    guard.wrap_mode = 'OUTSIDE'
    guard.offset = gap
    scene = context.scene
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = FRAMES
    scene.frame_start, scene.frame_end = 1, FRAMES
    scene.frame_set(1)
    return mod


def remove_cloth(garment):
    """Takes the simulation off and puts the garment back where it started."""
    for m in list(garment.modifiers):
        if m.type in {'CLOTH', 'SHRINKWRAP'}:
            garment.modifiers.remove(m)
    mesh = garment.data
    rest = mesh.attributes.get(REST)
    if rest:
        for v in mesh.vertices:
            v.co = rest.data[v.index].vector
        mesh.attributes.remove(rest)
        mesh.update()


def keep_shape(context, garment, body, close, gap):
    """Makes the draped shape the mesh itself, and joins seams that came together (closer than close)."""
    evaluated = garment.evaluated_get(context.evaluated_depsgraph_get())
    mesh = bpy.data.meshes.new_from_object(evaluated)
    if mesh.attributes.get(REST):
        mesh.attributes.remove(mesh.attributes[REST])
    remove_cloth(garment)
    old = garment.data
    garment.data = mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    # sewn means joined: each thread, shortest first, brings its two ends together; threads left over are cut
    targets, used = {}, set()
    threads = [e for e in bm.edges if not e.link_faces]
    for e in sorted(threads, key=lambda e: e.calc_length()):
        a, b = e.verts
        if e.calc_length() <= close and a not in used and b not in used:
            used.update((a, b))
            targets[a] = b
    for a, b in targets.items():
        b.co = (a.co + b.co) / 2
    if targets:
        bmesh.ops.weld_verts(bm, targetmap=targets)
    left = [e for e in bm.edges if not e.link_faces]
    if left:
        bmesh.ops.delete(bm, geom=left, context='EDGES')
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return collide(garment, body, gap)
