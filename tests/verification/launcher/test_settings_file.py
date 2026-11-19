"""The settings file and the container's size (agent settings, 2026-11-18; docs/SETTINGS.md, SPEC 44).

./auger reads auger.env (AUGER_ENV_FILE names another; here always one under tmp_path, never the project's own): a
variable of the shell wins over the file, a line it cannot use is said in one line (up and local stop on it). At
`up` it reads the Colima VM's size (`colima list --json`), gives the container 3/4 of the VM's memory and all its CPUs
unless AUGER_CONTAINER_MEMORY / AUGER_CONTAINER_CPUS say otherwise, refuses a size larger than the VM, and works out
AUGER_MEMORY (half the container) and AUGER_PY_MB (a third) when they are not set. compose gets all of it through the
file named by AUGER_ENV_FILE. `./auger settings` prints every setting with its source and the VM's size.

docker, colima and curl are fakes on PATH (PATH holds nothing else but /usr/bin and /bin): these tests never reach
the real Docker, the real Colima VM or port 8321. The expected numbers are worked out here by hand, in MiB.
"""

from __future__ import annotations

import json
import socket
import stat
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PORT = "18561"  # what the fake curl is asked about; nothing listens there

FAKE_DOCKER = r"""#!/bin/bash
echo "$* | MEM=${AUGER_CONTAINER_MEMORY-unset} CPUS=${AUGER_CONTAINER_CPUS-unset} PORT=${AUGER_PORT-unset}" >> "$FAKE_LOG"
if [ "$1 $2" = "compose up" ] && [ -n "${AUGER_ENV_FILE:-}" ]; then cp "$AUGER_ENV_FILE" "$FAKE_LOG.env"; fi
if [ "$1" = "container" ]; then echo "Error: No such container" >&2; exit 1; fi
exit 0
"""
FAKE_COLIMA = r"""#!/bin/bash
echo "colima $*" >> "$FAKE_LOG"
if [ "$1 $2" = "list --json" ]; then printf '%s' "${FAKE_VMS:-}"; fi
exit 0
"""
FAKE_CURL = r"""#!/bin/bash
echo '{"ok":true}'
"""
GIB = 1024**3


def vm(name: str = "default", status: str = "Running", cpus: int = 4, gib: float = 6) -> str:
    """One line of `colima list --json`, as Colima 0.8 writes it (memory in bytes)."""
    return json.dumps({"name": name, "status": status, "arch": "aarch64", "cpus": cpus, "memory": int(gib * GIB),
                       "disk": 64 * GIB, "runtime": "docker"}, separators=(",", ":")) + "\n"  # fmt: skip


@pytest.fixture
def fake(tmp_path: Path) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("docker", FAKE_DOCKER), ("colima", FAKE_COLIMA), ("curl", FAKE_CURL)):
        path = bin_dir / name
        path.write_text(text, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "tmp").mkdir()
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path / "tmp"),
        "FAKE_LOG": str(tmp_path / "calls.log"), "AUGER_PORT": PORT, "AUGER_DATA": str(tmp_path / "data"),
        "AUGER_NO_OPEN": "1", "AUGER_ENV_FILE": str(tmp_path / "auger.env"),
    }  # fmt: skip


def write_file(env: dict, text: str) -> None:
    Path(env["AUGER_ENV_FILE"]).write_text(text, encoding="utf-8")


def run(env: dict, *args: str, **more: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(ROOT / "auger"), *args], env={**env, **more}, capture_output=True, text=True, timeout=60)


def calls(env: dict) -> list[str]:
    log = Path(env["FAKE_LOG"])
    return [line.split(" | ")[0] for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def compose_up_line(env: dict) -> str:
    return next(line for line in Path(env["FAKE_LOG"]).read_text(encoding="utf-8").splitlines() if line.startswith("compose up"))


def container_file(env: dict) -> dict:
    """The settings file compose was handed at `compose up`: {name: value}, quotes taken off as compose does."""
    found = {}
    for line in Path(env["FAKE_LOG"] + ".env").read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if value[:1] == "'" and value[-1:] == "'":
            value = value[1:-1]
        elif value[:1] == '"' and value[-1:] == '"':
            value = value[1:-1].replace('\\"', '"').replace("\\$", "$").replace("\\\\", "\\")
        found[name] = value
    return found


def sources(file: dict) -> dict:
    return dict(part.split(":", 1) for part in file["AUGER_SOURCES"].split())


# ---- the file and the shell


def test_up_hands_the_file_and_the_shell_to_compose_with_the_shell_winning(fake):
    write_file(fake, "\n".join([
        "# my settings",
        "AUGER_PAGE_ROWS=350",
        "export AUGER_HIST_BINS=33   # a comment after the value",
        'AUGER_PIVOT_VALUES="70"',
        "AUGER_SQL_ROWS='90' # quoted",
        "   AUGER_TABLES_KEPT = 75",
        "AUGER_TRASH_DAYS=12\r",       # a line ending of Windows
        "AUGER_CHART_GRID=41",
        "AUGER_JSON_KEYS=",            # nothing: the default
        "",
    ]))  # fmt: skip
    done = run(fake, "up", AUGER_CHART_GRID="44", AUGER_PIVOT_VALUES="  ", AUGER_THREADS="3")
    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
    file = container_file(fake)
    assert {name: file.get(name) for name in (
        "AUGER_PAGE_ROWS", "AUGER_HIST_BINS", "AUGER_PIVOT_VALUES", "AUGER_SQL_ROWS", "AUGER_TABLES_KEPT", "AUGER_TRASH_DAYS",
        "AUGER_CHART_GRID", "AUGER_THREADS", "AUGER_JSON_KEYS")} == {
        "AUGER_PAGE_ROWS": "350", "AUGER_HIST_BINS": "33", "AUGER_PIVOT_VALUES": "70", "AUGER_SQL_ROWS": "90",
        "AUGER_TABLES_KEPT": "75", "AUGER_TRASH_DAYS": "12", "AUGER_CHART_GRID": "44", "AUGER_THREADS": "3",
        "AUGER_JSON_KEYS": None,
    }  # fmt: skip
    said = sources(file)
    assert {key: said.get(key) for key in ("PAGE_ROWS", "HIST_BINS", "PIVOT_VALUES", "CHART_GRID", "THREADS", "JSON_KEYS")} == {
        "PAGE_ROWS": "auger.env", "HIST_BINS": "auger.env", "PIVOT_VALUES": "auger.env",  # a blank shell value does not win
        "CHART_GRID": "shell", "THREADS": "shell", "JSON_KEYS": None,
    }  # fmt: skip
    assert said["DATA"] == said["PORT"] == "compose.yaml"  # the container's own folder and port (compose.yaml)
    for launcher_only in ("AUGER_DATA", "AUGER_PORT", "AUGER_NO_OPEN", "AUGER_ENV_FILE", "AUGER_UID", "AUGER_GID"):
        assert launcher_only not in file, launcher_only


def test_the_copy_handed_to_compose_is_removed_after_up(fake, tmp_path):
    write_file(fake, "AUGER_PAGE_ROWS=350\n")
    assert run(fake, "up").returncode == 0
    assert container_file(fake)["AUGER_PAGE_ROWS"] == "350"  # it was there at compose up (the fake docker copied it)
    assert list((tmp_path / "tmp").iterdir()) == []  # and is gone from the temporary folder


def test_a_value_with_quotes_and_dollars_reaches_the_container_as_written(fake):
    data = Path(fake["AUGER_DATA"])
    data.mkdir()
    write_file(fake, f"AUGER_UNITS='{data}/my units $1.json'\nAUGER_WORDS=\"{data}/it's.json\"\n")
    done = run(fake, "up")
    assert done.returncode == 0, done.stderr
    lines = Path(fake["FAKE_LOG"] + ".env").read_text(encoding="utf-8").splitlines()
    assert "AUGER_UNITS='/data/my units $1.json'" in lines  # in single quotes compose takes it as it is
    assert 'AUGER_WORDS="/data/it\'s.json"' in lines  # a single quote inside: double quotes
    assert container_file(fake)["AUGER_WORDS"] == "/data/it's.json"


def test_a_words_file_outside_the_data_folder_is_refused_at_up(fake, tmp_path):
    write_file(fake, f"AUGER_WORDS={tmp_path / 'elsewhere' / 'words.json'}\n")
    done = run(fake, "up")
    assert done.returncode == 1
    assert done.stderr.splitlines() == [
        f"AUGER_WORDS is {tmp_path / 'elsewhere' / 'words.json'}, outside the data folder {fake['AUGER_DATA']}: the container "
        "sees only that folder. Move the file into it."
    ]
    assert "compose build" not in calls(fake)


def test_lines_the_launcher_cannot_use_are_said_and_up_stops(fake):
    write_file(fake, "AUGER_PAGE_ROWS=350\nAUGER_MEMROY=3GB\nthis is not a setting\nAUGER_ENV_FILE=other.env\nPATH=/nowhere\n")
    file = fake["AUGER_ENV_FILE"]
    said = [
        f"{file} line 2: AUGER_MEMROY is not a setting (auger.env.example lists them)",
        f"{file} line 3: not NAME=value",
        f"{file} line 4: AUGER_ENV_FILE works in the shell only",
        f"{file} line 5: PATH is not a setting (auger.env.example lists them)",
    ]
    done = run(fake, "up")
    assert (done.returncode, done.stderr.splitlines(), calls(fake)) == (1, said, [])  # nothing started
    status = run(fake, "status")  # every other command says the same and goes on
    assert status.returncode == 0 and status.stderr.splitlines() == said
    assert status.stdout.splitlines()[-1] == f"Running: http://localhost:{PORT}"


def test_the_file_names_the_port_the_launcher_asks(fake):
    write_file(fake, "AUGER_PORT=18562\n")
    env = {key: value for key, value in fake.items() if key != "AUGER_PORT"}
    done = run(env, "up")
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1].startswith("Auger is running: http://localhost:18562 ")
    assert "PORT=18562" in compose_up_line(fake)  # compose maps it: 127.0.0.1:${AUGER_PORT:-8321}:8321


def test_without_a_settings_file_nothing_is_said(fake):
    done = run(fake, "status")
    assert done.stderr == ""


# ---- the container's size


@pytest.mark.parametrize("vms, memory, cpus, duckdb, python", [
    # 6 GiB = 6,144 MiB: 3/4 = 4,608; half 2,304; a third 1,536
    (vm(cpus=4, gib=6), "4608m", "4", "2304MiB", "1536"),
    # 2 GiB = 2,048 MiB: 1,536; 768; 512
    (vm(cpus=2, gib=2), "1536m", "2", "768MiB", "512"),
    # 13 GiB = 13,312 MiB: 9,984; 4,992; 3,328
    (vm(cpus=6, gib=13), "9984m", "6", "4992MiB", "3328"),
    # a running profile is the one docker uses; a stopped "default" is not
    (vm("default", "Stopped", 2, 2) + vm("work", "Running", 8, 16), "12288m", "8", "6144MiB", "4096"),
    (vm("work", "Running", 3, 5) + vm("default", "Stopped", 2, 2), "3840m", "3", "1920MiB", "1280"),
])  # fmt: skip
def test_the_container_gets_three_quarters_of_the_vm_and_the_app_its_share(fake, vms, memory, cpus, duckdb, python):
    done = run(fake, "up", FAKE_VMS=vms)
    assert done.returncode == 0, done.stderr
    assert f"MEM={memory} CPUS={cpus}" in compose_up_line(fake)  # compose's mem_limit and cpus
    file = container_file(fake)
    assert (file["AUGER_CONTAINER_MEMORY"], file["AUGER_CONTAINER_CPUS"], file["AUGER_MEMORY"], file["AUGER_PY_MB"]) == (memory, cpus, duckdb, python)
    said = sources(file)
    assert [said[key] for key in ("CONTAINER_MEMORY", "CONTAINER_CPUS", "MEMORY", "PY_MB")] == ["derived"] * 4
    assert calls(fake)[:3] == ["info", "info", "colima list --json"]  # read only: nothing asked of Colima but its list


def test_a_container_size_that_is_set_is_used_and_shares_follow_it(fake):
    write_file(fake, "AUGER_CONTAINER_MEMORY=5g\nAUGER_PY_MB=1000\n")
    done = run(fake, "up", FAKE_VMS=vm(cpus=4, gib=6), AUGER_CONTAINER_CPUS="2.5")
    assert done.returncode == 0, done.stderr
    assert "MEM=5g CPUS=2.5" in compose_up_line(fake)
    file = container_file(fake)
    assert (file["AUGER_MEMORY"], file["AUGER_PY_MB"]) == ("2560MiB", "1000")  # 5 GiB = 5,120 MiB, half 2,560; Python as set
    assert {key: sources(file)[key] for key in ("CONTAINER_MEMORY", "CONTAINER_CPUS", "MEMORY", "PY_MB")} == {
        "CONTAINER_MEMORY": "auger.env", "CONTAINER_CPUS": "shell", "MEMORY": "derived", "PY_MB": "auger.env"}


def test_a_container_as_large_as_the_vm_is_allowed(fake):
    done = run(fake, "up", FAKE_VMS=vm(cpus=4, gib=6), AUGER_CONTAINER_MEMORY="6GiB", AUGER_CONTAINER_CPUS="4")
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("memory, cpus, said", [
    ("8g", "", "AUGER_CONTAINER_MEMORY is 8g, more than the Colima VM's 6 GiB. Lower it, or give the VM more: "
               "colima stop; colima start --memory 8 --cpu 4"),
    ("6.5g", "", "AUGER_CONTAINER_MEMORY is 6.5g, more than the Colima VM's 6 GiB. Lower it, or give the VM more: "
                 "colima stop; colima start --memory 7 --cpu 4"),
    ("", "6", "AUGER_CONTAINER_CPUS is 6, more than the Colima VM's 4. Lower it, or give the VM more: "
              "colima stop; colima start --memory 6 --cpu 6"),
    ("", "4.5", "AUGER_CONTAINER_CPUS is 4.5, more than the Colima VM's 4. Lower it, or give the VM more: "
                "colima stop; colima start --memory 6 --cpu 5"),
    ("lots", "", 'AUGER_CONTAINER_MEMORY is "lots"; it must be an amount of memory such as 4g or 4608m.'),
    ("4096", "", 'AUGER_CONTAINER_MEMORY is "4096"; it must be an amount of memory such as 4g or 4608m.'),
    ("300m", "", "AUGER_CONTAINER_MEMORY is 300m; it must be at least 512m."),
    ("", "0", 'AUGER_CONTAINER_CPUS is "0"; it must be a number of CPUs above 0, such as 2 or 1.5.'),
    ("", "two", 'AUGER_CONTAINER_CPUS is "two"; it must be a number of CPUs above 0, such as 2 or 1.5.'),
])  # fmt: skip
def test_a_container_larger_than_the_vm_or_unreadable_is_refused_in_one_line(fake, memory, cpus, said):
    done = run(fake, "up", FAKE_VMS=vm(cpus=4, gib=6), AUGER_CONTAINER_MEMORY=memory, AUGER_CONTAINER_CPUS=cpus)
    assert (done.returncode, done.stderr.splitlines()) == (1, [said])
    assert "compose build" not in calls(fake) and "compose up -d --no-build" not in calls(fake)


def test_without_colima_the_container_has_no_limit_and_the_app_its_defaults(fake, tmp_path):
    (tmp_path / "bin" / "colima").unlink()
    done = run(fake, "up")
    assert done.returncode == 0, done.stderr
    assert "MEM=unset CPUS=unset" in compose_up_line(fake)  # compose.yaml: ${AUGER_CONTAINER_MEMORY:-0}, 0 is no limit
    file = container_file(fake)
    assert not {"AUGER_CONTAINER_MEMORY", "AUGER_CONTAINER_CPUS", "AUGER_MEMORY", "AUGER_PY_MB"} & set(file)


def test_a_colima_vm_that_is_not_running_sizes_nothing(fake):
    done = run(fake, "up", FAKE_VMS=vm("default", "Stopped", 2, 2))  # docker runs elsewhere (need_docker found it)
    assert done.returncode == 0, done.stderr
    assert "MEM=unset CPUS=unset" in compose_up_line(fake)
    settings = run(fake, "settings", FAKE_VMS=vm("default", "Stopped", 2, 2))
    assert settings.stdout.splitlines()[-2] == (
        "Colima VM (default, Stopped): 2 CPUs, 2 GiB; it sizes the container once it runs. "
        "Change it: colima stop; colima start --memory N --cpu N")
    assert settings_lines(settings)["AUGER_MEMORY"] == ("default", "2GB")


def test_without_colima_a_container_size_that_is_set_still_derives_the_shares(fake, tmp_path):
    (tmp_path / "bin" / "colima").unlink()
    done = run(fake, "up", AUGER_CONTAINER_MEMORY="3g")
    assert done.returncode == 0, done.stderr
    file = container_file(fake)
    assert (file["AUGER_MEMORY"], file["AUGER_PY_MB"]) == ("1536MiB", "1024")  # 3,072 MiB: half, a third


# ---- ./auger settings


def settings_lines(done: subprocess.CompletedProcess) -> dict:
    """{setting: (source, value)} from the table ./auger settings prints."""
    table = {}
    for line in done.stdout.splitlines()[1:]:
        if not line.startswith("AUGER_"):
            break
        name, source, *value = line.split(maxsplit=2)
        table[name] = (source, value[0] if value else "")
    return table


def test_settings_prints_every_setting_its_source_and_the_vm_and_changes_nothing(fake):
    write_file(fake, "AUGER_PAGE_ROWS=350\nAUGER_THREADS=3\n")
    done = run(fake, "settings", FAKE_VMS=vm(cpus=4, gib=6), AUGER_THREADS="2")
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0].split() == ["setting", "source", "value"]
    table = settings_lines(done)
    example = (ROOT / "auger.env.example").read_text(encoding="utf-8")
    listed = [line[2:].split("=")[0] for line in example.splitlines() if line.startswith("# AUGER_")]
    assert list(table) == listed  # every setting of auger.env.example, in its order
    assert table["AUGER_PAGE_ROWS"] == ("auger.env", "350")
    assert table["AUGER_THREADS"] == ("shell", "2")
    assert table["AUGER_HIST_BINS"] == ("default", "20")
    assert table["AUGER_MEMORY"] == ("derived", "2304MiB")
    assert table["AUGER_PY_MB"] == ("derived", "1536")
    assert table["AUGER_CONTAINER_MEMORY"] == ("derived", "4608m")
    assert table["AUGER_CONTAINER_CPUS"] == ("derived", "4")
    assert table["AUGER_WORDS"] == ("default", "-")
    assert table["AUGER_FILES"] == ("default", "the script's folder")
    assert lines[-2:] == [
        "Colima VM (default): 4 CPUs, 6 GiB. Change it: colima stop; colima start --memory N --cpu N",
        f"Settings file: {fake['AUGER_ENV_FILE']}",
    ]
    assert [call for call in calls(fake) if not call.startswith("colima list")] == []  # no docker, no colima start


def test_settings_without_a_file_or_colima_says_so(fake, tmp_path):
    (tmp_path / "bin" / "colima").unlink()
    done = run(fake, "settings")
    assert done.returncode == 0, done.stderr
    table = settings_lines(done)
    assert table["AUGER_MEMORY"] == ("default", "2GB") and table["AUGER_PY_MB"] == ("default", "2048")
    assert table["AUGER_CONTAINER_MEMORY"] == ("default", "3/4 of the Colima VM")
    assert done.stdout.splitlines()[-2:] == [
        "Colima VM: none found (colima list). The container gets no memory or CPU limit unless AUGER_CONTAINER_* is set.",
        f"Settings file: {fake['AUGER_ENV_FILE']} (none; auger.env.example lists every setting)",
    ]


def test_settings_says_a_size_it_would_refuse_and_the_lines_it_cannot_use(fake):
    write_file(fake, "AUGER_PAGE_ROWZ=1\n")
    done = run(fake, "settings", FAKE_VMS=vm(cpus=2, gib=4), AUGER_CONTAINER_MEMORY="5g")
    assert done.returncode == 1
    assert done.stderr.splitlines() == [
        f"{fake['AUGER_ENV_FILE']} line 1: AUGER_PAGE_ROWZ is not a setting (auger.env.example lists them)",
        "AUGER_CONTAINER_MEMORY is 5g, more than the Colima VM's 4 GiB. Lower it, or give the VM more: colima stop; "
        "colima start --memory 5 --cpu 2",
    ]
    assert settings_lines(done)["AUGER_CONTAINER_MEMORY"] == ("shell", "5g")


# ---- local and test


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_local_starts_the_app_with_the_file_and_tells_it_where_each_value_came_from(fake, tmp_path):
    port = str(_free_port())
    write_file(fake, "AUGER_PAGE_ROWS=350\nAUGER_THREADS=3\nAUGER_CONTAINER_MEMORY=4g\n")
    env = {**fake, "AUGER_PORT": port, "AUGER_THREADS": "2", "AUGER_MEMORY": "1GB"}
    server = subprocess.Popen([str(ROOT / "auger"), "local"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        answer = None
        for _ in range(200):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=1) as reply:
                    answer = json.loads(reply.read())
                break
            except OSError:
                assert server.poll() is None, server.communicate(timeout=5)
                time.sleep(0.1)
        assert answer is not None, "the app did not answer"
    finally:
        server.terminate()
        server.wait(timeout=15)
    rows = {row["setting"]: row for row in answer["table"]}
    assert (rows["AUGER_PAGE_ROWS"]["value"], rows["AUGER_PAGE_ROWS"]["source"], rows["AUGER_PAGE_ROWS"]["default"]) == (350, "auger.env", 200)
    assert (rows["AUGER_THREADS"]["value"], rows["AUGER_THREADS"]["source"]) == (2, "shell")
    assert (rows["AUGER_MEMORY"]["value"], rows["AUGER_MEMORY"]["source"]) == ("1GB", "shell")
    assert (rows["AUGER_HIST_BINS"]["value"], rows["AUGER_HIST_BINS"]["source"]) == (20, "default")
    assert (rows["AUGER_DATA"]["value"], rows["AUGER_DATA"]["source"]) == (str(Path(fake["AUGER_DATA"]).resolve()), "shell")
    assert (rows["AUGER_CONTAINER_MEMORY"]["value"], rows["AUGER_CONTAINER_MEMORY"]["source"]) == (None, "default")  # no container
    assert answer["values"]["PAGE_ROWS"] == 350  # the page's limits.js reads it


def test_the_test_command_does_not_read_the_settings_file(fake, tmp_path):
    write_file(fake, "AUGER_PAGE_ROWS=350\n")
    (tmp_path / "bin" / "uv").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    (tmp_path / "bin" / "uv").chmod(0o755)
    seen = tmp_path / "seen.txt"
    probe = tmp_path / "probe" / "test_probe.py"
    probe.parent.mkdir()
    probe.write_text(f"import os\n\ndef test_env():\n    open({str(seen)!r}, 'w').write(os.environ.get('AUGER_PAGE_ROWS', 'unset'))\n", encoding="utf-8")
    done = run(fake, "test", str(probe), "-q", "-p", "no:cacheprovider", "--rootdir", str(probe.parent), "-c", "/dev/null")
    assert done.returncode == 0, done.stdout + done.stderr
    assert seen.read_text(encoding="utf-8") == "unset"
