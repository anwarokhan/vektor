from .base import Rig, SIM_PORT
from .sfx4 import SFX4Rig
from .hexapod6 import Knauf6Rig

RIGS = {"sfx4": SFX4Rig, "knauf6": Knauf6Rig}


def make_rig(kind, settings):
    return RIGS.get(kind, SFX4Rig)(settings)
