# SketchQuad

**Draw on a character, get an editable all-quad mesh.** A free, open-source Blender add-on.

![SketchQuad: panels and a tube made on a mannequin](images/example.png)

## Install

1. Download `sketch_quad-0.1.0.zip` from [Releases](../../releases/latest).
2. Drag the file onto a Blender window (Blender 4.2 or newer).
3. In the 3D view press **N** and open the **SketchQuad** tab.

## Use

1. Select the body and press **Draw on Body**.
2. **Panel** (a front, a back, a patch): draw the outline with the left mouse button, in one stroke or one stroke
   per side. Four strokes give the cleanest grid. You can turn the view between strokes.
3. **Tube** (a sleeve, a skirt, a trouser leg): draw one closed ring, then a second one.
4. The mesh is made when the outline closes, or with **Enter**. **Backspace** removes the last stroke,
   **Esc** cancels.
5. Change **Quad size** or **Gap to body** and press **Rebuild** (this replaces hand edits). Edit the result with
   **Tab** like any mesh.

## Status

Version 0.1 is an early release. It is tested with simulated mouse input on Blender 5.2; the 4.2 minimum has not
been tested. Known limits: one patch per outline, no holes, no inner flow lines, and a very concave outline folds
over. Reports and pull requests are welcome.

SketchQuad is an independent project. It is not a remesher for existing models and is not related to any
commercial product.

## بالعربي

إضافة مجانية ومفتوحة المصدر لبلندر: **ترسم على الشخصية وتطلع شبكة مربعات قابلة للتعديل**.

1. نزّل ملف `sketch_quad-0.1.0.zip` من [Releases](../../releases/latest) واسحبه على نافذة بلندر.
2. اضغط **N** وافتح تبويب **SketchQuad**.
3. حدد الجسم واضغط **ارسم على الجسم**. **قطعة**: ارسم الحدود بخط واحد أو خط لكل ضلع. **أنبوب** (كم، تنورة):
   ارسم حلقتين مغلقتين.
4. **Enter** للبناء، **Backspace** لمسح آخر خط، **Esc** للإلغاء.

هذه نسخة أولى، وملاحظاتكم مرحب بها.

## Test

```
blender --factory-startup --enable-event-simulate -p 0 0 1400 900 --python tests/run_test.py -- out
```

## License

[GPL-3.0-or-later](LICENSE)
