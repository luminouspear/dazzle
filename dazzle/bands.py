# dazzle/bands.py
# Global per-band visual parameters (amount/sens/freeze/speed/hue cycling).

from .constants import OPTIONS, N_GROUPS


class BandState:
    def __init__(self):
        self.amount = [1.0] * N_GROUPS
        self.sens = [1.0] * N_GROUPS
        self.freeze = [False] * N_GROUPS
        self.frozen = [0.0] * N_GROUPS
        self.speed = [1.0] * N_GROUPS
        self.hue = [0.0] * N_GROUPS
        self.hue_accum = [0.0] * N_GROUPS
        self.sel_band = 0
        self.sel_opt = 0

    def cycle_opt(self):
        self.sel_opt = (self.sel_opt + 1) % len(OPTIONS)

    def adjust(self, sign):
        b, o = self.sel_band, OPTIONS[self.sel_opt]
        if o == "AMOUNT":
            self.amount[b] = round(min(max(self.amount[b] + 0.1 * sign, 0.0), 2.0), 2)
        elif o == "SENSITIVITY":
            self.sens[b] = round(min(max(self.sens[b] + 0.1 * sign, 0.2), 6.0), 2)
        elif o == "FREEZE":
            self.freeze[b] = not self.freeze[b]
        elif o == "SPEED":
            self.speed[b] = round(min(max(self.speed[b] + 0.1 * sign, 0.1), 4.0), 2)
        elif o == "HUE":
            self.hue[b] = round((self.hue[b] + 0.05 * sign + 1.0) % 2.0 - 1.0, 2)

    def update(self, dt, raw_groups):
        vals = []
        was = getattr(self, "_was_frozen", [False] * N_GROUPS)
        for i in range(N_GROUPS):
            if self.freeze[i]:
                if not was[i]:
                    self.frozen[i] = raw_groups[i]
                vals.append(self.frozen[i] * self.sens[i])
            else:
                vals.append(raw_groups[i] * self.sens[i])
        self._was_frozen = list(self.freeze)
        for i in range(N_GROUPS):
            self.hue_accum[i] = (self.hue_accum[i] + 0.02 * self.speed[i] * dt) % 1.0
        return vals
