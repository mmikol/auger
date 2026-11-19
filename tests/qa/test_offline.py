"""QA: nothing under app/ reaches outside this computer at run time.

The source is read (Python, JavaScript, CSS, the pages): no address that is fetched, no CDN, no
fonts from elsewhere, no analytics, no module that talks to the network. The vendored libraries
are excepted from the reading but listed, with the hosts their text mentions, so that a new one -
or an update that starts calling home - is noticed. The Dockerfile and the compose file publish
the one local port and nothing else. And a whole working session, run with every outgoing
connection and name look-up recorded, makes none.
"""

from __future__ import annotations

import ast
import re
import socket
from pathlib import Path

import pytest

from tests.qa import texts
from tests.qa.texts import APP, REPO, STATIC, VENDOR

URL = re.compile(r"""(?:https?|wss?|ftp):\/\/[^\s"'`<>)\\]+|(?<![:\w/.])\/\/[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:\/[^\s"'`<>)\\]*)?""")
NAMES_NOT_ADDRESSES = {  # identifiers that look like addresses and are never fetched
    "http://www.w3.org/2000/svg",  # the name of the SVG format, inside an icon drawn in the page
    "http://localhost",  # the app's own address, in app/main.py's own description of who may call it
}
NETWORK_MODULES = {
    "requests", "httpx", "urllib3", "aiohttp", "websockets", "websocket", "socket", "ssl", "smtplib", "ftplib", "poplib", "imaplib",
    "telnetlib", "xmlrpc", "webbrowser", "boto3", "botocore", "paramiko", "pycurl", "grpc", "sentry_sdk", "posthog",
}  # fmt: skip
NETWORK_SUBMODULES = {"urllib.request", "http.client", "http.server", "urllib.error"}
VENDORED = {
    "ag-grid-community.min.js": {"www.w3.org", "www.ag-grid.com", "ag-grid.com"},
    "echarts.min.js": {"www.w3.org", "www.apache.org", "github.com"},
    "htm-preact.js": {"www.w3.org"},
}
LICENSES = {"ag-grid-LICENSE.txt", "echarts-LICENSE.txt", "echarts-NOTICE.txt", "htm-LICENSE.txt", "monaco-LICENSE.txt", "monaco-ThirdPartyNotices.txt"}
MONACO = VENDOR / "monaco"  # the code editors' Monaco (MIT; docs/ARCHITECTURE.md, tools/vendor_monaco.py): a folder of its AMD build
# hosts its text names: links in its help messages and the names of JSON schemas. None is fetched: the editors turn links
# off, open no JSON with a remote schema, and load every module from vendor/monaco/vs (code-monaco.js).
MONACO_HOSTS = {"code.visualstudio.com", "github.com", "microsoft.com", "www.w3.org", "json-schema.org"}
# importScripts: a worker made from the app's own file (editor.main.js's worker bootstrap, the AMD loader inside a
# worker); fetch: the loader's road for a script of another origin, and the JSON worker's for a remote schema - neither
# is taken for files of this app
MONACO_CALLS = {"editor/editor.main.js": {"importScripts("}, "loader.js": {"importScripts("}}
CALLS_OUT = re.compile(r"\bnew\s+(?:WebSocket|EventSource|SharedWorker)\s*\(|\.sendBeacon\s*\(|\bimportScripts\s*\(|serviceWorker\s*\.\s*register")


def ours() -> list[Path]:
    """Every text file of the app that is not vendored."""
    return sorted(
        path for path in APP.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and VENDOR not in path.parents and path.suffix in (".py", ".js", ".css", ".html")
    )  # fmt: skip


def test_every_file_of_the_app_is_one_this_test_reads():
    files = [path for path in APP.rglob("*") if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store"]
    unread = sorted(str(path.relative_to(REPO)) for path in files if path not in ours() and VENDOR not in path.parents)
    assert unread == [], unread  # a new kind of file (a font, a picture, a map file) must be looked at before it ships
    assert len(ours()) > 120


def test_no_address_outside_this_computer_in_the_source():
    found = []
    for path in ours():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for address in URL.findall(line):
                if address.rstrip(".,;:'") not in NAMES_NOT_ADDRESSES:
                    found.append(f"{path.relative_to(REPO)}:{number} {address}")
    assert not found, "\n".join(found)


def test_the_address_pattern_catches_what_it_should():
    caught = URL.findall(
        "fetch('https://cdn.example.com/x.js'); @import url(//fonts.googleapis.com/css); new WebSocket(\"wss://a.b/c\"); "
        "src=\"//www.googletagmanager.com/gtag/js\" href='http://unpkg.com/x' // a comment about a/b and 1 // 2 and path//to.file"
    )
    assert caught == ["https://cdn.example.com/x.js", "//fonts.googleapis.com/css", "wss://a.b/c", "//www.googletagmanager.com/gtag/js", "http://unpkg.com/x"]


def test_python_imports_nothing_that_talks_to_the_network():
    found = []
    for path in texts.app_python():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for name in names:
                if name.split(".")[0] in NETWORK_MODULES or any(name == sub or name.startswith(sub + ".") for sub in NETWORK_SUBMODULES):
                    found.append(f"{path.relative_to(REPO)}:{node.lineno} imports {name}")
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("__import__", "import_module"):
                found.append(f"{path.relative_to(REPO)}:{node.lineno} imports by name")
    allowed = {"app/main.py imports by name"}  # main.py loads its own routers, app.api.<name>, and nothing else
    assert {re.sub(r":\d+", "", item) for item in found} <= allowed, "\n".join(found)
    main = (APP / "main.py").read_text(encoding="utf-8")
    assert main.count("importlib.import_module(") == 1 and 'importlib.import_module(f"app.api.{name}")' in main


def test_javascript_loads_and_calls_only_this_app():
    found, callers = [], set()
    for path in texts.app_js():
        tokens = texts.js_tokens(path.read_text(encoding="utf-8"))
        words = [str(value) for kind, _, value in tokens if kind == "code"]
        code = " ".join(words)
        if CALLS_OUT.search(code):
            found.append(f"{path.relative_to(REPO)}: opens a connection of its own ({CALLS_OUT.search(code).group()})")
        if {"fetch", "XMLHttpRequest"} & set(words):
            callers.add(str(path.relative_to(STATIC)))
        for at, (kind, line, value) in enumerate(tokens):
            before = [token[2] for token in tokens[max(0, at - 2) : at] if token[0] == "code"]
            if kind == "string" and (before[-1:] in (["from"], ["import"]) or before[-2:] == ["import", "("]):
                if not str(value).startswith(("./", "../")):
                    found.append(f"{path.relative_to(REPO)}:{line} imports {value!r}, which is not a file of this app")
    assert not found, "\n".join(found)
    # one door: only api.js sends requests, and (no address in the source, see above) every path it is given is one of this app
    assert callers == {"js/api.js"}, callers
    assert "`/api/cases/${encodeURIComponent(caseId)}${rest}`" in (STATIC / "js" / "api.js").read_text(encoding="utf-8")


def test_the_pages_and_styles_load_only_local_files():
    found = []
    pages = [path for path in ours() if path.suffix == ".html"]
    assert STATIC / "index.html" in pages
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for attribute, target in re.findall(r"""\b(src|href|action|data|poster|srcset)\s*=\s*["']([^"']*)["']""", text):
            local = target.startswith(("data:", "#")) or not re.match(r"[a-z][a-z0-9+.-]*:|//", target, re.I)
            if not local:
                found.append(f"{page.relative_to(REPO)}: {attribute}={target[:80]}")
            elif not target.startswith(("data:", "#", "$", "?")) and "${" not in target:
                file = (page.parent / target.split("?")[0].split("#")[0]).resolve()
                if STATIC not in file.parents or not file.is_file():
                    found.append(f"{page.relative_to(REPO)}: {attribute}={target} is not a file of the app")
        if re.search(r"rel\s*=\s*[\"'](?:preconnect|dns-prefetch|prefetch|preload|manifest)", text, re.I):
            found.append(f"{page.relative_to(REPO)}: asks the browser to connect ahead")
    for sheet in (path for path in ours() if path.suffix == ".css"):
        text = sheet.read_text(encoding="utf-8")
        if "@import" in text:
            found.append(f"{sheet.relative_to(REPO)}: @import")
        for target in re.findall(r"url\(\s*[\"']?([^\"')]+)", text):
            if not target.startswith(("data:", "#")):
                found.append(f"{sheet.relative_to(REPO)}: url({target[:60]})")
    assert not found, "\n".join(found)


def test_the_vendored_files_are_the_known_ones_and_name_only_known_hosts():
    files = {path.name for path in VENDOR.iterdir() if path.is_file() and path.name != ".DS_Store"}
    assert files == set(VENDORED)
    assert {path.name for path in (VENDOR / "licenses").iterdir()} == LICENSES  # every vendored library ships its licence
    for name, hosts in VENDORED.items():
        text = (VENDOR / name).read_text(encoding="utf-8")
        named = set(re.findall(r"https?://([A-Za-z0-9.-]+)", text))
        assert named == hosts, f"{name} names {sorted(named)}"
        assert not CALLS_OUT.search(text), f"{name}: {CALLS_OUT.search(text).group()}"
        assert not re.search(r"googletagmanager|google-analytics|segment\.(?:com|io)|sentry\.io|mixpanel|hotjar|doubleclick\.net", text, re.I), name
    grid = (VENDOR / "ag-grid-community.min.js").read_text(encoding="utf-8")
    assert "fetch(" not in grid and "XMLHttpRequest" not in grid  # the grid only gets the rows it is handed
    charts = (VENDOR / "echarts.min.js").read_text(encoding="utf-8")
    assert charts.count("XMLHttpRequest") <= 1 and "fetch(" not in charts  # its one loader is for map files, which the app never asks for
    assert not any("registerMap" in path.read_text(encoding="utf-8") for path in texts.app_js())


def test_the_code_editor_monaco_is_whole_local_and_names_only_known_hosts():
    files = sorted(path for path in MONACO.rglob("*") if path.is_file() and path.name != ".DS_Store")
    assert files and all(path.suffix in (".js", ".css") for path in files), [p.name for p in files if p.suffix not in (".js", ".css")]
    assert (MONACO / "vs" / "loader.js").is_file() and (MONACO / "vs" / "editor" / "editor.main.js").is_file()
    named, calls = set(), {}
    for path in files:
        text = path.read_text(encoding="utf-8")
        named |= set(re.findall(r"https?://([A-Za-z0-9.-]+)", text))
        found = {match.group() for match in CALLS_OUT.finditer(text)}
        if found:
            calls[str(path.relative_to(MONACO / "vs"))] = found
        assert not re.search(r"googletagmanager|google-analytics|segment\.(?:com|io)|sentry\.io|mixpanel|hotjar|doubleclick\.net|applicationinsights", text, re.I), path.name
    assert named <= MONACO_HOSTS, sorted(named - MONACO_HOSTS)
    assert calls == MONACO_CALLS, calls
    # the page loads it from here and nowhere else, and only when an editor is made
    loader = (STATIC / "js" / "views" / "data" / "code-monaco.js").read_text(encoding="utf-8")
    assert "new URL('vendor/monaco/vs', document.baseURI)" in loader
    assert "vendor/monaco" not in (STATIC / "index.html").read_text(encoding="utf-8")


def test_the_container_publishes_only_the_local_port():
    compose = (REPO / "compose.yaml").read_text(encoding="utf-8")
    code = "\n".join(line.split(" #")[0].rstrip() for line in compose.splitlines() if not line.lstrip().startswith("#"))
    ports = re.findall(r"^\s*-\s*[\"']?([\w.:\[\]{}$:-]+:\d+(?::\d+)?)[\"']?\s*$", code, re.M)
    assert ports == ["127.0.0.1:${AUGER_PORT:-8321}:8321"], ports  # the Mac's port is AUGER_PORT; the container's is 8321
    assert code.count("ports:") == 1 and code.count("build:") == 1 and len(re.findall(r"^  \w[\w-]*:\s*$", code, re.M)) == 1  # one service
    for forbidden in ("network_mode", "privileged", "cap_add", "extra_hosts", "expose:", "devices:", "pid:", "/var/run/docker.sock"):
        assert forbidden not in code, forbidden
    # the one env_file is the settings file (agent settings): values for the app, never a mount or a port
    assert re.findall(r"env_file:\s*\n\s*- path: (\S+)\s*\n\s*required: (\w+)", code) == [("${AUGER_ENV_FILE:-auger.env}", "false")]
    assert code.count("env_file") == 1
    assert re.findall(r"^\s*-\s*(\S+:/\S+)", code, re.M) == ["${AUGER_DATA:-${CROSSDOCK_DATA:-./data}}:/data"]  # the only thing mounted is the data folder (old setting name second)
    docker = (REPO / "Dockerfile").read_text(encoding="utf-8")
    lines = [line for line in docker.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert [line for line in lines if line.startswith("EXPOSE")] == ["EXPOSE 8321"]
    assert not [line for line in lines if re.match(r"ADD\s+https?:", line) or re.search(r"\b(curl|wget|apt-get|git clone)\b", line)]
    assert len([line for line in lines if "pip install" in line]) == 1 and "--only-binary :all: -r requirements.txt" in docker
    assert 'CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8321", "--no-access-log"]' in docker
    assert "http://127.0.0.1:8321/api/health" in docker and len(URL.findall(docker)) == 1  # the health check asks the container itself
    assert "USER app" in docker and docker.index("USER app") < docker.index("CMD [")
    launcher = (REPO / "auger").read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in launcher and "--host 0.0.0.0" not in launcher  # without Docker it listens on this computer only


class _Recorder:
    """Every attempt to connect or to look a name up while it is on, as text."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[str] = []
        connect, connect_ex, lookup = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

        def note(what: str, address: object) -> None:
            if isinstance(address, (str, bytes)):  # a local socket file, as the event loop uses for itself
                return
            self.calls.append(f"{what} {address}")

        def recording_connect(sock, address):
            note("connect", address)
            return connect(sock, address)

        def recording_connect_ex(sock, address):
            note("connect", address)
            return connect_ex(sock, address)

        def recording_lookup(host, *args, **kwargs):
            self.calls.append(f"look up {host}")
            return lookup(host, *args, **kwargs)

        monkeypatch.setattr(socket.socket, "connect", recording_connect)
        monkeypatch.setattr(socket.socket, "connect_ex", recording_connect_ex)
        monkeypatch.setattr(socket, "getaddrinfo", recording_lookup)


def test_the_recorder_sees_a_connection(monkeypatch):
    recorder = _Recorder(monkeypatch)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", 9), timeout=0.2)  # the discard port of this computer: nothing listens
    assert recorder.calls and recorder.calls[-1].startswith("connect ('127.0.0.1', 9")


def test_a_whole_session_makes_no_connection(client, monkeypatch):
    from tests.fixtures.practice import make_practice

    recorder = _Recorder(monkeypatch)
    cid = make_practice(client)
    base = f"/api/cases/{cid}"
    state = client.get(f"{base}/state?wait=1").json()
    shipments = next(nid for nid, node in state["recipe"]["nodes"].items() if node["name"] == "shipments")
    late = {"kind": "share", "where": {"sql": "delivered_date > promised_date"}, "name": "Late rate"}
    chart = {"type": "bar", "node": shipments, "measure": late, "x": {"col": "carrier"}}
    calls = [
        client.get("/"),
        client.get("/js/main.js"),
        client.get("/vendor/echarts.min.js"),
        client.get("/api/health"),
        client.get("/api/catalog"),
        client.get("/api/selfcheck"),
        client.post(f"{base}/paste", json={"text": "a\tb\n1\t2\n", "name": "pasted"}),
        client.post(f"{base}/nodes/{shipments}/steps", json={"op": "dedupe", "params": {"keys": None, "keep": "first"}}),
        client.get(f"{base}/nodes/{shipments}/rows?limit=50"),
        client.get(f"{base}/nodes/{shipments}/profile"),
        client.get(f"{base}/nodes/{shipments}/checks"),
        client.post(f"{base}/sql", json={"sql": "select carrier, count(*) as n from shipments group by 1"}),
        client.post(f"{base}/explore", json={"node": shipments, "measure": late, "scope": None, "path": [], "time": {"col": "ship_date", "grain": "week"}}),
        client.post(f"{base}/charts/data", json={"spec": chart}),
        client.post(f"{base}/pin", json={"chart": chart, "slide": "sl2"}),
        client.get(f"{base}/deck/view"),
        client.post(f"{base}/deck/export.pptx", json={"images": {}}),
        client.get(f"{base}/nodes/{shipments}/export?format=xlsx"),
        client.get(f"{base}/export.zip"),
        client.post(f"{base}/undo"),
    ]
    assert [answer.status_code for answer in calls] == [200] * len(calls), [(i, answer.status_code) for i, answer in enumerate(calls) if answer.status_code != 200]
    assert recorder.calls == [], recorder.calls
