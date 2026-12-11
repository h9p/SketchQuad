"""Layers, combining and cloth on a body from a .blend file or a generated cylinder; saves pictures.

blender --factory-startup -p 0 0 1400 900 --python tests/drape_test.py -- <output folder> [body.blend object]
"""
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[sys.argv.index('--') + 1:]
OUT = args[0]
sys.path.insert(0, ROOT)
os.makedirs(OUT, exist_ok=True)
log = open(os.path.join(OUT, "log.txt"), "w", encoding="utf-8")


def say(*a):
    log.write(" ".join(str(x) for x in a) + "\n")
    log.flush()


def check(what, ok):
    say("PASS" if ok else "FAIL", what)


def view():
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return window, area, region


def snapshot(name, direction):
    window, area, region = view()
    scene = bpy.context.scene
    rv = area.spaces.active.region_3d
    rv.view_perspective = 'ORTHO'
    rv.view_rotation = Vector(direction).to_track_quat('Z', 'Y')
    rv.view_location = (0, 0, 1.05)
    rv.view_distance = 1.9
    area.spaces.active.overlay.show_floor = False
    area.spaces.active.overlay.show_axis_x = area.spaces.active.overlay.show_axis_y = False
    scene.render.resolution_x, scene.render.resolution_y = 900, 900
    scene.render.filepath = os.path.join(OUT, name + ".png")
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.render.opengl(write_still=True, view_context=True)


def run():
    import sketch_quad
    from sketch_quad import core, garment
    sketch_quad.register()
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    if len(args) > 1:
        with bpy.data.libraries.load(args[1]) as (src, dst):
            dst.objects = [args[2]]
        body = dst.objects[0]
        bpy.context.scene.collection.objects.link(body)
        body.parent = None
        body.modifiers.clear()
    else:
        bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=0.15, depth=1.4, location=(0, 0, 0.9))
        body = bpy.context.object
    depsgraph = bpy.context.evaluated_depsgraph_get()
    tree = core.surface_tree(body, depsgraph)

    def on_front(x, z, back=False):
        d = -1.0 if back else 1.0
        hit = tree.ray_cast(Vector((x, -d, z)), Vector((0, d, 0)))
        return hit[0] if hit[0] is not None else Vector((x, -0.1 * d, z))

    def panel(corners, back):
        sides = []
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sides.append([on_front(a[0] + (b[0] - a[0]) * k / 20, a[1] + (b[1] - a[1]) * k / 20, back)
                          for k in range(21)])
        mesh = core.make(tree, 'PANEL', sides, [], 0.02, 0.001, 0.0, 1.0)
        obj = bpy.data.objects.new(garment.next_layer_name(bpy.context.scene), mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.sketch_quad_gap = 0.1
        garment.stick(obj, body, False, 0.001)
        obj["sketch_quad"] = '{"body": "%s", "kind": "PANEL"}' % body.name
        return obj

    def side(z):  # half the width of the body at this height (the hands are further out)
        hit = tree.ray_cast(Vector((0.24, 0, z)), Vector((-1, 0, 0)))
        return hit[0].x - 0.006 if hit[0] is not None else 0.15

    shape = [(-side(0.97), 0.97), (side(0.97), 0.97), (side(0.74), 0.74), (-side(0.74), 0.74)]
    say("half widths", round(side(0.97), 3), round(side(0.74), 3))
    front, back = panel(shape, False), panel(shape, True)
    from sketch_quad import solid
    whole = solid.Body(body, bpy.context.evaluated_depsgraph_get())

    def poking(obj):
        """Body vertices that come out through the cloth."""
        from mathutils.bvhtree import BVHTree
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        me = evaluated.to_mesh()
        cloth = BVHTree.FromPolygons([evaluated.matrix_world @ v.co for v in me.vertices],
                                     [tuple(p.vertices) for p in me.polygons])
        count = 0
        for p, n in whole.near([evaluated.matrix_world @ v.co for v in me.vertices], 0.05):
            hit, face_normal = cloth.ray_cast(p - n * 0.04, n, 0.04)[:2]
            count += hit is not None and face_normal.dot(n) > 0.1
        evaluated.to_mesh_clear()
        return count

    # a big piece over the chest with coarse quads: the hardest shape to keep outside
    chest = panel([(-0.13, 1.10), (0.13, 1.10), (0.13, 1.36), (-0.13, 1.36)], False)
    check("coarse panel over the chest: body does not come through (%d)" % poking(chest), poking(chest) == 0)
    chest.data.vertices[len(chest.data.vertices) // 2].co.y += 0.05
    chest.data.update()
    garment.settle() if garment._waiting else (garment._waiting.add(chest.name), garment.settle())
    check("after pushing a vertex inside by hand it comes out again (%d)" % poking(chest), poking(chest) == 0)
    bpy.data.objects.remove(chest)
    check("two drawings make two layers", [o.name for o in garment.layers(bpy.context.scene)] == ["Layer 1", "Layer 2"])
    snapshot("layers", (0.55, -1, 0.15))
    bpy.context.view_layer.objects.active = front
    front.sketch_quad_gap = 2.0
    check("the gap can be changed", abs(front.modifiers["Stick to body"].offset - 0.02) < 1e-6)
    front.sketch_quad_gap = 0.1
    bpy.context.scene.sketch_quad.seam = 8.0
    check("combine runs", bpy.ops.sketch_quad.combine() == {'FINISHED'})
    made = bpy.context.view_layer.objects.active
    seams = sum(1 for e in made.data.edges if e.is_loose)
    check("layers: body does not come through", poking(front) == 0 and poking(back) == 0)
    check("combined: body does not come through (%d)" % poking(made), poking(made) == 0)
    check("pieces are sewn", seams >= 3)
    check("layers are kept, hidden", front.hide_get() and back.hide_get())
    say("verts", len(made.data.vertices), "sewing", seams)

    def widest_seam(obj):
        me = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        lengths = [(me.vertices[e.vertices[0]].co - me.vertices[e.vertices[1]].co).length
                   for e in me.edges if e.is_loose]
        return sum(lengths) / max(1, len(lengths))

    before = widest_seam(made)
    check("simulate starts", bpy.ops.sketch_quad.simulate(action='PLAY') == {'FINISHED'})
    if bpy.context.screen and bpy.context.screen.is_animation_playing:
        bpy.ops.screen.animation_cancel(restore_frame=False)
    for frame in range(1, garment.FRAMES + 1):
        bpy.context.scene.frame_set(frame)
    after = widest_seam(made)
    say("mean seam gap before %.4f after %.4f" % (before, after))
    check("sewing pulls the seams together", after < before * 0.6)
    pts = [v.co for v in made.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices]
    say("z range %.2f..%.2f" % (min(p.z for p in pts), max(p.z for p in pts)))
    check("the garment stays where it was drawn", min(p.z for p in pts) < 0.78 and max(p.z for p in pts) > 0.94)
    inside = 0
    for p in pts:
        hit, normal = tree.find_nearest(p)[:2]
        inside += (p - hit).dot(normal) < -0.003
    say("vertices more than 3 mm inside the body:", inside, "of", len(pts))
    me = made.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    probes = pts + [p.center for p in me.polygons]
    high = sorted((p - tree.find_nearest(p)[0]).dot(tree.find_nearest(p)[1]) * 1000 for p in probes)
    say("height over the body (mm): lowest %.1f, 5%% %.1f, median %.1f, highest %.1f" %
        (high[0], high[len(high) // 20], high[len(high) // 2], high[-1]))
    made.select_set(False)
    check("nothing goes into the body", inside == 0)
    snapshot("draped_front", (0.55, -1, 0.15))
    snapshot("draped_back", (-0.55, 1, 0.15))
    made.select_set(True)
    check("keep shape runs", bpy.ops.sketch_quad.simulate(action='KEEP') == {'FINISHED'})
    check("cloth is gone and seams joined", not any(m.type == 'CLOTH' for m in made.modifiers)
          and sum(1 for e in made.data.edges if e.is_loose) < seams)
    check("kept shape: body does not come through (%d)" % poking(made), poking(made) == 0)
    check("seams are closed and the garment is all quads", not any(e.is_loose for e in made.data.edges)
          and all(len(p.vertices) == 4 for p in made.data.polygons))
    say("sewing left", sum(1 for e in made.data.edges if e.is_loose))
    where = [v.co.copy() for v in made.data.vertices]
    bpy.ops.sketch_quad.simulate(action='PLAY')
    if bpy.context.screen.is_animation_playing:
        bpy.ops.screen.animation_cancel(restore_frame=False)
    bpy.ops.sketch_quad.simulate(action='RESET')
    check("reset leaves no cloth", not any(m.type == 'CLOTH' for m in made.modifiers))
    check("reset restores the shape", all((v.co - w).length < 1e-5 for v, w in zip(made.data.vertices, where)))
    say("DONE")


def start():
    try:
        run()
    except Exception:
        say(traceback.format_exc())
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(start, first_interval=2.0)
