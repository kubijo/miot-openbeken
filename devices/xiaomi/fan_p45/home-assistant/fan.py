"""Run Home Assistant against the physical fan over the LAN, and record the fan's MQTT traffic.

Start with `up`: it prints the broker login to enter in the fan's MQTT settings, then waits for the fan.
`record` logs the fan's messages, and the commands Home Assistant sends it, into private/captures/.
"""

import http.client
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Annotated

import httpx
import msgspec
import paho.mqtt.client as mqtt
import tyro
from manage import (
    API,
    CONSOLE,
    HERE,
    ROOT,
    STATE,
    Session,
    compose,
    compose_args,
    compose_env,
    load,
    new_session,
    session_lock,
    stop,
)
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from rich.table import Table

DIRECTORY = STATE / "fan"
CAPTURES = ROOT / "private/captures"
# The broker container's port for the fan;
# the anonymous one stays 1883.
FAN_LISTENER = 1_884
DEFAULT_LAN_PORT = 1_883
# Their values stay in the log file, under private/.
MASKED = ("ssid", "pass")


class Settings(msgspec.Struct):
    fan_address: str
    lan_port: int
    user: str
    password: str


class FanInfo(msgspec.Struct):
    mqtthost: str
    mqtttopic: str


def fail(message: str, hint: str | None = None) -> SystemExit:
    CONSOLE.print(f"[red]✗[/red] {message}")
    if hint:
        CONSOLE.print(f"  {hint}")
    return SystemExit(1)


def ok(message: str) -> None:
    CONSOLE.print(f"[green]✓[/green] {message}")


def try_fan_info(address: str) -> FanInfo | str:
    """The fan's info, or why it could not be read."""
    try:
        with urllib.request.urlopen(f"http://{address}/api/info", timeout=5) as response:
            return msgspec.json.decode(response.read(), type=FanInfo)
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
        msgspec.DecodeError,
    ) as error:
        return str(error)


def fan_info(address: str) -> FanInfo:
    info = try_fan_info(address)
    if isinstance(info, str):
        raise fail(
            f"The fan does not answer at {address}: {info}",
            "Check it is powered and on Wi-Fi, or pass --fan-address.",
        )
    return info


def lan_address(fan_address: str) -> str:
    """The host address on the route to the fan; a UDP connect sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((fan_address, 9))
        return probe.getsockname()[0]


def port_free(port: int) -> bool:
    with socket.socket() as listener:
        try:
            listener.bind(("0.0.0.0", port))
        except OSError:
            return False
        return True


def fan_logged_in(session: Session, user: str) -> bool:
    """Whether anyone has logged in to the current broker container with the fan's login."""
    try:
        result = subprocess.run(
            compose_args(session, "logs", "--no-color", "broker"),
            env=os.environ | compose_env(session),
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return False
    return f"u'{user}')." in result.stdout


def write_private(path: Path, data: bytes) -> None:
    """Write a file that only its owner can read, from the moment it exists."""
    path.unlink(missing_ok=True)
    path.touch(mode=0o600)
    _ = path.write_bytes(data)


def broker_running(session: Session) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", session.mqtt_port), timeout=1):
            return True
    except OSError:
        return False


def check_docker() -> None:
    try:
        result = subprocess.run(
            ["docker", "--context", "default", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise fail(
            "Docker is not installed.", "Use the workspace shell, which provides its client."
        ) from None
    if result.returncode != 0:
        raise fail("Docker is not reachable.", result.stderr.strip() or None)


def firewall_hint(port: int) -> str | None:
    try:
        active = (
            subprocess.run(["systemctl", "is-active", "--quiet", "ufw"], check=False).returncode
            == 0
        )
    except FileNotFoundError:
        return None
    if not active:
        return None
    return (
        "ufw is active. Docker-published ports usually bypass it; if the fan never connects, run\n"
        f"  sudo ufw allow proto tcp to any port {port}"
    )


def prepare(session: Session, settings: Settings) -> None:
    """Write the broker's fan listener, its hashed login and the Compose override into the session."""
    broker = session.path / "broker"
    _ = (broker / "mosquitto.conf").write_text(
        "per_listener_settings true\n"
        "listener 1883\n"
        "allow_anonymous true\n"
        f"listener {FAN_LISTENER}\n"
        "allow_anonymous false\n"
        "password_file /mosquitto/data/passwords\n"
        "persistence true\n"
        "persistence_location /mosquitto/data/\n"
        "autosave_interval 1\n"
        "log_dest stdout\n"
        "connection_messages true\n"
    )
    override = {
        "services": {
            "broker": {
                "command": ["/usr/sbin/mosquitto", "-c", "/mosquitto/data/mosquitto.conf"],
                "ports": [f"{settings.lan_port}:{FAN_LISTENER}"],
            }
        }
    }
    # JSON is valid YAML.
    _ = (session.path / "compose.override.yaml").write_bytes(msgspec.json.encode(override))
    # Rebuilt on every start, so a regenerated login always lands.
    # The pinned broker image hashes it before the broker sees it; the host needs no Mosquitto tools.
    pending = broker / "passwords.new"
    try:
        write_private(pending, f"{settings.user}:{settings.password}\n".encode())
        compose(
            session,
            "run",
            "--rm",
            "--no-deps",
            "--entrypoint",
            "mosquitto_passwd",
            "broker",
            "-U",
            "/mosquitto/data/passwords.new",
            label="Hash the fan's broker login",
        )
        _ = pending.replace(broker / "passwords")
    finally:
        pending.unlink(missing_ok=True)


def open_session(ha_port: int, mqtt_port: int) -> Session:
    if (DIRECTORY / "session.json").is_file():
        return load(DIRECTORY)
    return new_session(DIRECTORY, ha_port, mqtt_port)


def saved_settings() -> Settings | None:
    path = DIRECTORY / "fan.json"
    return msgspec.json.decode(path.read_bytes(), type=Settings) if path.is_file() else None


def required_settings() -> Settings:
    settings = saved_settings()
    if settings is None:
        raise fail("The fan lab has no fan settings yet.", "Run `up` first.")
    return settings


def load_settings(fan_address: str | None, lan_port: int | None) -> Settings:
    """The saved settings with any given address or port applied, or new ones with a fresh login."""
    settings = saved_settings()
    if settings is None:
        if fan_address is None:
            raise fail(
                "No fan address is saved yet.", "Pass --fan-address with the fan's IP address."
            )
        settings = Settings(fan_address, DEFAULT_LAN_PORT, "fan", secrets.token_urlsafe(24))
    settings.fan_address = fan_address or settings.fan_address
    if lan_port is not None:
        settings.lan_port = lan_port
    return settings


def save_settings(settings: Settings) -> None:
    write_private(DIRECTORY / "fan.json", msgspec.json.encode(settings))


def login_table(settings: Settings, host: str) -> Table:
    table = Table("Fan MQTT setting", "Value", title="Enter these in the fan's MQTT config")
    table.add_row("Host", host)
    table.add_row("Port", str(settings.lan_port))
    table.add_row("User", settings.user)
    table.add_row("Password", settings.password)
    return table


def fan_entity(api: API) -> str | None:
    for entity in api.entities():
        if entity.platform == "mqtt" and entity.entity_id.startswith("fan."):
            return entity.entity_id
    return None


def up(
    fan_address: str | None = None,
    lan_port: int | None = None,
    ha_port: int = 18_124,
    mqtt_port: int = 11_884,
    wait: float = 600.0,
) -> None:
    """Start Home Assistant and a broker the fan logs in to, then wait for the fan.

    Args:
        fan_address: The fan's IP address; defaults to the saved one, and is required on the first run.
        lan_port: Broker port for the fan, published on the LAN; defaults to the saved one, else 1883.
        ha_port: Home Assistant port on 127.0.0.1, used when the session is first created.
        mqtt_port: Anonymous broker port on 127.0.0.1 for `record`, used when the session is first created.
        wait: Seconds to wait for the fan to appear in Home Assistant.
    """
    check_docker()
    with session_lock(DIRECTORY):
        saved = saved_settings()
        settings = load_settings(fan_address, lan_port)
        info = fan_info(settings.fan_address)
        ok(f"Fan answers at {settings.fan_address} (topic {info.mqtttopic})")
        session = open_session(ha_port, mqtt_port)
        running = broker_running(session)
        holds_port = running and saved is not None and saved.lan_port == settings.lan_port
        if not holds_port and not port_free(settings.lan_port):
            raise fail(
                f"Port {settings.lan_port} is in use on this host.", "Free it or pass --lan-port."
            )
        host = lan_address(settings.fan_address)
        api: API | None = None
        try:
            _ = (session.path / "ha/configuration.yaml").write_bytes(
                (HERE / "configuration.yaml").read_bytes()
            )
            prepare(session, settings)
            # A fresh broker container makes the fan log in again, and its log shows only that login.
            compose(
                session,
                "up",
                "--detach",
                "--force-recreate",
                "--no-deps",
                "broker",
                label="Start the fan's broker",
            )
            compose(session, "up", "--detach", label="Start Home Assistant")
            save_settings(settings)
            api = API(session.url, session.path)
            with CONSOLE.status("Configuring Home Assistant…"):
                api.wait_ready()
                api.authenticate()
                api.configure()
        except BaseException:
            if api is not None:
                api.close()
            if not running:
                stop(session)
            raise
        try:
            ok(
                f"Home Assistant at {session.url}; its login is in {session.path / 'credentials.json'}"
            )
            CONSOLE.print(login_table(settings, host))
            hint = firewall_hint(settings.lan_port)
            if hint:
                CONSOLE.print(hint)
            target = f"{host}:{settings.lan_port}"
            with CONSOLE.status("Waiting for the fan…") as progress:
                until = time.monotonic() + wait
                entity = None
                while time.monotonic() < until and entity is None:
                    current = try_fan_info(settings.fan_address)
                    if isinstance(current, str):
                        progress.update("The fan does not answer; waiting while it restarts")
                    elif current.mqtthost != target:
                        progress.update(
                            f"The fan still points at {current.mqtthost}; enter the settings above"
                        )
                    elif not fan_logged_in(session, settings.user):
                        progress.update("The fan points here; waiting for it to log in")
                    else:
                        progress.update("The fan is connected; waiting for its discovery")
                        try:
                            entity = fan_entity(api)
                        except (httpx.HTTPError, OSError, RuntimeError) as error:
                            progress.update(f"Home Assistant did not answer ({error}); retrying")
                    time.sleep(2)
            if entity is None:
                raise fail(
                    f"The fan did not appear within {wait:.0f} s. The lab keeps running.",
                    "Check the fan's MQTT settings and the firewall hint, then run `status`.",
                )
            ok(f"The fan is in Home Assistant as {entity}")
            from dashboard import install

            try:
                _ = install(api)
                ok(f"Dashboard at {session.url}/fan-control/fan")
            except (TimeoutError, AssertionError) as error:
                CONSOLE.print(f"[yellow]{error}; the dashboard was not installed.[/yellow]")
        finally:
            api.close()
    CONSOLE.print("Stop it with `down`; the login and Home Assistant setup are kept.")


def down() -> None:
    """Stop the lab, keeping its login and Home Assistant configuration."""
    with session_lock(DIRECTORY):
        if not (DIRECTORY / "session.json").is_file():
            CONSOLE.print("The fan lab has not been started.")
            return
        stop(load(DIRECTORY))
    ok("Stopped. Point the fan back at your own broker if it should rejoin your Home Assistant.")


def status(*, login: bool = False) -> None:
    """Show whether the broker, Home Assistant and the fan are connected.

    Args:
        login: Also print the fan's broker login.
    """
    if not (DIRECTORY / "session.json").is_file():
        raise fail("The fan lab has not been started.", "Run `up` first.")
    session = load(DIRECTORY)
    settings = required_settings()
    try:
        host = lan_address(settings.fan_address)
    except OSError as error:
        host = f"no route ({error})"
    table = Table("Component", "Status")
    table.add_row(
        "Broker", "[green]running[/green]" if broker_running(session) else "[red]stopped[/red]"
    )
    info = try_fan_info(settings.fan_address)
    target = f"{host}:{settings.lan_port}"
    if isinstance(info, str):
        table.add_row("Fan's broker", f"[red]fan does not answer[/red] ({info})")
    else:
        table.add_row(
            "Fan's broker",
            f"[green]{info.mqtthost}[/green]"
            if info.mqtthost == target
            else f"[yellow]{info.mqtthost}[/yellow] (not {target})",
        )
    api = API(session.url, session.path)
    try:
        api.authenticate()
        entity = fan_entity(api)
        table.add_row("Home Assistant", session.url)
        table.add_row(
            "Fan entity",
            f"{entity}: {api.state(entity).state}" if entity else "[yellow]not discovered[/yellow]",
        )
    except (httpx.HTTPError, OSError, RuntimeError) as error:
        table.add_row("Home Assistant", f"[red]unreachable[/red] ({error})")
    finally:
        api.close()
    CONSOLE.print(table)
    if login:
        CONSOLE.print(login_table(settings, host))


def record(
    label: Annotated[str, tyro.conf.Positional],
    seconds: float = 60.0,
    topic: Annotated[tuple[str, ...], tyro.conf.UseAppendAction] = (),
) -> None:
    """Log every message on the fan's topics, and Home Assistant's commands to it, with times since the start.

    Wi-Fi name and password values are masked on screen but kept in the log.

    Args:
        label: What was done to the fan; names the capture directory.
        seconds: Recording length.
        topic: Extra subscriptions besides <topic>/# and cmnd/<topic>/#; repeatable.
    """
    if not re.fullmatch(r"[A-Za-z0-9._-]+", label):
        raise fail(
            f"Invalid label {label!r}.", "Use letters, digits, dots, dashes and underscores."
        )
    if not (DIRECTORY / "session.json").is_file():
        raise fail("The fan lab has not been started.", "Run `up` first.")
    session = load(DIRECTORY)
    if not broker_running(session):
        raise fail("The fan lab's broker is not running.", "Run `up` first.")
    info = fan_info(required_settings().fan_address)
    subscriptions = [f"{info.mqtttopic}/#", f"cmnd/{info.mqtttopic}/#", *topic]
    directory = CAPTURES / f"{datetime.now():%Y%m%d-%H%M%S}-{label}"
    try:
        directory.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise fail(f"{directory} already exists.", "Wait a second or use another label.") from None
    started = time.monotonic()
    connected = threading.Event()
    lock = threading.Lock()
    counts = {"messages": 0, "disconnects": 0}
    output = (directory / "mqtt.log").open("w")

    def write(text: str, shown: str) -> None:
        stamp = f"{time.monotonic() - started:9.3f}  {datetime.now():%H:%M:%S}  "
        with lock:
            _ = output.write(stamp + text + "\n")
            output.flush()
        CONSOLE.print(stamp + shown, soft_wrap=True, highlight=False, markup=False)

    def on_connect(
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            write(f"connect refused: {reason}", f"connect refused: {reason}")
            return
        write("connected", "connected")
        for subscription in subscriptions:
            _ = client.subscribe(subscription)
        connected.set()

    def on_disconnect(
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            counts["disconnects"] += 1
        write(f"disconnected: {reason}", f"disconnected: {reason}")

    def on_message(_client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage) -> None:
        counts["messages"] += 1
        flag = " (retained)" if message.retain else ""
        payload = message.payload.decode(errors="backslashreplace")
        masked = any(word in message.topic.lower() for word in MASKED)
        write(
            f"{message.topic}{flag}  {payload}",
            f"{message.topic}{flag}  {'[masked]' if masked else payload}",
        )

    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=f"xiaomi-fans-record-{os.getpid()}")
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.connect_async("127.0.0.1", session.mqtt_port)
    client.loop_start()
    try:
        if not connected.wait(15):
            raise fail(f"No connection to the lab broker on 127.0.0.1:{session.mqtt_port}.")
        time.sleep(max(0.0, seconds - (time.monotonic() - started)))
    finally:
        _ = client.disconnect()
        client.loop_stop()
        output.close()
    CONSOLE.print(
        f"\n{counts['messages']} messages, {counts['disconnects']} connection drops; saved {directory}",
        soft_wrap=True,
    )


if __name__ == "__main__":
    tyro.extras.subcommand_cli_from_dict(
        {"up": up, "down": down, "status": status, "record": record},
        description=__doc__,
    )
