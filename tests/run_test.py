"""End-to-end test with real (simulated) mouse events on a generated mannequin; also saves the README picture.

blender --factory-startup --enable-event-simulate -p 0 0 1400 900 --python tests/run_test.py -- <output folder>
"""
import json
import math
import os
import sys
import traceback

import bmesh
import bpy
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[sys.argv.index('--') + 1]
sys.path.insert(0, ROOT)
os.makedirs(OUT, exist_ok=True)
log = open(os.path.join(OUT, "log.txt"), "w", encoding="utf-8")
failed = []


def say(*a):
    log.write(" ".join(str(x) for x in a) + "\n")
    log.flush()


def check(what, ok):
    say("PASS" if ok else "FAIL", what)
    if not ok:
        failed.append(what)


def mannequin():
    """A simple A-pose figure about 1.7 m tall, made of balls strung along its limbs and remeshed into one skin."""
    bm = bmesh.new()

    def limb(a, ra, b, rb, depth=1.0):
        a, b = Vector(a), Vector(b)
        steps = max(2, int((b - a).length / 0.02))
        for k in range(steps + 1):
            t = k / steps
            place = Matrix.Translation(a.lerp(b, t)) @ Matrix.Diagonal((1.0, depth, 1.0, 1.0))
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=ra + (rb - ra) * t, matrix=place)

    limb((0, 0, 0.93), 0.17, (0, 0, 1.08), 0.125, 0.72)   # hips to waist
    limb((0, 0, 1.08), 0.125, (0, 0, 1.36), 0.17, 0.68)   # chest
    limb((0, 0, 1.40), 0.09, (0, 0, 1.52), 0.05)          # neck
    limb((0, 0, 1.60), 0.095, (0, 0, 1.63), 0.095)        # head
    for side in (-1, 1):
        limb((side * 0.13, 0, 1.38), 0.065, (side * 0.30, 0, 1.15), 0.045)
        limb((side * 0.30, 0, 1.15), 0.045, (side * 0.45, 0, 0.90), 0.028)
        limb((side * 0.09, 0, 0.92), 0.088, (side * 0.11, 0, 0.50), 0.052)
        limb((side * 0.11, 0, 0.50), 0.052, (side * 0.12, 0, 0.06), 0.034)
    mesh = bpy.data.meshes.new("Mannequin")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Mannequin", mesh)
    bpy.context.scene.collection.objects.link(obj)
    remesh = obj.modifiers.new("Remesh", 'REMESH')
    remesh.mode, remesh.voxel_size, remesh.use_smooth_shade = 'VOXEL', 0.012, True
    smooth = obj.modifiers.new("Smooth", 'SMOOTH')
    smooth.factor, smooth.iterations = 0.6, 8
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    for m in list(obj.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)
    return obj


def view3d():
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return window, area, region


def look(direction=(0, -1, 0)):
    area = view3d()[1]
    rv = area.spaces.active.region_3d
    rv.view_perspective = 'ORTHO'
    rv.view_rotation = Vector(direction).to_track_quat('Z', 'Y')
    rv.view_location = (0, 0, 0.95)
    rv.view_distance = 2.3
    area.tag_redraw()


def screen(x, z):
    window, area, region = view3d()
    p = view3d_utils.location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, -0.1, z)))
    return int(p.x + region.x), int(p.y + region.y)


def mouse(kind, value, at, **keys):
    view3d()[0].event_simulate(kind, value, x=at[0], y=at[1], **keys)


def click(at, button='LEFTMOUSE', **keys):
    mouse('MOUSEMOVE', 'NOTHING', at)
    yield
    mouse(button, 'PRESS', at, **keys)
    yield
    mouse(button, 'RELEASE', at, **keys)
    yield


def drag(a, b):
    mouse('MOUSEMOVE', 'NOTHING', a)
    yield
    mouse('LEFTMOUSE', 'PRESS', a)
    yield
    for k in range(1, 13):
        mouse('MOUSEMOVE', 'NOTHING', (a[0] + (b[0] - a[0]) * k // 12, a[1] + (b[1] - a[1]) * k // 12))
    yield
    mouse('LEFTMOUSE', 'RELEASE', b)
    yield


def key(name, **keys):
    for value in ("PRESS", "RELEASE"):
        mouse(name, value, screen(0.5, 1.5), **keys)
    yield


def stored(obj):
    return json.loads(obj["sketch_quad"])


def snapshot(name):
    window, area, region = view3d()
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=os.path.join(OUT, name + ".png"))


def made():
    return [o for o in bpy.data.objects if "sketch_quad" in o]


def all_quads(obj):
    return len(obj.data.polygons) > 0 and all(len(p.vertices) == 4 for p in obj.data.polygons)


def steps():
    import sketch_quad
    from sketch_quad import core
    sketch_quad.register()
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    body = mannequin()
    body.select_set(False)
    for value in ("PRESS", "RELEASE"):  # closes the start-up splash
        view3d()[0].event_simulate("ESC", value, x=700, y=400)
    yield
    look()
    yield

    def start(quad, offset, edit=False):
        s = bpy.context.scene.sketch_quad
        s.quad, s.offset = quad, offset
        if not edit:
            s.kind = 'PANEL'
            bpy.context.view_layer.objects.active = body
        window, area, region = view3d()
        with bpy.context.temp_override(window=window, area=area, region=region):
            return bpy.ops.sketch_quad.draw('INVOKE_DEFAULT', edit=edit)

    corners = [(-0.10, 1.10), (0.10, 1.10), (0.11, 1.33), (-0.11, 1.33)]
    start(2.0, 0.8)
    yield
    for c in corners:
        yield from click(screen(*c))
    check("no mesh before the outline is closed", not made())
    yield from click(screen(*corners[0]))
    check("clicking the first point closes and previews", len(made()) == 1 and all_quads(made()[0]))
    obj = made()[0]

    def points():
        return stored(obj)["loops"][0]["points"]

    check("four points stored", len(points()) == 4)
    before = [v.co.copy() for v in obj.data.vertices]
    yield from drag(screen(0.10, 1.10), screen(0.13, 1.08))
    check("dragging a point moves it and the mesh", abs(points()[1][0] - 0.13) < 0.01
          and [v.co for v in obj.data.vertices] != before)
    yield from click(screen(0.0, 1.33))
    check("clicking the line adds a point", len(points()) == 5)
    top = next(i for i, p in enumerate(points()) if abs(p[0]) < 0.02 and p[2] > 1.25)
    yield from drag(screen(points()[top][0], points()[top][2]), screen(0.0, 1.38))
    check("the new point bends the curve", points()[top][2] > 1.36)
    yield from click(screen(points()[top][0], points()[top][2]), button='RIGHTMOUSE')
    check("right-click switches corner / smooth", stored(obj)["loops"][0]["sharp"][top] in (True, False))
    yield from key('Z', ctrl=True)
    check("ctrl+z takes it back", stored(obj)["loops"][0]["sharp"][top] is None)
    yield from click(screen(points()[top][0], points()[top][2]), ctrl=True)
    check("ctrl+click deletes the point", len(points()) == 4)
    yield from key('Z', ctrl=True)
    check("ctrl+z brings it back", len(points()) == 5)
    snapshot("editing")
    yield from key('RET')
    check("enter finishes", bpy.context.view_layer.objects.active == obj and all_quads(obj))

    kept = (len(obj.data.vertices), list(points()))
    check("edit points starts", start(2.0, 0.8, edit=True) == {'RUNNING_MODAL'})
    yield
    yield from drag(screen(-0.11, 1.33), screen(-0.07, 1.30))
    yield from key('ESC')
    check("esc keeps the mesh as it was", (len(obj.data.vertices), points()) == kept and len(made()) == 1)
    start(2.0, 0.8, edit=True)
    yield
    yield from drag(screen(-0.11, 1.33), screen(-0.07, 1.30))
    yield from key('RET')
    check("edit then enter keeps the change", points() != kept[1] and len(made()) == 1)

    # going on drawing a layer: with its row's pencil, a click away from the outline, its own numbers kept
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = body
    bpy.context.scene.sketch_quad.quad = 5.0
    window, area, region = view3d()
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.sketch_quad.smooth.poll()
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.sketch_quad.smooth()
        bpy.context.view_layer.objects.active = body
    smoothed = len(obj.data.vertices)
    untouched = [v.co.copy() for v in obj.data.vertices]
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.sketch_quad.draw('INVOKE_DEFAULT', layer=obj.name)
    yield
    yield from key('RET')
    check("open and enter without a change leaves the mesh alone", [v.co for v in obj.data.vertices] == untouched)
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.sketch_quad.draw('INVOKE_DEFAULT', layer=obj.name)
    yield
    check("the layer's own quad size comes back", bpy.context.scene.sketch_quad.quad == 2.0)
    had = len(points())
    yield from click(screen(0.17, 1.20))
    check("a click away from the outline draws it on to there",
          len(points()) == had + 1 and any(abs(p[0] - 0.17) < 0.02 for p in points()))
    yield from key('RET')
    check("it is smooth again afterwards", len(obj.data.vertices) > smoothed * 0.7 and not obj.show_wire
          and obj.get("sketch_quad_smooth") == 1 and len(made()) == 1)

    start(2.5, 0.8)
    yield
    for c in [(-0.12, 1.04), (0.12, 1.04), (0.18, 0.80), (0.0, 0.76), (-0.18, 0.80)]:
        yield from click(screen(*c))
    yield from key('RET')
    check("enter closes an open outline", len(made()) == 2 and all_quads(made()[1]))
    count = len(made()[1].data.polygons)
    bpy.context.scene.sketch_quad.quad = 4.0
    window, area, region = view3d()
    with bpy.context.temp_override(window=window, area=area, region=region):
        result = bpy.ops.sketch_quad.rebuild()
    check("rebuild with bigger quads makes fewer", result == {'FINISHED'} and len(made()[1].data.polygons) < count)

    tree = core.surface_tree(body, bpy.context.evaluated_depsgraph_get())

    def ring(centre, axis, radius):
        centre, axis = Vector(centre), Vector(axis).normalized()
        u = axis.orthogonal().normalized()
        w = axis.cross(u)
        points = []
        for k in range(40):
            a = math.tau * k / 40
            d = u * math.cos(a) + w * math.sin(a)
            hit = tree.ray_cast(centre + d * radius, -d, radius)
            points.append(hit[0] if hit[0] is not None else centre + d * radius)
        return points

    mesh = core.make(tree, 'TUBE', [], [ring((0.255, 0, 1.211), (0.17, 0, -0.23), 0.065),
                                        ring((0.39, 0, 1.0), (0.15, 0, -0.25), 0.055)], 0.02, 0.008, 0.5, 1.0, "Sleeve")
    sleeve = bpy.data.objects.new("Sleeve", mesh)
    bpy.context.scene.collection.objects.link(sleeve)
    check("two rings make a tube of quads", all_quads(sleeve))
    bpy.ops.object.select_all(action='DESELECT')
    for o in made() + [sleeve]:
        o.show_wire = True
        o.show_all_edges = True
    window, area, region = view3d()
    space = area.spaces.active
    space.overlay.show_floor = False
    space.overlay.show_axis_x = space.overlay.show_axis_y = False
    space.overlay.show_cursor = False
    look((0.45, -1, 0.1))
    for _ in range(4):
        yield
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=os.path.join(OUT, "example.png"))
    say("DONE", "failed:", len(failed))


run = steps()


def tick():
    try:
        next(run)
        return 0.15
    except StopIteration:
        pass
    except Exception:
        say(traceback.format_exc())
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=2.0)
