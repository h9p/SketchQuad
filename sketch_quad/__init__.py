# SPDX-License-Identifier: GPL-3.0-or-later
"""SketchQuad: draw on a body and get an editable quad mesh."""


def register():
    from . import ui
    ui.register()


def unregister():
    from . import ui
    ui.unregister()
