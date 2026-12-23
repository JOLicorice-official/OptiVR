from dataclasses import dataclass, field

from aethervr.pose import Position, Orientation


@dataclass
class HeadsetState:
    position: Position = field(default_factory=lambda: Position(0.0, 0.0, 0.0))
    pitch: float = 0.0
    yaw: float = 0.0


@dataclass
class ControllerState:
    position: Position = field(default_factory=lambda: Position(0.0, 0.0, 0.0))
    orientation: Orientation = field(default_factory=lambda: Orientation(0.0, 0.0, 0.0, 1.0))
    timestamp: int = 0


@dataclass
class InputState:
    headset_state: HeadsetState = field(default_factory=lambda: HeadsetState())
    left_controller_state: ControllerState = field(default_factory=lambda: ControllerState())
    right_controller_state: ControllerState = field(default_factory=lambda: ControllerState())
