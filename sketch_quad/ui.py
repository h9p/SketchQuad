# SPDX-License-Identifier: GPL-3.0-or-later
"""The drawing tool and its sidebar panel."""
import json
from bisect import bisect_right

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import core, curve, garment

GRAB = 12  # pixels: a click this near a point or a line takes hold of it


def to_json(strokes):
    return json.dumps([[tuple(p) for p in s] for s in strokes])


def from_json(text):
    return [[Vector(p) for p in s] for s in json.loads(text)]


def resmooth(obj, body):
    """Gives a layer that was smoothed its smoothness again after its mesh was made anew."""
    times = min(obj.get("sketch_quad_smooth", 0), 3)
    for _ in range(times):
        garment.smooth(obj, body, garment.gap_of(obj, body))
    if times:
        obj.show_wire = False


def rebuild(context, obj):
    """Makes obj's mesh again from its stored lines and the panel's numbers."""
    data = json.loads(obj["sketch_quad"])
    body = context.scene.objects.get(data["body"])
    if body is None:
        return False
    s = context.scene.sketch_quad
    tree = core.surface_tree(body, context.evaluated_depsgraph_get())
    old = obj.data
    segments = from_json(data["segments"])
    if data["kind"] != 'TUBE' and data.get("loops"):
        loop = data["loops"][0]
        segments = curve.four_sides(tree, [Vector(p) for p in loop["points"]], loop["sharp"],
                                    core.units_per_metre(body))
    mesh = core.make(tree, data["kind"], segments, from_json(data["rings"]),
                     s.quad / 100.0, obj.sketch_quad_gap / 100.0, s.hug, core.units_per_metre(body), obj.name)
    for material in old.materials:
        mesh.materials.append(material)
    obj.matrix_world.identity()
    obj.data = mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)
    garment.stick(obj, body, data["kind"] == 'TUBE', obj.sketch_quad_gap / 100.0 * core.units_per_metre(body))
    data["quad"], data["hug"] = s.quad, s.hug
    obj["sketch_quad"] = json.dumps(data)
    resmooth(obj, body)
    return True


class SKETCHQUAD_Settings(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name="Shape",
        items=[('PANEL', "Panel", "Click an outline: a flat piece such as a front or a back"),
               ('TUBE', "Tube", "Click two rings: a sleeve, a skirt, a trouser leg")])
    quad: bpy.props.FloatProperty(name="Quad size (cm)", default=2.0, min=0.4, max=10.0)
    offset: bpy.props.FloatProperty(name="Gap to body (cm)", default=0.1, min=0.0, max=10.0, precision=2, step=5)
    hug: bpy.props.FloatProperty(name="Tube hugs the body", default=0.0, min=0.0, max=1.0)
    mirror: bpy.props.BoolProperty(name="Mirror (draw one half)", default=False)
    seam: bpy.props.FloatProperty(name="Sew edges closer than (cm)", default=8.0, min=0.0, max=30.0)
    fabric: bpy.props.EnumProperty(
        name="Fabric", default='COTTON',
        items=[('SILK', "Silk", ""), ('COTTON', "Cotton", ""), ('DENIM', "Denim", ""), ('LEATHER', "Leather", "")])
    hold_top: bpy.props.BoolProperty(name="Hold the top edge", default=True)


class SKETCHQUAD_OT_draw(bpy.types.Operator):
    bl_idname = "sketch_quad.draw"
    bl_label = "Draw on Body"
    bl_description = "Click points on the active mesh; they join into curves that become quads"
    bl_options = {'REGISTER', 'UNDO'}

    edit: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})
    layer: bpy.props.StringProperty(options={'SKIP_SAVE'})  # a layer to go on drawing, instead of the active one

    @classmethod
    def poll(cls, context):
        return context.area and context.area.type == 'VIEW_3D' and context.mode == 'OBJECT'

    def invoke(self, context, event):
        active = context.active_object
        if self.layer:
            active = context.scene.objects.get(self.layer)
            if active:
                active.hide_set(False)
                for other in context.selected_objects:
                    other.select_set(False)
                active.select_set(True)
                context.view_layer.objects.active = active
        if active is None or active.type != 'MESH':
            self.report({'WARNING'}, "Select the body or a layer first")
            return {'CANCELLED'}
        edit = self.edit or bool(self.layer)
        data = json.loads(active["sketch_quad"]) if "sketch_quad" in active else None
        # with a drawn mesh selected, its body is still what one draws on
        if data:
            self.body = context.scene.objects.get(data["body"])
        elif "sketch_quad_garment" in active:
            self.body = context.scene.objects.get(active["sketch_quad_garment"])
        else:
            self.body = active
        if self.body is None:
            self.report({'WARNING'}, "The body it was drawn on is gone")
            return {'CANCELLED'}
        self.kind = context.scene.sketch_quad.kind
        self.loops = []
        self.obj = self.old_mesh = None
        self.dirty = False
        if edit:
            if not data or "loops" not in data:
                self.report({'WARNING'}, "Select a mesh made with this version first")
                return {'CANCELLED'}
            self.kind = data["kind"]
            self.loops = [{"points": [Vector(p) for p in loop["points"]], "sharp": loop["sharp"], "closed": True}
                          for loop in data["loops"]]
            self.obj, self.old_mesh = active, active.data
            self.before = active["sketch_quad"]
            self.was = active.sketch_quad_gap, active.show_wire, active.modifiers.get("Mirror") is not None
            # the panel takes this layer's own numbers, so that going on drawing does not change it
            s = context.scene.sketch_quad
            s.kind = data["kind"]
            s.offset = active.sketch_quad_gap
            s.quad = data.get("quad", s.quad)
            s.hug = data.get("hug", s.hug)
            s.mirror = self.was[2]
        self.unit = core.units_per_metre(self.body)
        self.tree = core.surface_tree(self.body, context.evaluated_depsgraph_get())
        # a click beside the body (in the air) goes to the depth of the middle of the body
        self.depth = sum((self.body.matrix_world @ Vector(c) for c in self.body.bound_box), Vector()) / 8
        self.region = next(r for r in context.area.regions if r.type == 'WINDOW')
        self.rv3d = context.space_data.region_3d
        self.history = []
        self.drag = None
        self.settings = self.numbers(context)
        self.curves = []
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.paint, (), 'WINDOW', 'POST_VIEW')
        self.redraw_curves()
        self.say(context)
        context.window_manager.modal_handler_add(self)
        context.window.cursor_modal_set('CROSSHAIR')
        return {'RUNNING_MODAL'}

    # state

    def needed(self):
        return 2 if self.kind == 'TUBE' else 1

    def complete(self):
        return len(self.loops) == self.needed() and all(loop["closed"] for loop in self.loops)

    def numbers(self, context):
        s = context.scene.sketch_quad
        return s.quad, s.offset, s.hug, s.mirror

    def remember(self):
        self.history.append([{"points": [p.copy() for p in loop["points"]], "sharp": list(loop["sharp"]),
                              "closed": loop["closed"]} for loop in self.loops])
        del self.history[:-100]

    def redraw_curves(self):
        self.curves = [curve.sample(self.tree, loop["points"], loop["sharp"], loop["closed"], self.unit)
                       for loop in self.loops]

    def say(self, context):
        if self.complete():
            what = "Drag points to shape the curve, then press Enter"
        elif self.kind == 'TUBE':
            what = "Click the points of ring %d of 2, click the first one to close" % \
                (sum(loop["closed"] for loop in self.loops) + 1)
        else:
            what = "Click points around the outline, click the first one to close"
        context.workspace.status_text_set(
            what + "   |   Drag: move   Click line: add   Right-click: corner/smooth   Ctrl+click or X: delete"
            "   Ctrl+Z: undo   Enter: finish   Esc: cancel" +
            ("   Click away from the outline: draw it on to there" if self.complete() else ""))
        context.area.header_text_set(what)

    def changed(self, context):
        """After any edit: new curves and, once the outline is closed, a new mesh to look at."""
        self.dirty = True
        self.redraw_curves()
        if self.complete():
            self.preview(context)
        self.say(context)

    # the mesh

    def preview(self, context):
        s = context.scene.sketch_quad
        segments, rings = [], []
        if self.kind == 'TUBE':
            rings = [points[:-1] for points, anchors in self.curves]
        else:
            segments = curve.four_sides(self.tree, self.loops[0]["points"], self.loops[0]["sharp"], self.unit)
        mesh = core.make(self.tree, self.kind, segments, rings, s.quad / 100.0, s.offset / 100.0, s.hug, self.unit)
        if self.obj is None:
            self.obj = bpy.data.objects.new(garment.next_layer_name(context.scene), mesh)
            context.collection.objects.link(self.obj)
        else:
            previous = self.obj.data
            for material in previous.materials:
                mesh.materials.append(material)
            self.obj.matrix_world.identity()
            self.obj.data = mesh
            if previous != self.old_mesh and previous.users == 0:
                bpy.data.meshes.remove(previous)
        obj = self.obj
        obj.show_wire = True
        obj.show_all_edges = True
        obj.sketch_quad_gap = s.offset
        garment.stick(obj, self.body, self.kind == 'TUBE', s.offset / 100.0 * self.unit)
        obj["sketch_quad"] = json.dumps({
            "body": self.body.name, "kind": self.kind, "quad": s.quad, "hug": s.hug, "segments": to_json(segments), "rings": to_json(rings),
            "loops": [{"points": [tuple(p) for p in loop["points"]], "sharp": loop["sharp"]} for loop in self.loops]})
        self.set_mirror(obj, s.mirror)

    def set_mirror(self, obj, wanted):
        if wanted and not obj.modifiers.get("Mirror"):
            mirror = obj.modifiers.new("Mirror", 'MIRROR')
            mirror.use_clip = True
            mirror.merge_threshold = 0.01 * self.unit / self.body.scale.x
            mirror.mirror_object = self.body
        elif not wanted and obj.modifiers.get("Mirror"):
            obj.modifiers.remove(obj.modifiers["Mirror"])

    # screen

    def paint(self):
        gpu.state.blend_set('ALPHA')
        line = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        line.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        line.uniform_float("lineWidth", 2.5)
        for (points, anchors), loop in zip(self.curves, self.loops):
            if len(points) > 1:
                line.uniform_float("color", (0.2, 0.85, 1.0, 1.0) if loop["closed"] else (1.0, 0.85, 0.2, 1.0))
                batch_for_shader(line, 'LINE_STRIP', {"pos": points}).draw(line)
        dot = gpu.shader.from_builtin('POINT_UNIFORM_COLOR')
        for loop in self.loops:
            corner = curve.corners(loop["points"], loop["sharp"], loop["closed"]) if len(loop["points"]) > 1 \
                else [False] * len(loop["points"])
            for i, p in enumerate(loop["points"]):
                first = i == 0 and not loop["closed"]
                colour = (0.2, 1.0, 0.3, 1.0) if first else (1.0, 0.35, 0.1, 1.0) if corner[i] else (1, 1, 1, 1)
                gpu.state.point_size_set(14.0 if first else 10.0)
                dot.uniform_float("color", colour)
                batch_for_shader(dot, 'POINTS', {"pos": [p]}).draw(dot)
        gpu.state.point_size_set(1.0)
        gpu.state.blend_set('NONE')

    def mouse(self, context, event):
        """The mouse in the 3D view's own pixels, or None over a panel or header."""
        found = None
        for region in context.area.regions:
            x = event.mouse_x - region.x
            y = event.mouse_y - region.y
            if 0 <= x < region.width and 0 <= y < region.height:
                if region.type != 'WINDOW':
                    return None
                found = Vector((x, y))
        return found

    def on_screen(self, p):
        return view3d_utils.location_3d_to_region_2d(self.region, self.rv3d, p)

    def on_body(self, mouse, depth=None):
        origin = view3d_utils.region_2d_to_origin_3d(self.region, self.rv3d, mouse)
        direction = view3d_utils.region_2d_to_vector_3d(self.region, self.rv3d, mouse)
        # start in front of everything in an orthographic view too
        place, normal = self.tree.ray_cast(origin - direction * 100.0, direction)[:2]
        if place is not None:
            self.depth = place + normal * 0.002 * self.unit
            return self.depth.copy()
        return view3d_utils.region_2d_to_location_3d(self.region, self.rv3d, mouse, depth or self.depth)

    def point_at(self, mouse):
        """(loop, point) under the mouse; of several, the nearest to the viewer."""
        viewer = self.rv3d.view_matrix
        found = []
        for k, loop in enumerate(self.loops):
            for i, p in enumerate(loop["points"]):
                s = self.on_screen(p)
                if s is not None and (s - mouse).length < GRAB:
                    found.append(((viewer @ p).z, k, i))
        return max(found)[1:] if found else None

    def line_at(self, mouse, reach=GRAB):
        """(loop, index to insert at) for the curve under the mouse, or the nearest one within reach pixels."""
        best = None
        for k, (points, anchors) in enumerate(self.curves):
            for j, p in enumerate(points):
                s = self.on_screen(p)
                if s is not None and (s - mouse).length < reach and (best is None or (s - mouse).length < best[0]):
                    best = ((s - mouse).length, k, bisect_right(anchors, j))
        return best[1:] if best else None

    # edits

    def press(self, context, mouse, delete):
        found = self.point_at(mouse)
        if found:
            k, i = found
            loop = self.loops[k]
            if delete:
                self.delete(context, k, i)
                return
            self.remember()
            if i == 0 and not loop["closed"] and len(loop["points"]) >= 3:
                loop["closed"] = True
                self.changed(context)
            self.drag = (k, i, mouse, False)
            return
        if delete:
            return
        p = self.on_body(mouse)
        # once the outline is closed, a click anywhere draws it on: the nearest stretch of line goes to that point
        line = self.line_at(mouse, float("inf") if self.complete() else GRAB)
        if line:
            k, i = line
            self.remember()
            self.loops[k]["points"].insert(i, p)
            self.loops[k]["sharp"].insert(i, None)
            self.drag = (k, i, mouse, False)
            self.changed(context)
            return
        if not self.loops or self.loops[-1]["closed"]:
            if len(self.loops) >= self.needed():
                return
            self.remember()
            self.loops.append({"points": [], "sharp": [], "closed": False})
        else:
            self.remember()
        loop = self.loops[-1]
        loop["points"].append(p)
        loop["sharp"].append(None)
        self.drag = (len(self.loops) - 1, len(loop["points"]) - 1, mouse, False)
        self.changed(context)

    def delete(self, context, k, i):
        self.remember()
        loop = self.loops[k]
        del loop["points"][i]
        del loop["sharp"][i]
        if len(loop["points"]) < 3:
            loop["closed"] = False
        if not loop["points"]:
            del self.loops[k]
        elif not loop["closed"]:
            # the loop being drawn is always the last one
            self.loops.append(self.loops.pop(k))
        self.drag = None
        self.changed(context)

    # finishing

    def close_open_loop(self):
        if self.loops and not self.loops[-1]["closed"] and len(self.loops[-1]["points"]) >= 3:
            self.remember()
            self.loops[-1]["closed"] = True
            self.dirty = True

    def finish(self, context):
        self.close_open_loop()
        if not self.complete():
            self.changed(context)
            self.report({'WARNING'}, "A tube needs two rings of at least 3 points" if self.kind == 'TUBE'
                        else "Click at least 3 points first")
            return {'RUNNING_MODAL'}
        self.end(context)
        # a layer that was only looked at stays exactly as it is, hand work and all
        if self.dirty:
            self.changed(context)
            resmooth(self.obj, self.body)
        if self.old_mesh and self.old_mesh != self.obj.data and self.old_mesh.users == 0:
            bpy.data.meshes.remove(self.old_mesh)
        for other in context.selected_objects:
            other.select_set(False)
        self.obj.select_set(True)
        context.view_layer.objects.active = self.obj
        self.report({'INFO'}, "%d quads" % len(self.obj.data.polygons))
        return {'FINISHED'}

    def cancel_all(self, context):
        self.end(context)
        if self.old_mesh:
            made = self.obj.data
            self.obj.data = self.old_mesh
            self.obj["sketch_quad"] = self.before
            gap, wire, mirrored = self.was
            self.set_mirror(self.obj, mirrored)
            if self.obj.sketch_quad_gap != gap:
                self.obj.sketch_quad_gap = gap
            self.obj.show_wire = wire
            if made != self.old_mesh and made.users == 0:
                bpy.data.meshes.remove(made)
        elif self.obj:
            made = self.obj.data
            bpy.data.objects.remove(self.obj)
            if made.users == 0:
                bpy.data.meshes.remove(made)
        return {'CANCELLED'}

    def end(self, context):
        bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW')
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        context.area.header_text_set(None)
        context.area.tag_redraw()

    def modal(self, context, event):
        context.area.tag_redraw()
        pressed = event.value == 'PRESS'
        if self.numbers(context) != self.settings:
            self.settings = self.numbers(context)
            self.changed(context)
        if event.type == 'ESC' and pressed:
            return self.cancel_all(context)
        if event.type in {'RET', 'NUMPAD_ENTER'} and pressed:
            return self.finish(context)
        if event.type == 'Z' and event.ctrl:
            if pressed and self.history:
                self.loops = self.history.pop()
                self.drag = None
                self.changed(context)
            return {'RUNNING_MODAL'}
        if event.type == 'BACK_SPACE' and pressed:
            if self.loops:
                self.delete(context, len(self.loops) - 1, len(self.loops[-1]["points"]) - 1)
            return {'RUNNING_MODAL'}
        if event.type in {'X', 'DEL'} and pressed:
            mouse = self.mouse(context, event)
            found = mouse and self.point_at(mouse)
            if found:
                self.delete(context, *found)
            return {'RUNNING_MODAL'}
        if event.type == 'RIGHTMOUSE':
            mouse = self.mouse(context, event)
            if mouse is None:
                return {'PASS_THROUGH'}
            found = pressed and self.point_at(mouse)
            if found:
                k, i = found
                loop = self.loops[k]
                self.remember()
                loop["sharp"][i] = not curve.corners(loop["points"], loop["sharp"], loop["closed"])[i]
                self.changed(context)
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            if event.alt:
                return {'PASS_THROUGH'}
            if event.value in {'PRESS', 'DOUBLE_CLICK'}:
                mouse = self.mouse(context, event)
                if mouse is None:
                    return {'PASS_THROUGH'}
                self.press(context, mouse, event.ctrl)
                return {'RUNNING_MODAL'}
            if event.value == 'RELEASE':
                if self.drag is None:
                    return {'PASS_THROUGH'}
                moved = self.drag[3]
                self.drag = None
                if moved:
                    self.changed(context)
                return {'RUNNING_MODAL'}
        if event.type == 'MOUSEMOVE' and self.drag is not None:
            k, i, start, moved = self.drag
            mouse = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
            if moved or (mouse - start).length > 3:
                points = self.loops[k]["points"]
                points[i] = self.on_body(mouse, points[i])
                self.drag = (k, i, start, True)
                self.redraw_curves()
            return {'RUNNING_MODAL'}
        # orbit, pan, zoom and the sidebar stay Blender's own
        if event.type in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM',
                          'NDOF_MOTION', 'MOUSEMOVE', 'N'} or event.type.startswith('NUMPAD'):
            return {'PASS_THROUGH'}
        return {'RUNNING_MODAL'}


class SKETCHQUAD_OT_rebuild(bpy.types.Operator):
    bl_idname = "sketch_quad.rebuild"
    bl_label = "Rebuild"
    bl_description = "Make the selected drawn mesh again with these numbers (hand edits are lost)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.active_object and "sketch_quad" in context.active_object

    def execute(self, context):
        if not rebuild(context, context.active_object):
            self.report({'WARNING'}, "The body it was drawn on is gone")
            return {'CANCELLED'}
        return {'FINISHED'}


class SKETCHQUAD_OT_smooth(bpy.types.Operator):
    bl_idname = "sketch_quad.smooth"
    bl_label = "Smooth Surface"
    bl_description = "Even out the quads and remove bumps, keeping the body outside (press again for more)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return context.mode == 'OBJECT' and o is not None and ("sketch_quad" in o or "sketch_quad_garment" in o) \
            and not any(m.type == 'CLOTH' for m in o.modifiers)

    def execute(self, context):
        obj = context.active_object
        body = garment.body_of(obj) or context.scene.objects.get(obj.get("sketch_quad_garment", ""))
        if body is None:
            self.report({'WARNING'}, "The body it was drawn on is gone")
            return {'CANCELLED'}
        unit = core.units_per_metre(body)
        gap = garment.gap_of(obj, body) if "sketch_quad" in obj else \
            max([garment.gap_of(o, body) for o in garment.layers(context.scene)] + [0.001 * unit])
        garment.smooth(obj, body, gap)
        if "sketch_quad" in obj:
            obj["sketch_quad_smooth"] = obj.get("sketch_quad_smooth", 0) + 1  # kept when it is drawn on again
        obj.show_wire = False  # the lines would hide how smooth it is (they are still there in Edit Mode)
        return {'FINISHED'}


class SKETCHQUAD_OT_layer(bpy.types.Operator):
    bl_idname = "sketch_quad.layer"
    bl_label = "Layer"
    bl_description = "Select, show or hide, or delete this layer"
    bl_options = {'REGISTER', 'UNDO'}

    name: bpy.props.StringProperty()
    action: bpy.props.EnumProperty(items=[('SELECT', "Select", ""), ('SHOW', "Show", ""), ('DELETE', "Delete", "")])

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        obj = context.scene.objects.get(self.name)
        if obj is None:
            return {'CANCELLED'}
        if self.action == 'SHOW':
            obj.hide_set(not obj.hide_get())
        elif self.action == 'DELETE':
            mesh = obj.data
            bpy.data.objects.remove(obj)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        else:
            obj.hide_set(False)
            for other in context.selected_objects:
                other.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
        return {'FINISHED'}


class SKETCHQUAD_OT_combine(bpy.types.Operator):
    bl_idname = "sketch_quad.combine"
    bl_label = "Combine Layers"
    bl_description = "Join the visible layers into one garment and sew edges that are near each other"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and any(o.visible_get() for o in garment.layers(context.scene))

    def execute(self, context):
        pieces = [o for o in garment.layers(context.scene) if o.visible_get()]
        body = context.scene.objects.get(json.loads(pieces[0]["sketch_quad"])["body"])
        if body is None:
            self.report({'WARNING'}, "The body it was drawn on is gone")
            return {'CANCELLED'}
        unit = core.units_per_metre(body)
        made, seams = garment.combine(context, body, pieces, context.scene.sketch_quad.seam / 100.0 * unit)
        gap = max(garment.gap_of(o, body) for o in pieces)
        garment.collide(made, body, gap)
        # the layers stay, hidden, so they can still be edited and combined again
        for piece in pieces:
            piece.hide_set(True)
        for other in context.selected_objects:
            other.select_set(False)
        made.select_set(True)
        context.view_layer.objects.active = made
        self.report({'INFO'}, "%d layers combined, %d sewing threads" % (len(pieces), seams))
        return {'FINISHED'}


class SKETCHQUAD_OT_simulate(bpy.types.Operator):
    bl_idname = "sketch_quad.simulate"
    bl_label = "Simulate"
    bl_description = "Drape the garment on the body"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.EnumProperty(items=[('PLAY', "Play", ""), ('KEEP', "Keep", ""), ('RESET', "Reset", "")])

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.active_object and "sketch_quad_garment" in context.active_object

    def execute(self, context):
        made = context.active_object
        body = context.scene.objects.get(made["sketch_quad_garment"])
        if body is None:
            self.report({'WARNING'}, "The body it was drawn on is gone")
            return {'CANCELLED'}
        s = context.scene.sketch_quad
        unit = core.units_per_metre(body)
        if context.screen and context.screen.is_animation_playing:
            bpy.ops.screen.animation_cancel(restore_frame=False)
        if self.action == 'PLAY':
            garment.add_cloth(context, made, body, s.fabric, s.hold_top, s.quad / 100.0 * unit)
            context.scene.sync_mode = 'NONE'  # every frame is computed, none skipped
            if not bpy.app.background:
                bpy.ops.screen.animation_play()
        elif self.action == 'KEEP':
            gap = max([garment.gap_of(o, body) for o in garment.layers(context.scene)] + [0.001 * unit])
            garment.keep_shape(context, made, body, s.seam / 100.0 * unit, gap)
            context.scene.frame_set(1)
        else:
            garment.remove_cloth(made)
            context.scene.frame_set(1)
        return {'FINISHED'}


class SKETCHQUAD_PT_panel(bpy.types.Panel):
    bl_label = "SketchQuad"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SketchQuad"

    def draw(self, context):
        s = context.scene.sketch_quad
        active = context.active_object
        layout = self.layout
        layout.prop(s, "kind", expand=True)
        layout.prop(s, "quad")
        layout.prop(s, "offset")
        if s.kind == 'TUBE':
            layout.prop(s, "hug")
        layout.prop(s, "mirror")
        row = layout.row()
        row.scale_y = 1.6
        if active is not None and "sketch_quad" in active:
            row.operator("sketch_quad.draw", text="Continue Drawing", icon='GREASEPENCIL').edit = True
            layout.operator("sketch_quad.draw", text="New Layer", icon='ADD')
        else:
            row.operator("sketch_quad.draw", icon='GREASEPENCIL')

        row = layout.row()
        row.scale_y = 1.4
        row.operator("sketch_quad.smooth", icon='MOD_SMOOTH')

        pieces = garment.layers(context.scene)
        if pieces:
            box = layout.box()
            box.label(text="Layers", icon='RENDERLAYERS')
            for piece in pieces:
                row = box.row(align=True)
                op = row.operator("sketch_quad.layer", text=piece.name, depress=piece == active)
                op.name, op.action = piece.name, 'SELECT'
                row.operator("sketch_quad.draw", text="", icon='GREASEPENCIL').layer = piece.name
                op = row.operator("sketch_quad.layer", text="", icon='HIDE_ON' if piece.hide_get() else 'HIDE_OFF')
                op.name, op.action = piece.name, 'SHOW'
                op = row.operator("sketch_quad.layer", text="", icon='TRASH')
                op.name, op.action = piece.name, 'DELETE'
            if active in pieces:
                box.prop(active, "sketch_quad_gap")
                box.operator("sketch_quad.rebuild", icon='FILE_REFRESH')
            box.prop(s, "seam")
            box.operator("sketch_quad.combine", icon='AUTOMERGE_ON')

        if active is not None and "sketch_quad_garment" in active:
            box = layout.box()
            box.label(text="Simulation", icon='MOD_CLOTH')
            box.prop(s, "fabric")
            box.prop(s, "hold_top")
            row = box.row()
            row.scale_y = 1.6
            row.operator("sketch_quad.simulate", icon='PLAY').action = 'PLAY'
            row = box.row(align=True)
            row.operator("sketch_quad.simulate", text="Keep Shape", icon='CHECKMARK').action = 'KEEP'
            row.operator("sketch_quad.simulate", text="Reset", icon='LOOP_BACK').action = 'RESET'


ARABIC = {
    "SketchQuad": "ارسم الشبكة", "Shape": "الشكل", "Panel": "قطعة", "Tube": "أنبوب",
    "Quad size (cm)": "حجم المربع (سم)",
    "Tube hugs the body": "التصاق الأنبوب بالجسم", "Mirror (draw one half)": "مرآة (ارسم نصف واحد)",
    "Draw on Body": "ارسم على الجسم", "Rebuild": "أعد البناء", "Continue Drawing": "كمّل الرسم", "New Layer": "طبقة جديدة", "Smooth Surface": "نعّم السطح",
    "Layers": "الطبقات", "Combine Layers": "ادمج الطبقات", "Sew edges closer than (cm)": "خيّط الحواف الأقرب من (سم)",
    "Simulation": "المحاكاة", "Simulate": "حاكي القماش", "Keep Shape": "ثبّت الشكل", "Reset": "رجّع", "Fabric": "القماش",
    "Silk": "حرير", "Cotton": "قطن", "Denim": "جينز", "Leather": "جلد", "Hold the top edge": "ثبّت الحافة العليا",
    "Gap to body (cm)": "البعد عن الجسم (سم)",
}

CLASSES = (SKETCHQUAD_Settings, SKETCHQUAD_OT_draw, SKETCHQUAD_OT_rebuild, SKETCHQUAD_OT_smooth, SKETCHQUAD_OT_layer, SKETCHQUAD_OT_combine,
           SKETCHQUAD_OT_simulate, SKETCHQUAD_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.sketch_quad = bpy.props.PointerProperty(type=SKETCHQUAD_Settings)
    bpy.types.Object.sketch_quad_gap = bpy.props.FloatProperty(
        name="Gap to body (cm)", default=0.1, min=0.0, max=10.0, precision=2, step=5, update=garment.gap_changed)
    table = {}
    for english, arabic in ARABIC.items():
        for context in ("*", "Operator"):
            table[(context, english)] = arabic
    bpy.app.handlers.depsgraph_update_post.append(garment.watch)
    bpy.app.translations.register(__package__, {"ar_EG": table, "ar": table})


def unregister():
    bpy.app.translations.unregister(__package__)
    if garment.watch in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(garment.watch)
    del bpy.types.Scene.sketch_quad
    del bpy.types.Object.sketch_quad_gap
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
