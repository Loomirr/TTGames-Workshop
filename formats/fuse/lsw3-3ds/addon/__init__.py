"""Blender extension entry points; keep the parsers usable in ordinary Python."""


def register():
    from . import scene
    scene.register()


def unregister():
    from . import scene
    scene.unregister()
