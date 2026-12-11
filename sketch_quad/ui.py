# SPDX-License-Identifier: GPL-3.0-or-later
"""The drawing tool and its sidebar panel."""
import json

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import core

SNAP = 0.025  # metres: an end this near another end joins it
STEP = 0.004  # metres between drawn points
SNAP_PIXELS = 14  # as seen on screen, whatever the depth


def to_json(strokes):
    return json.dumps([[tuple(p) for p in s] for s in strokes])


def from_json(text):
    return [[Vector(p) for p in s] for s in json.loads(text)]


def rebuild(context, obj):
    """Makes obj's mesh again from its stored lines and the panel's numbers."""
    data = json.loads(obj["sketch_quad"])
    body = context.scene.objects.get(data["body"])
    if body is None:
        return False
    s = context.scene.sketch_quad
    tree = core.surface_tree(body, context.evaluated_depsgraph_get())
    old = obj.data
    mesh = core.make(tree, data["kind"], from_json(data["segments"]), from_json(data["rings"]),
                     s.quad / 100.0, s.offset / 1000.0, s.hug, core.units_per_metre(body), obj.name)
    for material in old.materials:
        mesh.materials.append(material)
    obj.matrix_world.identity()
    obj.data = mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)
    return True


class SKETCHQUAD_Settings(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name="Shape",
        items=[('PANEL', "Panel", "Draw an outline: a flat piece such as a front or a back"),
               ('TUBE', "Tube", "Draw two rings: a sleeve, a skirt, a trouser leg")])
    quad: bpy.props.FloatProperty(name="Quad size (cm)", default=2.0, min=0.4, max=10.0)
    offset: bpy.props.FloatProperty(name="Gap to body (mm)", default=8.0, min=0.0, max=60.0)
    hug: bpy.props.FloatProperty(name="Tube hugs the body", default=0.0, min=0.0, max=1.0)
    mirror: bpy.props.BoolProperty(name="Mirror (draw one half)", default=False)


class SKETCHQUAD_OT_draw(bpy.types.Operator):
    bl_idname = "sketch_quad.draw"
    bl_label = "Draw on Body"
    bl_description = "Draw lines on the active mesh and turn them into quads"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.area and context.area.type == 'VIEW_3D' and context.active_object \
            and context.active_object.type == 'MESH' and context.mode == 'OBJECT'

    def invoke(self, context, event):
        self.body = context.active_object
        self.unit = core.units_per_metre(self.body)
        self.kind = context.scene.sketch_quad.kind
        self.tree = core.surface_tree(self.body, context.evaluated_depsgraph_get())
        self.segments = []
        self.rings = []
        self.stroke = None
        # a first press beside the body (in the air) starts at the depth of the middle of the body
        self.depth = sum((self.body.matrix_world @ Vector(c) for c in self.body.bound_box), Vector()) / 8
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.paint, (), 'WINDOW', 'POST_VIEW')
        self.say(context)
        context.window_manager.modal_handler_add(self)
        context.window.cursor_modal_set('PAINT_BRUSH')
        return {'RUNNING_MODAL'}

    def say(self, context):
        if self.kind == 'TUBE':
            what = "Draw ring %d of 2 (turn the view between strokes)" % (len(self.rings) + 1)
        else:
            what = "Draw the outline: one stroke, or one per side"
        context.workspace.status_text_set(what + "   |   Enter: make   Backspace: undo stroke   Esc: cancel")
        context.area.header_text_set(what)

    def paint(self):
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 3.0)
        lines = [(s, (1.0, 0.55, 0.1, 1.0)) for s in self.segments]
        lines += [(r + [r[0]], (0.2, 0.8, 1.0, 1.0)) for r in self.rings]
        if self.stroke:
            lines.append((self.stroke, (1.0, 1.0, 0.2, 1.0)))
        for points, colour in lines:
            if len(points) > 1:
                shader.uniform_float("color", colour)
                batch_for_shader(shader, 'LINE_STRIP', {"pos": points}).draw(shader)

    def view_under(self, context, event):
        """The 3D view region under the mouse, or None over a panel."""
        window = None
        for region in context.area.regions:
            x = event.mouse_x - region.x
            y = event.mouse_y - region.y
            if 0 <= x < region.width and 0 <= y < region.height:
                if region.type != 'WINDOW':
                    return None
                window = (region, (x, y))
        return window

    def hit(self, context, event):
        under = self.view_under(context, event)
        if not under:
            return None
        region, mouse = under
        self.region = region
        rv3d = context.space_data.region_3d
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)
        # start in front of everything in an orthographic view too
        place, normal = self.tree.ray_cast(origin - direction * 100.0, direction)[:2]
        if place is not None:
            self.depth = place + normal * 0.002 * self.unit
            return self.depth.copy()
        # off the body (a hem in the air, the gap between the legs): stay at the depth of the last point on it
        return view3d_utils.region_2d_to_location_3d(region, rv3d, mouse, self.depth) if self.depth else None

    def ends(self):
        return [p for s in self.segments for p in (s[0], s[-1])]

    def meets(self, context, p, q):
        """Whether two points are the same place to the person drawing: close on the body or close on screen."""
        if (p - q).length < SNAP * self.unit:
            return True
        rv3d = context.space_data.region_3d
        a = view3d_utils.location_3d_to_region_2d(self.region, rv3d, p)
        b = view3d_utils.location_3d_to_region_2d(self.region, rv3d, q)
        return a is not None and b is not None and (a - b).length < SNAP_PIXELS

    def snapped(self, context, p, also=()):
        near = [e for e in self.ends() + list(also) if self.meets(context, p, e)]
        return min(near, key=lambda e: (e - p).length).copy() if near else p

    def finish_stroke(self, context):
        stroke, self.stroke = self.stroke, None
        if not stroke or len(stroke) < 3 or core.length(stroke) < 0.02 * self.unit:
            return
        # a stroke may close on its own start
        stroke[-1] = self.snapped(context, stroke[-1], [stroke[0]])
        self.segments.append(stroke)
        # closed when the last end comes back to the first
        closed = self.meets(context, self.segments[-1][-1], self.segments[0][0]) and core.length(
            [p for s in self.segments for p in s]) > 4 * SNAP * self.unit
        if closed:
            self.segments[-1][-1] = self.segments[0][0].copy()
        if closed and self.kind == 'TUBE':
            self.rings.append([p for s in self.segments for p in s])
            self.segments = []
            if len(self.rings) == 2:
                return self.build(context)
        elif closed:
            return self.build(context)

    def build(self, context):
        s = context.scene.sketch_quad
        if self.kind == 'TUBE':
            if len(self.rings) < 2:
                self.report({'WARNING'}, "A tube needs two closed rings")
                return None
        elif sum(core.length(x) for x in self.segments) < 0.05 * self.unit:
            self.report({'WARNING'}, "Draw an outline first")
            return None
        mesh = core.make(self.tree, self.kind, self.segments, self.rings,
                         s.quad / 100.0, s.offset / 1000.0, s.hug, self.unit)
        obj = bpy.data.objects.new("SketchQuad", mesh)
        context.collection.objects.link(obj)
        obj["sketch_quad"] = json.dumps({"body": self.body.name, "kind": self.kind,
                                       "segments": to_json(self.segments), "rings": to_json(self.rings)})
        if s.mirror:
            mirror = obj.modifiers.new("Mirror", 'MIRROR')
            mirror.use_clip = True
            mirror.merge_threshold = 0.01 * self.unit / self.body.scale.x
            mirror.mirror_object = self.body
        self.end(context)
        for other in context.selected_objects:
            other.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        obj.show_in_front = False
        obj.show_wire = True
        obj.show_all_edges = True
        self.report({'INFO'}, "%d quads" % len(mesh.polygons))
        return {'FINISHED'}

    def end(self, context):
        bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW')
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        context.area.header_text_set(None)
        context.area.tag_redraw()

    def modal(self, context, event):
        context.area.tag_redraw()
        if event.type == 'ESC' and event.value == 'PRESS':
            self.end(context)
            return {'CANCELLED'}
        if event.type in {'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            return self.build(context) or {'RUNNING_MODAL'}
        if event.type == 'BACK_SPACE' and event.value == 'PRESS':
            if self.segments:
                self.segments.pop()
            elif self.rings:
                self.rings.pop()
            self.say(context)
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                if not self.view_under(context, event):
                    return {'PASS_THROUGH'}
                p = self.hit(context, event)
                if p is not None:
                    self.stroke = [self.snapped(context, p)]
                return {'RUNNING_MODAL'}
            if event.value == 'RELEASE' and self.stroke:
                done = self.finish_stroke(context)
                if done:
                    return done
                self.say(context)
                return {'RUNNING_MODAL'}
        if event.type == 'MOUSEMOVE' and self.stroke is not None:
            p = self.hit(context, event)
            if p is not None and (p - self.stroke[-1]).length > STEP * self.unit:
                self.stroke.append(p)
            return {'RUNNING_MODAL'}
        # orbit, pan and zoom stay Blender's own
        if event.type in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM',
                          'NDOF_MOTION', 'MOUSEMOVE'} or event.type.startswith('NUMPAD'):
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


class SKETCHQUAD_PT_panel(bpy.types.Panel):
    bl_label = "SketchQuad"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SketchQuad"

    def draw(self, context):
        s = context.scene.sketch_quad
        layout = self.layout
        layout.prop(s, "kind", expand=True)
        layout.prop(s, "quad")
        layout.prop(s, "offset")
        if s.kind == 'TUBE':
            layout.prop(s, "hug")
        layout.prop(s, "mirror")
        row = layout.row()
        row.scale_y = 1.6
        row.operator("sketch_quad.draw", icon='GREASEPENCIL')
        layout.operator("sketch_quad.rebuild", icon='FILE_REFRESH')


ARABIC = {
    "SketchQuad": "ارسم الشبكة", "Shape": "الشكل", "Panel": "قطعة", "Tube": "أنبوب",
    "Quad size (cm)": "حجم المربع (سم)", "Gap to body (mm)": "البعد عن الجسم (ملم)",
    "Tube hugs the body": "التصاق الأنبوب بالجسم", "Mirror (draw one half)": "مرآة (ارسم نصف واحد)",
    "Draw on Body": "ارسم على الجسم", "Rebuild": "أعد البناء",
}

CLASSES = (SKETCHQUAD_Settings, SKETCHQUAD_OT_draw, SKETCHQUAD_OT_rebuild, SKETCHQUAD_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.sketch_quad = bpy.props.PointerProperty(type=SKETCHQUAD_Settings)
    table = {}
    for english, arabic in ARABIC.items():
        for context in ("*", "Operator"):
            table[(context, english)] = arabic
    bpy.app.translations.register(__package__, {"ar_EG": table, "ar": table})


def unregister():
    bpy.app.translations.unregister(__package__)
    del bpy.types.Scene.sketch_quad
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
