"""Typed clients for a disposable Home Assistant instance."""

import time
from pathlib import Path

import httpx
import msgspec
from common import write_json
from websockets.sync.client import connect


class Tokens(msgspec.Struct):
    access_token: str
    refresh_token: str = ""


class Credentials(msgspec.Struct):
    username: str
    password: str
    refresh_token: str


class Authorization(msgspec.Struct):
    auth_code: str


class OnboardingStep(msgspec.Struct):
    step: str
    done: bool


class Flow(msgspec.Struct):
    type: str
    flow_id: str = ""
    step_id: str = ""
    errors: dict[str, str] = msgspec.field(default_factory=dict)
    data_schema: list[msgspec.Raw] = msgspec.field(default_factory=list)
    reason: str = ""


class State(msgspec.Struct):
    entity_id: str
    state: str
    attributes: dict[str, msgspec.Raw]

    def attribute[T](self, name: str, kind: type[T]) -> T:
        return msgspec.json.decode(self.attributes[name], type=kind)


class Entity(msgspec.Struct):
    entity_id: str
    unique_id: str
    device_id: str | None
    platform: str
    entity_category: str | None = None


class WebsocketError(msgspec.Struct):
    code: str
    message: str


class Envelope(msgspec.Struct):
    type: str
    id: int = 0
    success: bool = False
    result: msgspec.Raw = msgspec.Raw(b"null")
    error: WebsocketError | None = None


class APIError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status: int = status


class API:
    def __init__(self, url: str, directory: Path) -> None:
        self.url: str = url.rstrip("/")
        self.directory: Path = directory
        self.http: httpx.Client = httpx.Client(base_url=self.url, timeout=15, trust_env=False)
        self.token: str = ""

    def close(self) -> None:
        self.http.close()

    def request(self, method: str, path: str, value: object | None = None) -> bytes:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        response = self.http.request(
            method,
            path,
            headers=headers,
            content=msgspec.json.encode(value) if value is not None else None,
        )
        if response.is_error:
            raise APIError(
                response.status_code,
                f"HA {method} {path}: {response.status_code} {response.text[:1000]}",
            )
        return response.content

    def wait_ready(self, timeout: float = 180) -> None:
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            try:
                response = self.http.get("/api/onboarding")
                if response.status_code in (200, 401, 404):
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.5)
        raise TimeoutError("Home Assistant did not become ready; see service logs")

    def authenticate(self) -> None:
        path = self.directory / "credentials.json"
        if path.exists():
            credentials = msgspec.json.decode(path.read_bytes(), type=Credentials)
            response = self.http.post(
                "/auth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": credentials.refresh_token,
                    "client_id": self.url + "/",
                },
            )
            response.raise_for_status()
            self.token = msgspec.json.decode(response.content, type=Tokens).access_token
            return
        username, password = "admin", "admin"
        data = self.request(
            "POST",
            "/api/onboarding/users",
            {
                "name": "Lab operator",
                "username": username,
                "password": password,
                "client_id": self.url + "/",
                "language": "en",
            },
        )
        authorization = msgspec.json.decode(data, type=Authorization)
        response = self.http.post(
            "/auth/token",
            data={
                "grant_type": "authorization_code",
                "code": authorization.auth_code,
                "client_id": self.url + "/",
            },
        )
        response.raise_for_status()
        tokens = msgspec.json.decode(response.content, type=Tokens)
        self.token = tokens.access_token
        write_json(path, Credentials(username, password, tokens.refresh_token))
        path.chmod(0o600)

    def configure(self) -> None:
        try:
            steps = msgspec.json.decode(
                self.request("GET", "/api/onboarding"), type=list[OnboardingStep]
            )
        except APIError as error:
            if error.status != 404:
                raise
            steps = []
        for step in steps:
            if step.done or step.step == "user":
                continue
            value: object = {}
            if step.step == "integration":
                value = {"client_id": self.url + "/", "redirect_uri": self.url + "/"}
            self.request("POST", "/api/onboarding/" + step.step, value)
        flow = msgspec.json.decode(
            self.request(
                "POST",
                "/api/config/config_entries/flow",
                {
                    "handler": "mqtt",
                    "show_advanced_options": False,
                },
            ),
            type=Flow,
        )
        write_json(self.directory / "mqtt-flow.json", flow)
        if flow.type == "abort":
            if flow.reason == "single_instance_allowed":
                return
            raise RuntimeError(f"MQTT setup aborted: {flow.reason}")
        data = self.request(
            "POST",
            "/api/config/config_entries/flow/" + flow.flow_id,
            {
                "broker": "broker",
                "port": 1883,
                "protocol": "5",
                "other_settings": {
                    "set_client_cert": False,
                    "set_ca_cert": "off",
                    "transport": "tcp",
                },
            },
        )
        result = msgspec.json.decode(data, type=Flow)
        if result.type != "create_entry":
            raise RuntimeError(f"MQTT configuration failed at {result.step_id}: {result.errors}")

    def websocket(self, command: dict[str, object]) -> msgspec.Raw:
        with connect(
            self.url.replace("http://", "ws://") + "/api/websocket", open_timeout=10, proxy=None
        ) as ws:
            hello = msgspec.json.decode(ws.recv(timeout=10), type=Envelope)
            if hello.type != "auth_required":
                raise RuntimeError("Unexpected HA websocket handshake")
            ws.send(msgspec.json.encode({"type": "auth", "access_token": self.token}).decode())
            authenticated = msgspec.json.decode(ws.recv(timeout=10), type=Envelope)
            if authenticated.type != "auth_ok":
                raise RuntimeError("HA websocket authentication failed")
            ws.send(msgspec.json.encode(command | {"id": 1}).decode())
            result = msgspec.json.decode(ws.recv(timeout=10), type=Envelope)
            if not result.success or result.id != 1:
                raise RuntimeError(
                    f"HA websocket request failed: {command['type']}: {result.error}"
                )
            return result.result

    def entities(self) -> list[Entity]:
        return msgspec.json.decode(
            self.websocket({"type": "config/entity_registry/list"}), type=list[Entity]
        )

    def state(self, entity_id: str) -> State:
        return msgspec.json.decode(self.request("GET", "/api/states/" + entity_id), type=State)

    def service(
        self, domain: str, service: str, entity_id: str, **values: str | int | bool
    ) -> None:
        self.request(
            "POST", f"/api/services/{domain}/{service}", {"entity_id": entity_id, **values}
        )
