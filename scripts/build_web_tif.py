# -*- coding: utf-8 -*-
"""TIF 金字塔转换工具：把普通（或外挂 .ovr 金字塔）的 GeoTIFF 转成
"内嵌金字塔 + DEFLATE 压缩"的浏览器友好版本。

浏览器端（ol/source/GeoTIFF / geotiff.js）只认 TIF 文件内部的内嵌 IFD 金字塔，
GDAL 外挂的 .ovr 读不到——外挂金字塔对前端叠加功能等于没有。
本工具用 bundled Python 的 rasterio：
  1. 修 PROJ_LIB/GDAL_DATA 指向 rasterio 自带数据（避开 PostGIS 旧 proj.db，
     否则 CRS 识别不出 EPSG 码，转换后 ProjectedCSTypeGeoKey 丢失）；
  2. 按 EPSG 码重写 CRS（标准 geokey）；
  3. 分块重写 + DEFLATE 无损压缩 + 重建内嵌金字塔。

用法：
  python build_web_tif.py <SRC.tif> [DST.tif]
DST 缺省 = 与 SRC 同目录的 <SRC 文件名>_web.tif。

进度以「PROGRESS nn%」行输出；结束输出「TIF_DONE <dst>」，供控制中心解析。
退出码：0 成功；2 输入/参数问题；3 转换失败。
"""
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except AttributeError:
    pass


def fail(code, message):
    print("错误：" + message, flush=True)
    sys.exit(code)


def locate_rasterio_data():
    """PROJ_LIB/GDAL_DATA 指向 rasterio 包内自带数据。

    ⛔ 不修的话 bundled GDAL 可能找到 PostGIS 的旧 proj.db（版本过低），
    CRS 识别不出 EPSG 码 → 转换产物丢 ProjectedCSTypeGeoKey，前端报「坐标系（未知）」。
    ⛔ 必须在 import rasterio 之前设好：GDAL/PROJ DLL 加载时即固化数据路径，
    先 import 再改 os.environ 为时已晚（实测会撞上 PostGIS 旧 proj.db）。
    因此这里用 find_spec 定位包目录，不触发模块加载。
    """
    import importlib.util
    spec = importlib.util.find_spec("rasterio")
    if spec is None or not spec.origin:
        return
    pkg_dir = os.path.dirname(spec.origin)
    proj_dir = os.path.join(pkg_dir, "proj_data")
    gdal_dir = os.path.join(pkg_dir, "gdal_data")
    if os.path.isdir(proj_dir):
        os.environ["PROJ_LIB"] = proj_dir
        os.environ["PROJ_DATA"] = proj_dir
    if os.path.isdir(gdal_dir):
        os.environ["GDAL_DATA"] = gdal_dir


def overview_factors(width, height):
    """自动算金字塔级数：每级 /2，最小一级边长不小于 256px，最多 8 级。"""
    factors = []
    f = 2
    while min(width, height) // f >= 256 and len(factors) < 8:
        factors.append(f)
        f *= 2
    return factors


# CGCS2000 高斯克吕格 EPSG 码表（自 rasterio 自带 proj.db 实测枚举，勿凭记忆改动）：
#   6 度 带号前缀：zone 13-23 → 4491-4501（x_0 = zone*1e6 + 500000，CM = zone*6 - 3）
#   6 度 中央经线：CM 75E-135E → 4502-4512（x_0 = 500000）
#   3 度 带号前缀：zone 25-45 → 4513-4533（x_0 = zone*1e6 + 500000，CM = zone*3）
#   3 度 中央经线：CM 75E-135E → 4534-4554（x_0 = 500000）
_GK_EPSG = {}
for _zone in range(13, 24):
    _GK_EPSG[(6, _zone, True)] = 4491 + (_zone - 13)
for _i in range(11):
    _GK_EPSG[(6, 13 + _i, False)] = 4502 + _i
for _zone in range(25, 46):
    _GK_EPSG[(3, _zone, True)] = 4513 + (_zone - 25)
for _i in range(21):
    _GK_EPSG[(3, 25 + _i, False)] = 4534 + _i


def infer_cgcs2000_gk_epsg(crs):
    """to_epsg() 匹配失败时的兜底：按投影参数推断 CGCS2000 高斯克吕格 EPSG 码。

    适用场景：GeoTIFF 里存的是 ESRI 风格 WKT，PROJCS 无 AUTHORITY 码，
    to_epsg() 返回 None，但 lon_0/x_0 参数完整。
    返回前用 EPSG 定义逐项核对投影参数（proj/lat_0/lon_0/k/x_0/y_0/椭球），
    且要求 WKT 明确是 CGCS2000 —— 避免把西安 80 误标成 CGCS2000。
    匹配不了返回 None，由调用方走原报错。
    """
    try:
        d = dict(crs.to_dict())
        wkt = crs.to_wkt()
    except Exception:
        return None
    if d.get("proj") != "tmerc" or not any(
        s in wkt for s in ("CGCS2000", "China Geodetic Coordinate System 2000", "China_2000")
    ):
        return None
    try:
        lon_0 = float(d["lon_0"])
        x_0 = float(d.get("x_0") or 0)
        if float(d.get("lat_0") or 0) != 0:
            return None
    except (KeyError, TypeError, ValueError):
        return None

    code = None
    # 中央经线公式：3 度带 CM = zone*3；6 度带 CM = zone*6 - 3。
    # 6 度/3 度的「中央经线无前缀」变体（x_0=500000）投影参数完全相同，天然歧义；
    # EPSG 命名规律：3 度系列名称含 "3-degree"，6 度系列（zone/CM 两种）不含 —— 以此消歧。
    m = re.search(r'PROJCS\[\"([^\"]+)\"', wkt)
    wkt_name = m.group(1) if m else ""
    for step in ((3,) if "3-degree" in wkt_name else (6, 3)):
        # 6 度带 CM = zone*6-3，lon_0=75/135 恰在 x.5 边界，须用 (lon_0+3)/6 取整避开银行家舍入
        zone = int(round(lon_0 / step)) if step == 3 else int(round((lon_0 + 3) / 6))
        cm = zone * step if step == 3 else zone * step - 3
        if abs(lon_0 - cm) > 1e-9:
            continue
        if abs(x_0 - (zone * 1000000 + 500000)) < 1e-6:
            code = _GK_EPSG.get((step, zone, True))
        elif abs(x_0 - 500000) < 1e-6:
            code = _GK_EPSG.get((step, zone, False))
        if code:
            break
    if not code:
        return None

    # 与 EPSG 定义核对投影参数（防同参数异基准的坐标系被误判）
    try:
        from rasterio.crs import CRS
        ref = dict(CRS.from_epsg(code).to_dict())
    except Exception:
        return None
    for key in ("lat_0", "lon_0", "x_0", "y_0"):
        if abs(float(d.get(key) or 0) - float(ref.get(key) or 0)) > 1e-6:
            return None
    k_src = float(d.get("k") or d.get("k_0") or 0)
    k_ref = float(ref.get("k") or ref.get("k_0") or 0)
    if abs(k_src - k_ref) > 1e-9:
        return None
    if (d.get("ellps") or None) != (ref.get("ellps") or None):
        a_src, rf_src = float(d.get("a") or 0), float(d.get("rf") or 0)
        a_ref, rf_ref = float(ref.get("a") or 0), float(ref.get("rf") or 0)
        if abs(a_src - a_ref) > 1e-6 or (rf_src and abs(rf_src - rf_ref) > 1e-9):
            return None
    return code


def main():
    if len(sys.argv) < 2:
        fail(2, "用法：python build_web_tif.py <SRC.tif> [DST.tif]")

    src_path = os.path.abspath(sys.argv[1])
    if not os.path.isfile(src_path):
        fail(2, "输入文件不存在：" + src_path)
    if not src_path.lower().endswith((".tif", ".tiff")):
        fail(2, "输入必须是 .tif/.tiff 文件：" + src_path)

    if len(sys.argv) >= 3:
        dst_path = os.path.abspath(sys.argv[2])
    else:
        stem, _ext = os.path.splitext(src_path)
        dst_path = stem + "_web.tif"
    if os.path.abspath(dst_path) == os.path.abspath(src_path):
        fail(2, "输出路径不能与输入相同（会覆盖原文件）。")

    locate_rasterio_data()

    import rasterio
    from rasterio.crs import CRS
    from rasterio.enums import Resampling

    t0 = time.time()
    print("输入：" + src_path, flush=True)
    print("输出：" + dst_path, flush=True)

    try:
        with rasterio.open(src_path) as src:
            width, height = src.width, src.height
            epsg = src.crs.to_epsg() if src.crs else None
            epsg_note = ""
            if not epsg and src.crs:
                epsg = infer_cgcs2000_gk_epsg(src.crs)
                if epsg:
                    epsg_note = "（WKT 缺 AUTHORITY 码，已按投影参数匹配 CGCS2000 高斯克吕格）"
            if not epsg:
                fail(2,
                     "无法把该影像的坐标系匹配到 EPSG 码（当前 CRS：%s）。\n"
                     "请先在 GIS 软件里确认坐标系后再转换。" % (str(src.crs)[:80] or "未定义"))
            factors = overview_factors(width, height)
            print("尺寸：%d x %d，%d 波段" % (width, height, src.count), flush=True)
            print("坐标系：EPSG:%d%s" % (epsg, epsg_note), flush=True)
            if src.overviews(1):
                print("提示：原文件已有内嵌金字塔 %s，将继续转换（重压缩）。" % src.overviews(1), flush=True)
            else:
                print("原文件无内嵌金字塔（或金字塔为外挂 .ovr），将重建。", flush=True)
            if os.path.exists(dst_path):
                print("提示：输出文件已存在，将覆盖。", flush=True)

            profile = src.profile.copy()
            profile.update(
                crs=CRS.from_epsg(epsg),
                driver="GTiff",
                tiled=True,
                compress="DEFLATE",
                num_threads="ALL_CPUS",
                BIGTIFF="IF_SAFER",
                blockxsize=512,
                blockysize=512,
            )

            with rasterio.open(dst_path, "w", **profile) as dst:
                windows = list(src.block_windows())
                total = max(len(windows), 1)
                last_pct = -1
                for i, (_key, window) in enumerate(windows):
                    dst.write(src.read(window=window), window=window)
                    pct = int((i + 1) * 100 / total)
                    if pct != last_pct and pct % 2 == 0:
                        last_pct = pct
                        print("PROGRESS %d%%（主图重写 %.0fs）" % (pct, time.time() - t0), flush=True)
                print("主图完成（%.0fs），重建金字塔 %s ..." % (time.time() - t0, factors), flush=True)
                if factors:
                    dst.build_overviews(factors, Resampling.nearest)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        # 转换失败时清掉半成品，避免留下损坏文件被误用
        try:
            if os.path.exists(dst_path):
                os.remove(dst_path)
        except OSError:
            pass
        fail(3, "转换失败：%s" % exc)

    with rasterio.open(dst_path) as dst:
        ov = dst.overviews(1)
        print("校验：金字塔级 %s，压缩 %s，EPSG:%s"
              % (ov, dst.compression, dst.crs.to_epsg()), flush=True)
        if not ov:
            fail(3, "校验失败：输出文件没有金字塔，请检查。")

    size_mb = os.path.getsize(dst_path) / 1048576
    print("转换完成：%.1f MB，耗时 %.1fs" % (size_mb, time.time() - t0), flush=True)
    print("TIF_DONE " + dst_path, flush=True)


if __name__ == "__main__":
    main()
