"""Project settings shared by the tools, read from `decomp.toml` at the project root.

The tools live in a git submodule (usually `tools/common/`) of a decompilation
project. The project root is the first folder, from the current directory upwards,
that holds a `decomp.toml`; set DECOMP_ROOT to override it.

Keys read here (a platform tool set may read more from the same file):

    title = "Game title"                  # progress card
    versions = ["ULES01213", ...]         # first one is the default version

    [paths]                               # optional, {version} is replaced
    report = "build/{version}/report.json"
    report_base = "build/{version}/report_base.json"
    progress_report = "build/{version}/tracker/report.json"   # optional: the progress
                                          # card's report, when not `report`
    objdiff_cli = "objdiff-cli"           # .exe is added on Windows
    symbol_files = "config/{version}/symbol_addrs*.txt"   # `name = 0xADDR;` lines

    [regions.ULES01213]                   # optional: code regions of the progress card
    "Game" = [[0x08804000, 0x0890DE38]]

    [progress]                            # optional: progress card (progress_badges.py)
    module_files = "config/{version}/arm9/**/delinks.txt"   # code by module rows

    [compiler]                            # optional: compiler of the C/C++ units
    name = "mwccpsp_3.0.1_219"            # tools/compilers/<name>/
    exe = "mwccpsp.exe"
    # or: path = "tools/mwccarm/2.0/sp1p5/mwccarm.exe" (from the project root,
    # for compilers kept elsewhere; name and exe are then not read)
    # or: linux = "~/gcc/bin/psp-gcc" (a Linux program, run by linux_run.py:
    # directly on Linux, through WSL on Windows; name and exe are then not read)
    flags = "-O4"                         # code generation flags, no include paths;
                                          # quotes group words: -pragma "cats off"

    [try]                                 # optional: try_unit.py
    compile = "{cc} -c {flags} -Iinclude -o {obj} {src}"
    target = "build/{version}/obj/{piece}.o"

    [traces]                              # optional: check_traces.py
    allow = ["text of a line to accept"]
"""

import os
import shlex
import sys
import tomllib
from pathlib import Path

TOOLS = Path(__file__).resolve().parent

DEFAULT_PATHS = {
    "report": "build/{version}/report.json",
    "report_base": "build/{version}/report_base.json",
    "objdiff_cli": "objdiff-cli",
    "symbol_files": "config/{version}/symbol_addrs*.txt",
}


def find_root() -> Path:
    if env := os.environ.get("DECOMP_ROOT"):
        return Path(env).resolve()
    here = Path.cwd().resolve()
    for d in (here, *here.parents):
        if (d / "decomp.toml").is_file():
            return d
    sys.exit("decomp.toml not found (run from inside the project, or set DECOMP_ROOT)")


ROOT = find_root()
CONFIG = tomllib.loads((ROOT / "decomp.toml").read_text(encoding="utf-8"))

TITLE: str = CONFIG.get("title", ROOT.name)
VERSIONS: list[str] = CONFIG["versions"]
DEFAULT_VERSION: str = VERSIONS[0]


def path_setting(key: str, version: str = "") -> str:
    """A `[paths]` value (or its default) with {version} replaced, as written."""
    return CONFIG.get("paths", {}).get(key, DEFAULT_PATHS[key]).replace("{version}", version)


def report(version: str) -> Path:
    return ROOT / path_setting("report", version)


def progress_report(version: str) -> Path:
    """The report the progress card reads: `[paths] progress_report`, else `report`."""
    if "progress_report" in CONFIG.get("paths", {}):
        return ROOT / CONFIG["paths"]["progress_report"].replace("{version}", version)
    return report(version)


def report_base(version: str) -> Path:
    return ROOT / path_setting("report_base", version)


def objdiff_cli() -> Path:
    name = path_setting("objdiff_cli")
    if os.name == "nt" and not name.lower().endswith(".exe"):
        name += ".exe"
    return ROOT / name


def symbol_files(version: str) -> list[Path]:
    return sorted(ROOT.glob(path_setting("symbol_files", version)))


def regions(version: str) -> list:
    """[(label, [(start, end), ...])] code regions of the progress card."""
    return [(label, [tuple(r) for r in ranges])
            for label, ranges in CONFIG.get("regions", {}).get(version, {}).items()]


def linux_command(program: str) -> list[str]:
    """Command that runs a Linux program here: itself on Linux, linux_run.py (WSL)
    on Windows. `~/` is the Linux home."""
    if os.name == "nt":
        return [sys.executable, str(TOOLS / "linux_run.py"), program]
    return [os.path.expanduser(program)]


def compiler(directory: str | None = None) -> tuple[list[str], list[str]]:
    """([command], [flags]) of the [compiler] of decomp.toml, wibo first off Windows.
    The flags are the code generation ones; include paths are added by the caller.
    They are split as a shell would (quotes kept together: -pragma "cats off").

    With `directory` (a project directory such as src/gcc), the most specific entry
    of [compiler.dirs] that holds it, if any: `linux` (a compiler run under Linux),
    or `command` (a list: the words that run the compiler, `{python}` for this
    interpreter, existing paths taken from the project root), or `release` and `exe`
    (a psp-gcc release unpacked in tools/compilers/<release>/, its folder given to
    the driver with -B), with its own `flags`."""
    cc = CONFIG.get("compiler")
    if not cc:
        sys.exit("decomp.toml: no [compiler] section")
    if directory:
        want = Path(directory.replace("\\", "/")).as_posix().rstrip("/") + "/"
        dirs = sorted(cc.get("dirs", {}).items(), key=lambda item: -len(item[0]))
        for d, entry in dirs:
            if want.startswith(Path(d).as_posix().rstrip("/") + "/"):
                flags = shlex.split(entry.get("flags", ""))
                if "linux" in entry:
                    return linux_command(entry["linux"]), flags
                if "command" in entry:
                    words = [sys.executable if w == "{python}" else w for w in entry["command"]]
                    return [str(ROOT / w) if (ROOT / w).exists() else w for w in words], flags
                if "release" in entry and "exe" in entry:
                    exe = ROOT / "tools" / "compilers" / entry["release"] / entry["exe"]
                    exe = exe.with_name(exe.name + (".exe" if os.name == "nt" else ""))
                    return [str(exe), f"-B{exe.parent.as_posix()}/"], flags
                sys.exit(f"decomp.toml: [compiler.dirs.\"{d}\"] needs `linux`, `command`, or `release` and `exe`")
    if "linux" in cc:
        return linux_command(cc["linux"]), shlex.split(cc.get("flags", ""))
    if "path" in cc:
        exe = ROOT / cc["path"]
    else:
        exe = ROOT / "tools" / "compilers" / cc["name"] / cc["exe"]
    command = [str(exe)] if os.name == "nt" else [str(ROOT / "tools" / "wibo"), str(exe)]
    return command, shlex.split(cc.get("flags", ""))
