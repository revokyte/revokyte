"""Which features are part of the software. The one place to decide it.

Compile time, ``CT_...``
    False: the feature is not in the software at all. The build (setup.py)
    writes the value of every flag into the code, so that Python drops what
    stands behind a False, and leaves out the files in ``FILES`` below.
Runtime, ``RT_...``
    False: the feature is in the software, but nobody gets to see it.

Always written as ``features.CT_NAME`` in the code, in an ``if`` around
everything the feature needs, imports included. Running from source behaves
like a build with the same values.
"""

# --- Compile time -----------------------------------------------------------

# Lights at both edges of the screen that show when traction control and
# stability management step in, with their switch in Setup.
CT_STATUS_LIGHTS = False

# The LED bar with the shift lights, with its switch in Setup.
CT_SHIFT_LIGHTS = True

# Forza Horizon 6 as a game, with the screen that shows the address to enter
# in the game. No other game needs that screen.
CT_FORZA = False

# --- Runtime ----------------------------------------------------------------

# The acceleration timer: "Testing & Validation" in Setup.
RT_ACCEL_TEST = False

# --- Files that only one compile time feature needs -------------------------

FILES = {
    "CT_STATUS_LIGHTS": ["ui/widgets/status_lights_widget.py"],
    "CT_SHIFT_LIGHTS": [
        "core/vehicle/car_profiler.py",
        "core/vehicle/ecu.py",
        "peripherals/ledbar.py",
        "peripherals/shift_light_pattern.py",
        "peripherals/shift_lights.py",
        "plugins/shift_lights.py",
    ],
    "CT_FORZA": [
        "states/listener_setup_state.py",
        "telemetry/fh6_direct.py",
        "ui/views/listener_setup_view.py",
    ],
}


def is_left_out(file: str) -> bool:
    """Whether ``file`` (as written in ``FILES``) belongs to a feature that is
    not in the software."""
    return any(
        file in files and not globals()[flag] for flag, files in FILES.items()
    )


def available() -> list[str]:
    """The features people can use, as ``["shift_lights", ...]``. An extension
    may tell others, so a name must keep its meaning once released."""
    return sorted(
        name[3:].lower()
        for name, value in globals().items()
        if name.startswith(("CT_", "RT_")) and value
    )
