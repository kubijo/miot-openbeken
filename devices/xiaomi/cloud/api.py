"""Xiaomi account login and read-only firmware metadata access.

Login, email verification and request signing follow PiotrMachowski/Xiaomi-cloud-tokens-extractor.
"""

import base64
import gzip
import hashlib
import os
import secrets
import sys
import time
from email.message import Message
from getpass import getpass
from http.client import HTTPResponse
from http.cookiejar import Cookie, MozillaCookieJar
from pathlib import Path
from typing import IO, cast, override
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

import msgspec
from Cryptodome.Cipher import ARC4
from rich.console import Console
from tyro.extras import subcommand_cli_from_dict

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from devices.xiaomi.cloud.models import PRIVATE, metadata

CONSOLE = Console()
CODE_ATTEMPTS = 3


def new_agent() -> str:
    """An app User-Agent with a device ID unique to this login."""
    device = secrets.token_hex(8).upper()
    return f"Android-7.1.1-1.0.0-ONEPLUS A3010-136-{device} APP/com.xiaomi.mihome APPV/11.8.706"


class LoginReply(msgspec.Struct, kw_only=True):
    code: int = 0
    sign: str = msgspec.field(name="_sign", default="")
    ssecurity: str | None = None
    user_id: str | int | None = msgspec.field(name="userId", default=None)
    location: str | None = None
    captcha_url: str | None = msgspec.field(name="captchaUrl", default=None)
    notification_url: str | None = msgspec.field(name="notificationUrl", default=None)
    description: str | None = None


class Session(msgspec.Struct):
    user_id: str
    service_token: str
    ssecurity: str
    agent: str
    created: float


class NoRedirect(HTTPRedirectHandler):
    @override
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: Message, newurl: str
    ) -> None:
        return None


class VerificationHop(msgspec.Struct):
    url: str
    headers: dict[str, str]
    body: str


class CloudResponse(msgspec.Struct):
    code: int
    message: str = ""
    result: msgspec.Raw = msgspec.Raw(b"null")


class FirmwareInfo(msgspec.Struct, kw_only=True):
    version: str = ""
    url: str = ""
    md5: str = ""
    safe_url: str = ""
    mcu_version: str = ""
    mcu_safe_url: str = ""
    mcu_md5: str = ""


def signature(endpoint: str, fields: dict[str, str], signed_nonce: str) -> str:
    parts = ["POST", endpoint, *(f"{key}={fields[key]}" for key in sorted(fields)), signed_nonce]
    digest = hashlib.sha1("&".join(parts).encode(), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode()


def encrypt(key: bytes, payload: bytes) -> bytes:
    return ARC4.new(key, drop=1024).encrypt(payload)


def timezone_cookie(now: time.struct_time) -> str:
    """The app's time zone cookie fields, taken from this host's clock."""
    hours, minutes = divmod(abs(now.tm_gmtoff) // 60, 60)
    sign = "%2B" if now.tm_gmtoff >= 0 else "-"
    daylight = now.tm_isdst > 0
    return (
        f"timezone=GMT{sign}{hours:02}%3A{minutes:02}; "
        f"is_daylight={int(daylight)}; dst_offset={3_600_000 if daylight else 0}"
    )


def lookup(region: str = "de", model: str = "xiaomi.fan.p45") -> None:
    """Query model-based firmware metadata using the saved session."""
    if region not in ("cn", "de", "us", "sg", "ru", "in", "i2"):
        raise ValueError("Unknown Xiaomi cloud region")
    saved = metadata(model, region)
    session = msgspec.json.decode((PRIVATE / "session.json").read_bytes(), type=Session)
    host = "api.mijia.tech" if region == "cn" else f"{region}.api.io.mi.com"
    endpoint = "/home/latest_version"
    nonce = secrets.token_bytes(8) + int(time.time() / 60).to_bytes(4, "big")
    key = hashlib.sha256(base64.b64decode(session.ssecurity, validate=True) + nonce).digest()
    signed_nonce = base64.b64encode(key).decode()
    fields = {"data": msgspec.json.encode({"model": model}).decode()}
    fields["rc4_hash__"] = signature(endpoint, fields, signed_nonce)
    fields = {
        name: base64.b64encode(encrypt(key, value.encode())).decode()
        for name, value in fields.items()
    }
    fields["signature"] = signature(endpoint, fields, signed_nonce)
    fields["ssecurity"] = session.ssecurity
    fields["_nonce"] = base64.b64encode(nonce).decode()
    headers = {
        "User-Agent": session.agent,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept-Encoding": "identity",
        "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
        "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
        "Cookie": f"userId={session.user_id}; serviceToken={session.service_token}; "
        f"yetAnotherServiceToken={session.service_token}; locale=en_GB; "
        f"{timezone_cookie(time.localtime())}; channel=MI_APP_STORE",
    }
    request = Request(f"https://{host}/app{endpoint}", urlencode(fields).encode(), headers)
    with cast(HTTPResponse, build_opener().open(request, timeout=30)) as response:
        body = response.read(4 * 1024 * 1024)
        if not body.startswith(b"{"):
            body = encrypt(key, base64.b64decode(body, validate=True))
        if response.headers.get("MIOT-CONTENT-ENCODING") == "GZIP":
            body = gzip.decompress(body)
    envelope = msgspec.json.decode(body, type=CloudResponse)
    write_private(saved, envelope)
    if envelope.code != 0 or bytes(envelope.result) == b"null":
        CONSOLE.print(f"{region}: metadata code {envelope.code}; {envelope.message}", markup=False)
        return
    info = msgspec.json.decode(envelope.result, type=FirmwareInfo)
    CONSOLE.print(
        f"{region}: module={info.version or '(none)'}, MCU={info.mcu_version or '(none)'}, MCU image available={bool(info.mcu_safe_url and info.mcu_md5)}",
        markup=False,
    )
    if info.safe_url or info.url or info.mcu_safe_url:
        CONSOLE.print(f"Metadata saved privately: {saved}", style="dim")


def write_private(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        os.fchmod(output.fileno(), 0o600)
        _ = output.write(msgspec.json.format(msgspec.json.encode(value), indent=2) + b"\n")


def official_url(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not any(
        host == domain or host.endswith("." + domain)
        for domain in ("xiaomi.com", "mi.com", "mijia.tech")
    ):
        raise ValueError("Login returned a URL outside Xiaomi's HTTPS services")
    return url


def begin_verification(agent: str) -> None:
    """Continue the pending login challenge and request one verification email."""
    reply = msgspec.json.decode((PRIVATE / "login-result.json").read_bytes(), type=LoginReply)
    if not reply.notification_url:
        raise ValueError("No pending Xiaomi account verification")
    parameters = parse_qs(urlsplit(reply.notification_url).query)
    contexts = parameters.get("context", [])
    if len(contexts) != 1:
        raise ValueError("Verification URL has no unambiguous context")
    cookies = MozillaCookieJar(str(PRIVATE / "cookies.txt"))
    if (PRIVATE / "cookies.txt").is_file():
        cookies.load(ignore_discard=True, ignore_expires=True)
    opener = build_opener(HTTPCookieProcessor(cookies))

    def request(url: str, fields: dict[str, str] | None = None) -> bytes:
        headers = {"User-Agent": agent, "Content-Type": "application/x-www-form-urlencoded"}
        body = urlencode(fields).encode() if fields is not None else None
        with cast(
            HTTPResponse, opener.open(Request(official_url(url), body, headers), timeout=30)
        ) as response:
            return response.read(1024 * 1024).removeprefix(b"&&&START&&&")

    _ = request(reply.notification_url)
    query = {"sid": "xiaomiio", "context": contexts[0], "_locale": "en_US"}
    _ = request("https://account.xiaomi.com/identity/list?" + urlencode(query))
    query.update({"mask": "0", "_dc": str(int(time.time() * 1000))})
    response = msgspec.json.decode(
        request(
            "https://account.xiaomi.com/identity/auth/sendEmailTicket?" + urlencode(query),
            {
                "retry": "0",
                "icode": "",
                "_json": "true",
                "ick": next((cookie.value or "" for cookie in cookies if cookie.name == "ick"), ""),
            },
        ),
        type=LoginReply,
    )
    cookies.save(ignore_discard=True, ignore_expires=True)
    write_private(PRIVATE / "email-result.json", response)
    if response.code != 0:
        raise RuntimeError(
            f"Verification email not sent: code {response.code}; "
            + (response.description or "no description")
        )
    CONSOLE.print("Verification email sent.")


def finish_verification(agent: str) -> None:
    """Submit the email code, allowing retries, and finish the login redirect chain."""
    reply = msgspec.json.decode((PRIVATE / "login-result.json").read_bytes(), type=LoginReply)
    if not reply.notification_url:
        raise ValueError("No pending Xiaomi verification")
    context = parse_qs(urlsplit(reply.notification_url).query)["context"][0]
    cookies = MozillaCookieJar(str(PRIVATE / "cookies.txt"))
    cookies.load(ignore_discard=True, ignore_expires=True)
    opener = build_opener(HTTPCookieProcessor(cookies), NoRedirect())

    def request(url: str, fields: dict[str, str] | None = None) -> tuple[bytes, Message]:
        headers = {"User-Agent": agent, "Content-Type": "application/x-www-form-urlencoded"}
        body = urlencode(fields).encode() if fields is not None else None
        try:
            with cast(
                HTTPResponse, opener.open(Request(official_url(url), body, headers), timeout=30)
            ) as response:
                return response.read(1024 * 1024), response.headers
        except HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308):
                raise
            with error:
                return error.read(1024 * 1024), error.headers

    query = {
        "_flag": "8",
        "_json": "true",
        "sid": "xiaomiio",
        "context": context,
        "mask": "0",
        "_locale": "en_US",
    }
    location: str | None = None
    for _ in range(CODE_ATTEMPTS):
        code = getpass("Email verification code: ")
        body, headers = request(
            "https://account.xiaomi.com/identity/auth/verifyEmail?" + urlencode(query),
            {
                "_flag": "8",
                "ticket": code,
                "trust": "false",
                "_json": "true",
                "ick": next((cookie.value or "" for cookie in cookies if cookie.name == "ick"), ""),
            },
        )
        del code
        write_private(
            PRIVATE / "verify-email.json",
            VerificationHop("verifyEmail", dict(headers.items()), body.decode(errors="replace")),
        )
        cookies.save(ignore_discard=True, ignore_expires=True)
        location = headers.get("Location")
        try:
            result = msgspec.json.decode(body.removeprefix(b"&&&START&&&"), type=LoginReply)
        except msgspec.DecodeError:
            break
        if result.code == 0:
            location = result.location or location
            break
        CONSOLE.print(
            f"Verification rejected: code {result.code}; {result.description}",
            style="red",
            markup=False,
        )
    else:
        raise RuntimeError(f"Verification rejected {CODE_ATTEMPTS} times; log in again")
    if not location:
        location = "https://account.xiaomi.com/identity/result/check?" + urlencode(
            {"sid": "xiaomiio", "context": context, "_locale": "en_US"}
        )
    security = reply.ssecurity
    for index in range(8):
        body, headers = request(location)
        write_private(
            PRIVATE / f"verification-hop-{index}.json",
            VerificationHop(location, dict(headers.items()), body.decode(errors="replace")),
        )
        cookies.save(ignore_discard=True, ignore_expires=True)
        extension = headers.get("extension-pragma")
        if extension:
            security = msgspec.json.decode(extension, type=LoginReply).ssecurity or security
        redirect = headers.get("Location")
        if not redirect:
            break
        location = urljoin(location, redirect)
    token = next((cookie.value for cookie in cookies if cookie.name == "serviceToken"), None)
    user = next((cookie.value for cookie in cookies if cookie.name == "userId"), None)
    if not security or not token or not user:
        raise RuntimeError(
            "Verification completed without all cloud session fields; private hop evidence saved"
        )
    write_private(PRIVATE / "session.json", Session(user, token, security, agent, time.time()))
    CONSOLE.print("Xiaomi verification and login succeeded; session saved locally.", style="green")


def login() -> None:
    """Log in once with hidden terminal prompts and save a local cloud session."""
    username = getpass("Xiaomi account: ")
    password = getpass("Password: ")
    cookies = MozillaCookieJar(str(PRIVATE / "cookies.txt"))
    agent = new_agent()
    device = secrets.token_hex(6)
    for domain in (".xiaomi.com", ".mi.com"):
        for name, value in (("sdkVersion", "accountsdk-18.8.15"), ("deviceId", device)):
            cookies.set_cookie(
                Cookie(
                    version=0,
                    name=name,
                    value=value,
                    port=None,
                    port_specified=False,
                    domain=domain,
                    domain_specified=True,
                    domain_initial_dot=True,
                    path="/",
                    path_specified=True,
                    secure=True,
                    expires=None,
                    discard=True,
                    comment=None,
                    comment_url=None,
                    rest={},
                )
            )
    opener = build_opener(HTTPCookieProcessor(cookies))

    def request(url: str, fields: dict[str, str] | None = None) -> bytes:
        headers = {"User-Agent": agent, "Content-Type": "application/x-www-form-urlencoded"}
        body = urlencode(fields).encode() if fields is not None else None
        with cast(
            HTTPResponse, opener.open(Request(official_url(url), body, headers), timeout=30)
        ) as response:
            return response.read(1024 * 1024).removeprefix(b"&&&START&&&")

    first = msgspec.json.decode(
        request("https://account.xiaomi.com/pass/serviceLogin?sid=xiaomiio&_json=true"),
        type=LoginReply,
    )
    if not first.sign:
        raise RuntimeError("Xiaomi did not provide the login handshake")
    reply = msgspec.json.decode(
        request(
            "https://account.xiaomi.com/pass/serviceLoginAuth2",
            {
                "sid": "xiaomiio",
                "hash": hashlib.md5(password.encode(), usedforsecurity=False).hexdigest().upper(),
                "callback": "https://sts.api.io.mi.com/sts",
                "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
                "user": username,
                "_sign": first.sign,
                "_json": "true",
            },
        ),
        type=LoginReply,
    )
    del password
    if not reply.ssecurity or reply.user_id is None or not reply.location:
        write_private(PRIVATE / "login-result.json", reply)
        cookies.save(ignore_discard=True, ignore_expires=True)
        if reply.notification_url and not reply.captcha_url:
            CONSOLE.print("Xiaomi requires email verification.", style="yellow")
            begin_verification(agent)
            finish_verification(agent)
            return
        if reply.captcha_url:
            CONSOLE.print("Xiaomi requires a CAPTCHA; login stopped.", style="yellow")
        else:
            CONSOLE.print(
                f"Login rejected: code {reply.code}; {reply.description or 'no description'}",
                style="red",
                markup=False,
            )
        CONSOLE.print(f"Response saved privately: {PRIVATE / 'login-result.json'}", style="dim")
        raise SystemExit(1)
    _ = request(reply.location)
    token = next((cookie.value for cookie in cookies if cookie.name == "serviceToken"), None)
    if not token:
        raise RuntimeError("Xiaomi accepted login but did not issue a cloud service token")
    write_private(
        PRIVATE / "session.json",
        Session(str(reply.user_id), token, reply.ssecurity, agent, time.time()),
    )
    CONSOLE.print("Xiaomi login succeeded; session saved locally.", style="green")


if __name__ == "__main__":
    subcommand_cli_from_dict(
        {
            "login": login,
            "lookup": lookup,
        }
    )
