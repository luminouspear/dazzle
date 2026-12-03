# dazzle/scenes/legacy.py
# Migration shim: scenes not yet ported route through the legacy
# monolith shader. Legacy scenes use the OLD band system, so Q/W/E/R/T
# still select frequency bands for them until each is ported.
from .base import Scene

class LegacyScene(Scene):
    interactive = False          # uses the old band/option system

    def __init__(self, scene_id, display_name, default_params):
        super().__init__()
        self.scene_id = scene_id
        self.display_name = display_name
        self.default_params = default_params

    def program(self, ctx):
        if self._prog is None:
            from ..shaders import VERT_SRC, FRAG_SRC
            self._prog = ctx.program(vertex_shader=VERT_SRC,
                                     fragment_shader=FRAG_SRC)
        return self._prog