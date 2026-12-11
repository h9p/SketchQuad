# SketchQuad

**Draw on a character, get an editable all-quad mesh.** A free, open-source Blender add-on.

![SketchQuad: panels and a tube made on a mannequin](images/example.png)

## Install

1. Download `sketch_quad-0.6.0.zip` from [Releases](../../releases/latest).
2. Drag the file onto a Blender window (Blender 4.2 or newer).
3. In the 3D view press **N** and open the **SketchQuad** tab.

## Use

1. Select the body and press **Draw on Body**.
2. **Panel** (a front, a back, a patch): click points around the outline and click the first one to close it.
   **Tube** (a sleeve, a skirt, a trouser leg): do this for two rings. You can turn the view between clicks.
3. Shape the curve; the mesh follows:

   | Action | Does |
   | --- | --- |
   | Drag a point | moves it |
   | Click on the line | adds a point there |
   | Right-click a point | corner (orange) or smooth (white) |
   | Ctrl+click or X on a point | deletes it |
   | Ctrl+Z / Backspace | undo / remove the last point |
   | Enter / Esc | finish / cancel |

4. Select a layer and press **Continue Drawing** (or the pencil in its row): drag points, add and delete them, or click away from the outline to draw it out to there. **Quad size** and **Gap to body** change it any time with **Rebuild**.
   Both replace hand edits. Edit the result with **Tab** like any mesh.

## Layers and cloth

- Each drawing is a **layer** that stays on the body (**Gap to body**, 0.1 cm by default, adjustable per layer).
- **Combine Layers** joins the visible layers into one garment and sews open edges that are near each other. The
  layers are kept, hidden.
- **Simulate** drapes the garment with Blender's cloth physics; **Keep Shape** makes the result the mesh and
  **Reset** goes back. It is Blender's cloth solver, not a pattern-based simulator like Marvelous Designer. A skirt
  or sleeve works better drawn as a Tube than as two panels.

The body is treated as solid: a layer, the combined garment and the kept shape are pushed out until no part of
the body comes through, also after hand edits (as soon as you leave Edit Mode). While a simulation is playing only
the vertices are held outside; **Keep Shape** settles the rest.

**Smooth Surface** evens out the quads and removes bumps while keeping the body outside; press it again for more.

## Status

Version 0.5 is an early release. It is tested with simulated mouse input on Blender 5.2; the 4.2 minimum has not
been tested. Known limits: one patch per outline, no holes, no inner flow lines, and a very concave outline folds
over. Reports and pull requests are welcome.

SketchQuad is an independent project. It is not a remesher for existing models and is not related to any
commercial product.

## بالعربي

إضافة مجانية ومفتوحة المصدر لبلندر: **ترسم على الشخصية وتطلع شبكة مربعات قابلة للتعديل**.

1. نزّل ملف `sketch_quad-0.6.0.zip` من [Releases](../../releases/latest) واسحبه على نافذة بلندر.
2. اضغط **N** وافتح تبويب **SketchQuad**.
3. حدد الجسم واضغط **ارسم على الجسم**، وانقر نقاط حول الحدود وانقر النقطة الأولى لإغلاقها (الأنبوب: حلقتين).
4. اسحب النقطة لتحريكها، وانقر على الخط لإضافة نقطة، وزر الفأرة الأيمن يحوّلها بين زاوية وانحناء،
   و Ctrl+نقرة تمسحها. **Enter** للإنهاء، ولإكمال طبقة جاهزة حددها واضغط **كمّل الرسم** (أو القلم بسطرها): اسحب النقاط وأضف وامسح، أو انقر برّه الحدود حتى تمتد إلى هناك.

5. كل رسمة **طبقة** ملتصقة بالجسم (البعد 0.1 سم وقابل للتغيير). **ادمج الطبقات** يوحّدها ويخيّط الحواف
   القريبة، و**حاكي القماش** يسدلها على الجسم، و**ثبّت الشكل** يحفظ النتيجة.

هذه نسخة أولى، وملاحظاتكم مرحب بها.

## Test

```
blender --factory-startup --enable-event-simulate -p 0 0 1400 900 --python tests/run_test.py -- out
```

## License

[GPL-3.0-or-later](LICENSE)
