#!/usr/bin/env python3
#
# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

"""Generate the LICENSE and NOTICE shipped in Comet's main and sources JARs.

    cargo install cargo-about --version 0.9.3 --locked --features cli
    cargo fetch --locked --manifest-path native/Cargo.toml
    dev/generate-binary-license.py           # refresh both files
    dev/generate-binary-license.py --check   # verify both files without writing them

The inventory is the union of the default libcomet dependency graphs for Linux amd64
and arm64, resolved with Cargo.lock. Cargo-about reads the packaged crate licenses.
Vendored license files and notices that it cannot discover are handled explicitly.
"""

import argparse
import difflib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ROOT / "dev/licenses"
RULE = "\n" + "-" * 80 + "\n\n"
TARGETS = ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu")
CARGO_ABOUT_VERSION = "cargo-about 0.9.3"

# Cargo-about can extract just one opinion from a file with several license texts.
WHOLE_FILES = {
    "aws-lc-rs": ("LICENSE",),
    "aws-lc-sys": ("LICENSE",),
    "brotli-decompressor": ("LICENSE",),
    "chrono-tz": ("LICENSE",),
    "libm": ("LICENSE.txt",),
    "ring": ("LICENSE", "LICENSE-BoringSSL", "LICENSE-other-bits"),
    "zstd-sys": ("LICENSE",),
}

# Cargo-about reads the crate license, which can differ from the code or data it vendors.
VENDORED_FILES = {
    "arrow-array": ("LICENSE-MIT",),
    "chrono-tz": ("tz/LICENSE",),
    "liblzma-sys": ("xz/COPYING.0BSD",),
    "tikv-jemalloc-sys": ("jemalloc/COPYING",),
    "zstd-sys": ("zstd/LICENSE",),
}

# These versions were published without the license file from their source repository.
REPOSITORY_FILES = {
    ("alloc-stdlib", "2.0.4"): "alloc-stdlib-LICENSE.txt",
    ("base64-simd", "0.8.0"): "simd-LICENSE.txt",
    ("vsimd", "0.8.0"): "simd-LICENSE.txt",
}


def cargo(*args):
    result = subprocess.run(["cargo", *args], cwd=ROOT / "native", capture_output=True, text=True)
    if result.returncode:
        sys.exit(f"cargo {args[0]} failed:\n{result.stderr}")
    return result.stdout


def dependency_licenses():
    if cargo("about", "--version").strip() != CARGO_ABOUT_VERSION:
        sys.exit(f"Install {CARGO_ABOUT_VERSION} with the command in this script's help.")
    about = json.loads(cargo(
        "about", "generate", "--frozen", "--fail", "--format", "json",
        "--manifest-path", str(ROOT / "native/core/Cargo.toml"),
        "--config", str(LICENSES / "about.toml"),
        *(arg for target in TARGETS for arg in ("--target", target))))
    linked = set()
    for target in TARGETS:
        tree = cargo("tree", "--frozen", "-p", "datafusion-comet", "-e", "normal",
                     "--target", target, "--prefix", "none", "--format", "{p}")
        linked.update(tuple(line.split()[:2]) for line in tree.splitlines() if line)
    packages = (crate["package"] for crate in about["crates"])
    scanned = {(p["name"], "v" + p["version"]) for p in packages}
    if linked != scanned:
        for message, packages in [("Missing from cargo-about", linked - scanned),
                                  ("Unexpected in cargo-about", scanned - linked)]:
            for name, version in sorted(packages):
                print(f"{message}: {name} {version}", file=sys.stderr)
        sys.exit("Cargo and cargo-about disagree on the libcomet dependency graph.")
    return about


def package_label(package):
    return f"{package['name']} {package['version']}"


def directory(package):
    return Path(package["manifest_path"]).parent


def read_text(path):
    return normalize(path.read_text(encoding="utf-8"))


def normalize(text):
    return "\n".join(line.rstrip() for line in text.splitlines()).rstrip("\n") + "\n"


def crate_list(names):
    return "".join(f"  - {name}\n" for name in sorted(set(names)))


def bundled_zstd_headers(package):
    # The xxHash BSD terms are in zstd/LICENSE. The dictionary builder has its own MIT terms.
    for path in ("zstd/lib/common/xxhash.h", "zstd/lib/dictBuilder/divsufsort.c"):
        text = read_text(directory(package) / path)
        header, separator, _ = text.partition("*/")
        if not separator or not header.startswith("/*") or "Copyright" not in header:
            sys.exit(f"Review the copyright header for {package_label(package)}: {path}")
        yield f"{package_label(package)} — {path}:\n\n{header}{separator}\n"


def native_sections(about):
    apache_terms = read_text(ROOT / "LICENSE.txt").partition("-" * 80)[0].split()
    apache = []
    others = {}
    for entry in about["licenses"]:
        packages = [used["crate"] for used in entry["used_by"]
                    if used["crate"]["name"] not in WHOLE_FILES and
                    (used["crate"]["name"], used["crate"]["version"]) not in REPOSITORY_FILES]
        if not packages:
            continue
        names = [package_label(package) for package in packages]
        text = normalize(entry["text"])
        if entry["id"] == "Apache-2.0" and (entry["source_path"] is None or
                                          text.split() == apache_terms):
            apache.extend(names)
            continue
        note = ""
        if entry["source_path"] is None and entry["id"] != "Apache-2.0":
            note = "".join(
                f"{package_label(package)} authors: {', '.join(package['authors'])}.\n"
                for package in sorted(packages, key=package_label) if package["authors"])
        key = (entry["id"], entry["name"], note, text)
        others.setdefault(key, []).extend(names)

    yield ("Native dependencies of libcomet for the Linux release targets\n"
           "Generated by dev/generate-binary-license.py from native/Cargo.lock.\n\n"
           "Packages under the Apache License 2.0 above:\n\n" + crate_list(apache))

    for (license_id, name, note, text), names in sorted(
            others.items(), key=lambda item: (item[0][0], sorted(set(item[1])), item[0])):
        yield (f"{name} ({license_id}):\n\n{crate_list(names)}\n"
               + (note + "\n" if note else "") + text)

    for package in sorted((entry["package"] for entry in about["crates"]), key=package_label):
        name = package["name"]
        label = package_label(package)
        for path in WHOLE_FILES.get(name, ()) + VENDORED_FILES.get(name, ()):
            yield f"{label} — {path}:\n\n" + read_text(directory(package) / path)
        if name == "zstd-sys":
            yield from bundled_zstd_headers(package)
        if path := REPOSITORY_FILES.get((name, package["version"])):
            yield f"{label} — upstream license:\n\n" + read_text(LICENSES / "crates" / path)


def generate_notice(about):
    notices = {}
    for crate in about["crates"]:
        package = crate["package"]
        if package["source"] is None:
            continue
        for path in sorted(directory(package).glob("NOTICE*")):
            if path.is_file():
                notices.setdefault(read_text(path), []).append(package_label(package))
    parts = [read_text(ROOT / "NOTICE.txt"), read_text(LICENSES / "NOTICE-binary-bundled.txt")]
    for text, names in sorted(notices.items(), key=lambda item: (sorted(item[1]), item[0])):
        parts.append("Notice from:\n" + crate_list(names) + "\n" + text)
    return RULE.join(parts)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare both generated files")
    args = parser.parse_args()
    about = dependency_licenses()
    license_parts = [read_text(ROOT / "LICENSE.txt"), read_text(LICENSES / "LICENSE-binary-jvm.txt")]
    license_parts.extend(native_sections(about))
    files = {"LICENSE-binary.txt": RULE.join(license_parts),
             "NOTICE-binary.txt": generate_notice(about)}
    stale = False
    for name, generated in files.items():
        path = LICENSES / name
        encoded = generated.encode("utf-8")
        if not args.check:
            path.write_bytes(encoded)
        elif not path.exists() or path.read_bytes() != encoded:
            current = read_text(path) if path.exists() else ""
            sys.stdout.writelines(difflib.unified_diff(
                current.splitlines(keepends=True), generated.splitlines(keepends=True),
                str(path.relative_to(ROOT)), "generated"))
            stale = True
    if stale:
        sys.exit("The binary LICENSE or NOTICE is out of date. "
                 "Run dev/generate-binary-license.py.")


if __name__ == "__main__":
    main()
