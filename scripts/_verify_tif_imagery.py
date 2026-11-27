# -*- coding: utf-8 -*-
"""离线验证：服务器影像库接口（/api/v1/tif-imagery）。

- 用 TestClient 直连真实后端应用（真实 PG 15432），不占用 8000 端口、不影响运行中的服务；
- bootstrap（lifespan）会顺带把新表 tif_imagery 建出来；
- 验证：登录 → 列表（自动扫描）→ 上传 → 元信息 → Range 206 → 200 全量 → 删除。
- 测试影像用 runtime/.state/tif_test/shimage_crop_web.tif（12MB 内嵌金字塔 EPSG:4527）。

跑法：runtime/windows/python/python.exe scripts/_verify_tif_imagery.py
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DATABASE_PORT", "15432")
# 真实 DB 凭据在 runtime.env（start-all 启动时注入后端进程环境）；离线跑要手动灌入
_ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"
if _ENV_PATH.is_file():
    for line in _ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
os.environ.setdefault("PYTEST_CURRENT_TEST", "offline-verify")  # 避免某些库断言环境

TIF = ROOT / "runtime" / ".state" / "tif_test" / "shimage_crop_web.tif"
RESULT: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULT.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""))


def main() -> int:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        # 1. 登录拿 token
        resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin123456"})
        check("登录", resp.status_code == 200 and resp.json().get("data", {}).get("access_token"),
              f"status={resp.status_code}")
        token = resp.json()["data"]["access_token"]
        headers = {"Authorization": "Bearer " + token}

        # 2. 列表（自动扫描）
        resp = client.get("/api/v1/tif-imagery", headers=headers)
        check("列表接口", resp.status_code == 200 and isinstance(resp.json().get("data"), list),
              f"status={resp.status_code} count={len(resp.json().get('data', []))}")

        # 3. 上传
        with TIF.open("rb") as fh:
            resp = client.post(
                "/api/v1/tif-imagery/upload",
                headers=headers,
                files={"file": (TIF.name, fh, "image/tiff")},
            )
        body = resp.json().get("data", {})
        check("上传", resp.status_code == 201 and body.get("id"), f"status={resp.status_code} epsg={body.get('epsg')}")
        check("元信息解析", body.get("epsg") == 4527 and body.get("hasOverviews") is True,
              f"epsg={body.get('epsg')} overviews={body.get('overviewLevels')} size={body.get('sizeBytes')}")
        imagery_id = body["id"]

        # 4. 文件下载：带 Range → 206
        resp = client.get(f"/api/v1/tif-imagery/{imagery_id}/file", headers={"Range": "bytes=0-99"})
        ok206 = resp.status_code == 206 and len(resp.content) == 100
        check("Range 206", ok206,
              f"status={resp.status_code} len={len(resp.content)} cr={resp.headers.get('content-range')}")
        check("Accept-Ranges 头", resp.headers.get("accept-ranges") == "bytes")

        # 5. 全量下载 → 200 + 大小一致
        resp = client.get(f"/api/v1/tif-imagery/{imagery_id}/file")
        check("全量 200", resp.status_code == 200 and len(resp.content) == body["sizeBytes"],
              f"status={resp.status_code} len={len(resp.content)} expect={body['sizeBytes']}")

        # 6. 文件接口免鉴权（geotiff.js 无法带 token）
        resp = client.get(f"/api/v1/tif-imagery/{imagery_id}/file", headers={"Range": "bytes=0-9"})
        check("文件免鉴权", resp.status_code == 206, f"status={resp.status_code}")

        # 7. 无 token 列表 → 401
        resp = client.get("/api/v1/tif-imagery")
        check("列表需登录", resp.status_code == 401, f"status={resp.status_code}")

        # 8. 删除 → 204，再取文件 → 404
        resp = client.delete(f"/api/v1/tif-imagery/{imagery_id}", headers=headers)
        check("删除", resp.status_code == 204, f"status={resp.status_code}")
        resp = client.get(f"/api/v1/tif-imagery/{imagery_id}/file")
        check("删后 404", resp.status_code == 404, f"status={resp.status_code}")

    failed = [item for item in RESULT if not item[1]]
    print(f"\n{len(RESULT) - len(failed)}/{len(RESULT)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
