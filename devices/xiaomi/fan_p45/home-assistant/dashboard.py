"""Group the fan's native and associated controls on one built-in HA dashboard."""

import time

import msgspec
from api import API, Entity


class Controls(msgspec.Struct):
    fan: Entity
    angle: Entity
    timer: Entity
    remaining: Entity
    indicator: Entity
    beeper: Entity
    child_lock: Entity

    def related(self) -> tuple[Entity, ...]:
        return (self.angle, self.timer, self.remaining, *self.switches())

    def switches(self) -> tuple[Entity, Entity, Entity]:
        return (self.indicator, self.beeper, self.child_lock)


class Dashboard(msgspec.Struct):
    url_path: str


def discover(api: API) -> Controls:
    until = time.monotonic() + 60
    while time.monotonic() < until:
        entities = [entity for entity in api.entities() if entity.platform == "mqtt"]
        fans = [entity for entity in entities if entity.entity_id.startswith("fan.")]
        if len(fans) == 1:
            fan = fans[0]
            prefix = fan.unique_id.removesuffix("_fan")
            related = {entity.unique_id: entity for entity in entities}
            angle = related.get(prefix + "_select_fan")
            timer = related.get(prefix + "_number_0_t")
            remaining = related.get(prefix + "_sensor_0_r")
            indicator = related.get(prefix + "_relay_9")
            beeper = related.get(prefix + "_relay_10")
            child_lock = related.get(prefix + "_relay_11")
            if angle and timer and remaining and indicator and beeper and child_lock:
                controls = Controls(fan, angle, timer, remaining, indicator, beeper, child_lock)
                if not fan.device_id or any(
                    entity.device_id != fan.device_id for entity in controls.related()
                ):
                    raise AssertionError("Fan controls belong to different devices")
                return controls
        time.sleep(0.2)
    raise TimeoutError("Home Assistant did not discover all fan controls")


def configuration(controls: Controls) -> dict[str, object]:
    return {
        "title": "Tower fan",
        "views": [
            {
                "title": "Fan",
                "path": "fan",
                "cards": [
                    {
                        "type": "vertical-stack",
                        "cards": [
                            {
                                "type": "tile",
                                "entity": controls.fan.entity_id,
                                "name": "Tower fan",
                                "features": [
                                    {"type": "fan-speed"},
                                    {"type": "fan-preset-modes"},
                                    {"type": "fan-oscillate"},
                                ],
                            },
                            {
                                "type": "entities",
                                "show_header_toggle": False,
                                "entities": [
                                    {"entity": controls.angle.entity_id, "name": "Swing angle"},
                                    {
                                        "entity": controls.timer.entity_id,
                                        "name": "Auto off · minutes (0 cancels)",
                                    },
                                    {
                                        "entity": controls.remaining.entity_id,
                                        "name": "Remaining",
                                    },
                                ],
                            },
                        ],
                    }
                ],
            }
        ],
    }


def install(api: API) -> Controls:
    controls = discover(api)
    dashboards = msgspec.json.decode(
        api.websocket({"type": "lovelace/dashboards/list"}), type=list[Dashboard]
    )
    path = "fan-control"
    if not any(dashboard.url_path == path for dashboard in dashboards):
        api.websocket(
            {
                "type": "lovelace/dashboards/create",
                "url_path": path,
                "title": "Tower fan",
                "icon": "mdi:fan",
                "show_in_sidebar": True,
                "require_admin": False,
            }
        )
    api.websocket(
        {"type": "lovelace/config/save", "url_path": path, "config": configuration(controls)}
    )
    return controls
