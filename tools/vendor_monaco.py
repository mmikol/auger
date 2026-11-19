#!/usr/bin/env python3
"""Copy the part of a monaco-editor release that Auger's code editors use into app/static/vendor/monaco.

Monaco is the editor of VS Code (MIT). The page loads its AMD build (`min/vs`, with `loader.js`) on first
use, from this app only. Only what the editors need is kept: the editor, its CSS (the icon font is inside
it), the editor's own worker, and the languages python, sql, json and plaintext. Every other language, the
TypeScript / CSS / HTML language services and their workers, and the translations are left out.

    .venv/bin/python -I tools/vendor_monaco.py <unpacked npm package folder> [--out app/static/vendor/monaco]

The package folder is the `package/` of `monaco-editor-<version>.tgz` from the npm registry
(https://registry.npmjs.org/monaco-editor/-/monaco-editor-<version>.tgz); docs/ARCHITECTURE.md records the
version in use and its checksum. The licence (LICENSE, ThirdPartyNotices.txt) goes to
app/static/vendor/licenses/monaco-*.

How the files are found: the AMD modules name their dependencies (`define("vs/x", ["./y", ...])`); the
languages and modes are loaded later by `require(["../python-..."])`, and the workers are files named by
`require.toUrl("./assets/...")`. Starting from vs/editor/editor.main, every module it needs is kept; of the
modules loaded later, only those of the languages kept.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

KEEP_LAZY = ("python-", "sql-", "jsonMode-")  # the languages the editors use (plaintext is built in)
DROP_ASSETS = ("css.worker-", "html.worker-", "ts.worker-")  # workers of language services no editor of Auger opens
ALWAYS = ("loader.js", "editor/editor.main.css", "nls.messages-loader.js")
DEFINE = re.compile(r'define\("([^"]+)",\s*\[([^\]]*)\]')
LAZY = re.compile(r'\(\[\s*"(\.{1,2}/[^"]+)"\s*\]')
TO_URL = re.compile(r'toUrl\("(\.{1,2}/[^"]+)"\)')


def _resolve(base: str, rel: str) -> str:
    parts = base.split("/")[:-1]
    for part in rel.split("/"):
        if part == "..":
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)


def needed(vs: Path) -> list[str]:
    """The files under min/vs the editors need, as paths relative to it."""
    files, seen, todo = set(ALWAYS), set(), ["vs/editor/editor.main", "vs/nls.messages-loader"]
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        path = vs / (module[len("vs/") :] + ".js")
        if not path.is_file():
            raise SystemExit(f"missing module {module}")
        files.add(str(path.relative_to(vs)))
        text = path.read_text(encoding="utf-8")
        for found in DEFINE.finditer(text):
            if found.group(1) != module:
                continue
            for dep in re.findall(r'"([^"]+)"', found.group(2)):
                if dep in ("require", "exports", "module"):
                    continue
                if dep.endswith("!"):
                    dep = dep[:-1]
                todo.append(_resolve(module, dep) if dep.startswith(".") else dep)
        for rel in LAZY.findall(text):
            name = _resolve(module, rel)
            if name.rsplit("/", 1)[-1].startswith(KEEP_LAZY):
                todo.append(name)
        for rel in TO_URL.findall(text):
            target = (path.parent / rel).resolve().relative_to(vs.resolve())
            if not target.name.startswith(DROP_ASSETS):
                files.add(str(target))
    return sorted(files)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("package", type=Path, help="the unpacked npm package folder (package/)")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "app" / "static" / "vendor" / "monaco")
    args = parser.parse_args(argv)
    vs = args.package / "min" / "vs"
    if not (vs / "loader.js").is_file():
        raise SystemExit(f"{vs} is not the AMD build of monaco-editor")
    files = needed(vs)
    if args.out.exists():
        shutil.rmtree(args.out)
    for rel in files:
        target = args.out / "vs" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(vs / rel, target)
    licenses = args.out.parent / "licenses"
    shutil.copyfile(args.package / "LICENSE", licenses / "monaco-LICENSE.txt")
    shutil.copyfile(args.package / "ThirdPartyNotices.txt", licenses / "monaco-ThirdPartyNotices.txt")
    size = sum((args.out / "vs" / rel).stat().st_size for rel in files)
    version = re.search(r'"version":\s*"([^"]+)"', (args.package / "package.json").read_text(encoding="utf-8"))
    print(f"monaco-editor {version.group(1) if version else '?'}: {len(files)} files, {size / 1e6:.2f} MB -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
