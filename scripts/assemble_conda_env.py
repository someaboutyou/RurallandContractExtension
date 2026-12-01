# -*- coding: utf-8 -*-
"""conda 环境手工解包器（Windows 上组装 linux-64 环境专用）。

背景：micromamba 跨平台创建 linux-64 环境时，解包阶段要物化包内的
symlink（如 libstdc++.so -> libstdc++.so.6），Windows 无符号链接权限会
大面积失败。本脚本把 symlink 一律转为**文件复制**（对运行无影响，
且对 Windows->Linux 的 tar 迁移更稳）。

输入：micromamba create --dry-run --json 的输出（actions.FETCH 的 URL 清单）
流程：下载 .conda/.tar.bz2 -> 流式解包到指定 prefix（跳过 info/）->
      全局第二遍把 symlink/hardlink 项按前缀内已有文件复制落盘。

用法：python assemble_conda_env.py --plan pg-dryrun.json --prefix E:/.../postgresql
"""

from __future__ import annotations

import argparse
import bz2
import io
import json
import shutil
import stat
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen, Request

import zstandard


def fetch_entry_url(entry: dict) -> tuple[str, str]:
    """返回 (url, 文件名)。"""
    url = entry.get("url")
    if not url:
        base = entry["channel"].rstrip("/") + "/" + entry["subdir"] + "/" + entry["fn"]
        url = base
    fn = entry.get("fn") or url.rsplit("/", 1)[-1]
    return url, fn


def download(url: str, dest: Path, size: int | None) -> None:
    if dest.exists() and (size is None or dest.stat().st_size == size):
        print(f"  cached: {dest.name}")
        return
    print(f"  GET {url}")
    req = Request(url, headers={"User-Agent": "assemble-conda-env/1.0"})
    with urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)
    if size is not None and dest.stat().st_size != size:
        raise RuntimeError(f"size mismatch for {dest.name}: {dest.stat().st_size} != {size}")


def open_pkg_stream(pkg_file: Path):
    """返回 tarfile.Reader（流式）。支持 .conda（zip 含 pkg-*.tar.zst）与 .tar.bz2。"""
    if pkg_file.suffix == ".conda":
        zf = zipfile.ZipFile(pkg_file)
        pkg_members = [n for n in zf.namelist() if n.startswith("pkg-")]
        if not pkg_members:
            raise RuntimeError(f"no pkg-* member in {pkg_file.name}")
        raw = zf.open(pkg_members[0])
        dctx = zstandard.ZstdDecompressor()
        reader = dctx.stream_reader(raw)
        return tarfile.open(fileobj=reader, mode="r|"), zf
    # 老 .tar.bz2（⛔ 流式模式必须显式 'r|bz2'，裸 'r|' 会报 invalid header）
    return tarfile.open(pkg_file, mode="r|bz2"), None


def extract_prefix(pkg_file: Path, prefix: Path):
    """第一遍：只落盘目录与普通文件，symlink/hardlink 记下来。"""
    links: list[tuple[PurePosixPath, str, str]] = []  # (成员路径, 目标, 类型)
    tf, zf = open_pkg_stream(pkg_file)
    try:
        for m in tf:
            if m.name.startswith("info/"):
                continue
            dest = prefix / m.name
            if m.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif m.issym() or m.islnk():
                links.append((PurePosixPath(m.name), m.linkname, "sym" if m.issym() else "lnk"))
            elif m.isreg():
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                if src is None:
                    raise RuntimeError(f"cannot read {m.name} in {pkg_file.name}")
                with open(dest, "wb") as f:
                    shutil.copyfileobj(src, f)
                mode = m.mode & 0o7777
                if mode & 0o111:  # 可执行位
                    try:
                        dest.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
                    except OSError:
                        pass
            # 设备/管道等：跳过
    finally:
        tf.close()
        if zf is not None:
            zf.close()
    return links


def resolve_links(links, prefix: Path, pkg_name: str):
    """第二遍：symlink/hardlink -> 复制目标文件。

    链式指向（a -> b -> c 真实文件）需要多轮收敛：每轮只复制目标已
    落盘的项，直到无可推进或全部完成。
    """
    copied = 0
    pending = list(links)
    for _round in range(8):
        if not pending:
            break
        progressed = False
        still = []
        for member, target, kind in pending:
            dest = prefix / member
            dest.parent.mkdir(parents=True, exist_ok=True)
            if target.startswith("/"):
                src = prefix / target.lstrip("/")
            else:
                src = dest.parent
                for part in target.split("/"):
                    if part == "..":
                        src = src.parent
                    elif part == ".":
                        pass
                    else:
                        src = src / part
            if src.is_file():
                shutil.copyfile(src, dest)
                copied += 1
                progressed = True
            else:
                still.append((member, target, kind))
        pending = still
        if not progressed:
            break
    for member, target, kind in pending:
        marker = Path(str(prefix / member) + ".MISSING-LINK")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{kind}: {target}\n", encoding="utf-8")
    missing = len(pending)
    print(f"  [{pkg_name}] links copied={copied} missing={missing}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="micromamba --dry-run --json 输出文件")
    ap.add_argument("--prefix", required=True)
    ap.add_argument("--cache", default=None, help="包缓存目录（默认 prefix 同级 conda-pkgs）")
    args = ap.parse_args()

    plan = json.load(open(args.plan, encoding="utf-8"))
    entries = plan["actions"]["FETCH"]
    prefix = Path(args.prefix).resolve()
    cache = Path(args.cache).resolve() if args.cache else prefix.parent / "conda-pkgs"
    cache.mkdir(parents=True, exist_ok=True)
    prefix.mkdir(parents=True, exist_ok=True)

    files = []
    for e in entries:
        url, fn = fetch_entry_url(e)
        dest = cache / fn
        download(url, dest, e.get("size"))
        files.append((dest, e.get("name", fn)))

    print(f"downloaded {len(files)} packages; extracting...")
    all_links = []
    for dest, name in files:
        print(f"  extract: {dest.name}")
        all_links.extend(extract_prefix(dest, prefix))

    print(f"resolving {len(all_links)} link entries...")
    resolve_links(all_links, prefix, "env")

    n = sum(1 for _ in prefix.rglob("*"))
    print(f"done. prefix={prefix} entries={n}")


if __name__ == "__main__":
    main()
