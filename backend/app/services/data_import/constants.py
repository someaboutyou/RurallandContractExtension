"""Static configuration: field maps, layer metadata, and template definitions."""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Field maps – CSV column name → canonical field
# ---------------------------------------------------------------------------

CBF_FIELD_MAP: dict[str, list[str]] = {
    "cbfbm": ["cbfbm", "\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393", "code"],
    "region_code": ["region_code", "\u2558\u2553\u252c\u03a3\u2567\u255e\u255c\u2557\u2553\u00b7\u2550\u0393", "regionCode"],
    "region_name": ["region_name", "\u2558\u2553\u252c\u03a3\u2567\u255e\u255c\u2557\u2553\u00b7\u2556\u2552", "regionName"],
    "cbflx": ["cbflx", "\u93f8\u2568\u2553\u00b7\u2569\u2556\u2563\u256a", "typeCode"],
    "cbfmc": ["cbfmc", "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2552\u256c", "\u93f8\u2568\u2553\u00b7\u255c\u255a\uff09\u2567\u256a\u2556\u2552", "name"],
    "cbfzjlx": ["cbfzjlx", "\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a", "\u93f8\u2568\u2553\u00b7\u255c\u255a\uff09\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a", "idType"],
    "cbfzjhm": ["cbfzjhm", "\u255a\u00d7\u255d\u2553\u2551\u2567\u252c", "\u93f8\u2568\u2553\u00b7\u255c\u255a\uff09\u255a\u00d7\u255d\u2553\u2551\u2567\u252c", "idNo"],
    "cbfdz": ["cbfdz", "\u256c\u255d\u255c\u2557\u2554\u2562\u256c\u2562\u2592\u2553\u2591\u2553\u2552\u255c\u2550", "address"],
    "yzbm": ["yzbm", "\u2553\u2550\u255e\u2565\u255e\u2562\u2550\u0393", "postcode"],
    "lxdh": ["lxdh", "\u255c\u2552\u2553\u2564\u256a\u253c\u2553\u2562\u2591\u252c\u2524", "mobile"],
    "cbfcysl": ["cbfcysl", "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2554\u2558\u2553\u2568\u2553\u2591\u2550\u2564", "\u2554\u2555\u252c\u2555\u2558\u2553\u2568\u2553\u2591\u2550\u2564", "memberCount"],
    "cbfdcrq": ["cbfdcrq", "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u2569\u252c\u2555\u2551", "surveyDate"],
    "cbfdcy": ["cbfdcy", "\u256c\u255d\u255c\u2557\u2554\u2562\u256c\u2562\u2593\u2557\u2559\u2565\u2566\u256b\u2553\u2592", "surveyorName"],
    "cbfdcjs": ["cbfdcjs", "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u255f\u2552\u00b7\u2553\u2568", "surveyNote"],
    "gsjs": ["gsjs", "\u2558\u2524\u2569\u2552\u2592\u25a0\u2567\u252c\u2592\u2552\u2568\u2556\u2553\u255e", "publicNoticeNote"],
    "gsjsr": ["gsjsr", "\u255c\u2555\u2553\u255e\u255f\u2552\u2551\u255c\u2553\u2568\u2553\u2552\u00b7", "publicNoticeRecorder"],
    "gsshrq": ["gsshrq", "\u2558\u2524\u2569\u2552\u2592\u25a0\u2567\u2559\u2557\u2551\u252c\u2551\u255c\u2569\u255a\u2569", "publicNoticeReviewDate"],
    "gsshr": ["gsshr", "\u255c\u2555\u2553\u255e\u2567\u2591\u2567\u2560\u2553\u2568\u2553\u2552\u00b7", "publicNoticeReviewer"],
    "group_region_code": ["group_region_code", "\u256c\u255d\u255f\u2592\u255f\u2592\u2567\u2554\u255e\u2559\u2558\u25a0\u2563\u256a\u2550\u0393", "groupRegionCode"],
    "group_region_name": ["group_region_name", "\u256c\u255d\u255f\u2592\u255f\u2592\u2567\u2554\u255e\u2559\u2558\u25a0\u2563\u256a\u2556\u2552", "groupRegionName"],
}

MEMBER_FIELD_MAP: dict[str, list[str]] = {
    "cbfbm": ["cbfbm", "\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393", "contractorCode"],
    "cyxm": ["cyxm", "\u256c\u255d\u2558\u2552\u2592\u2553\u2553\u2557\u2553\u2555\u256c\u256b\u2593", "\u255f\u2559\u255c\u2524\u2569\u255e", "name"],
    "cyzjlx": ["cyzjlx", "\u2562\u2553\u2553\u2550\u2569\u2552\u2559\u255c\u2553\u2550\u255f\u2592", "idType"],
    "cyzjhm": ["cyzjhm", "\u2562\u2553\u2553\u2550\u2569\u2552\u2559\u255c\u2557\u2563\u252c", "\u254a\u2551\u253c\u253c\u255f\u2563\u2562\u2550\u255f\u2592", "idNo"],
    "cyxb": ["cyxb", "\u256c\u2550\u256c\u2591\u2569\u2554", "gender"],
    "yhzgx": ["yhzgx", "\u2553\u2568\u2558\u2559\u2553\u2568\u256b\u2551\u2553\u2552", "relationToHead"],
    "cybz": ["cybz", "\u256c\u255d\u2558\u2552\u2592\u2553\u2553\u2557\u2554\u256b\u255c\u2553\u2591\u2558\u2556\u256c\u2554", "\u2554\u256b\u255c\u2553\u2591\u2558\u2556\u2550\u0393", "noteCode"],
    "sfgyr": ["sfgyr", "\u2554\u2569\u2551\u2554\u2555\u255c\u256a\u2553\u2568\u2553\u2552\u00b7", "isCoOwner"],
    "cybzsm": ["cybzsm", "\u256c\u255d\u2558\u2552\u2592\u2553\u2553\u2557\u2554\u256b\u255c\u2553\u2591\u2558\u2556\u2562\u2558\u255f\u2559", "\u2554\u256b\u255c\u2553\u2591\u2558\u2556\u2562\u2558\u255f\u2559", "note"],
}

FBF_FIELD_MAP: dict[str, list[str]] = {
    "fbfbm": ["fbfbm", "FBFBM", "code"],
    "fbfmc": ["fbfmc", "FBFMC", "name"],
    "fbffzrxm": ["fbffzrxm", "FBFFZRXM", "ownerName"],
    "fzrzjlx": ["fzrzjlx", "FZRZJLX", "ownerIdType"],
    "fzrzjhm": ["fzrzjhm", "FZRZJHM", "ownerIdNo"],
    "lxdh": ["lxdh", "LXDH", "mobile"],
    "fbfdz": ["fbfdz", "FBFDZ", "address"],
    "yzbm": ["yzbm", "YZBM", "postcode"],
    "fbfdcy": ["fbfdcy", "FBFDCY", "surveyorName"],
    "fbfdcrq": ["fbfdcrq", "FBFDCRQ", "surveyDate"],
    "fbfdcjs": ["fbfdcjs", "FBFDCJS", "notes"],
    "region_code": ["region_code", "REGION_CODE", "regionCode"],
    "region_name": ["region_name", "REGION_NAME", "regionName"],
}

CBDKXX_FIELD_MAP: dict[str, list[str]] = {
    "dkbm": ["dkbm", "DKBM"],
    "fbfbm": ["fbfbm", "FBFBM"],
    "cbfbm": ["cbfbm", "CBFBM"],
    "cbjyqqdfs": ["cbjyqqdfs", "CBJYQQDFS"],
    "htmj": ["htmj", "HTMJ"],
    "cbhtbm": ["cbhtbm", "CBHTBM"],
    "lzhtbm": ["lzhtbm", "LZHTBM"],
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "yhtmj": ["yhtmj", "YHTMJ"],
    "htmjm": ["htmjm", "HTMJM"],
    "yhtmjm": ["yhtmjm", "YHTMJM"],
    "sfqqqg": ["sfqqqg", "SFQQQG"],
    "region_code": ["region_code", "REGION_CODE", "regionCode"],
}

CBHT_FIELD_MAP: dict[str, list[str]] = {
    "cbhtbm": ["cbhtbm", "CBHTBM"],
    "ycbhtbm": ["ycbhtbm", "YCBHTBM"],
    "fbfbm": ["fbfbm", "FBFBM"],
    "cbfbm": ["cbfbm", "CBFBM"],
    "cbfs": ["cbfs", "CBFS"],
    "cbqxq": ["cbqxq", "CBQXQ"],
    "cbqxz": ["cbqxz", "CBQXZ"],
    "htzmj": ["htzmj", "HTZMJ"],
    "cbdkzs": ["cbdkzs", "CBDKZS"],
    "qdsj": ["qdsj", "QDSJ"],
    "htzmjm": ["htzmjm", "HTZMJM"],
    "yhtzmj": ["yhtzmj", "YHTZMJ"],
    "yhtzmjm": ["yhtzmjm", "YHTZMJM"],
}

# 国标包 JZD/JZX shp 的属性补充映射（仅取库内有落点的属性；
# 点位与点号由 DK 图形推导，见 gb_package.derive_and_enrich_boundaries）
# 2026-11-25 补 NY/T 2539 表A.11/A.12 要素列：bsm/ysdm/jzdlx、bsm/ysdm/jxxz/jzxh
JZD_ATTR_FIELD_MAP: dict[str, list[str]] = {
    "jzdh": ["jzdh", "JZDH"],
    "jblx": ["jblx", "JBLX"],
    "jzdlx": ["jzdlx", "JZDLX"],
    "bsm": ["bsm", "BSM"],
    "ysdm": ["ysdm", "YSDM"],
    "dkbm": ["dkbm", "DKBM"],
}

JZX_ATTR_FIELD_MAP: dict[str, list[str]] = {
    "qjzdh": ["qjzdh", "QJZDH"],
    "zdjzdh": ["zdjzdh", "ZJZDH"],
    "jzxlb": ["jzxlb", "JZXLB"],
    "jzxwz": ["jzxwz", "JZXWZ"],
    "jzxsm": ["jzxsm", "JZXSM"],
    "jzxz": ["jzxz", "JXXZ"],
    "jzxh": ["jzxh", "JZXH"],
    "bsm": ["bsm", "BSM"],
    "ysdm": ["ysdm", "YSDM"],
    "dkbm": ["dkbm", "DKBM"],
}


DK_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"],
    "ysdm": ["ysdm", "YSDM"],
    "dkbm": ["dkbm", "DKBM"],
    "dkmc": ["dkmc", "DKMC"],
    "syqxz": ["syqxz", "SYQXZ"],
    "dklb": ["dklb", "DKLB"],
    "tdlylx": ["tdlylx", "TDLYLX"],
    "dldj": ["dldj", "DLDJ"],
    "tdyt": ["tdyt", "TDYT"],
    "sfjbnt": ["sfjbnt", "SFJBNT"],
    "scmj": ["scmj", "SCMJ"],
    "dkdz": ["dkdz", "DKDZ"],
    "dkxz": ["dkxz", "DKXZ"],
    "dknz": ["dknz", "DKNZ"],
    "dkbz": ["dkbz", "DKBZ"],
    "dkbzxx": ["dkbzxx", "DKBZXX"],
    "zjrxm": ["zjrxm", "ZJRXM"],
    "region_code": ["region_code", "REGION_CODE", "regionCode"],
}

# ---------------------------------------------------------------------------
# NY/T 2539 规范补齐表字段映射（2026-11-25，附录 A/B 逐字段转录）
# ---------------------------------------------------------------------------

LZHT_FIELD_MAP: dict[str, list[str]] = {
    "lzhtbm": ["lzhtbm", "LZHTBM"],
    "ycbhtbm": ["ycbhtbm", "YCBHTBM"],
    "cfbbm": ["cfbbm", "CFBBM", "cbfbm", "CBFBM"],
    "srfbm": ["srfbm", "SRFBM"],
    "lzfs": ["lzfs", "LZFS"],
    "lzqx": ["lzqx", "LZQX"],
    "lzqxksrq": ["lzqxksrq", "LZQXKSRQ"],
    "lzqxjsrq": ["lzqxjsrq", "LZQXJSRQ"],
    "lzmj": ["lzmj", "LZMJ"],
    "lzdks": ["lzdks", "LZDKS"],
    "lzqtdyt": ["lzqtdyt", "LZQTDYT"],
    "lzhtdyt": ["lzhtdyt", "LZHTDYT"],
    "lzjgsm": ["lzjgsm", "LZJGSM"],
    "htqdrq": ["htqdrq", "HTQDRQ"],
    "lzmjm": ["lzmjm", "LZMJM"],
}

CBJYQZDJB_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "fbfbm": ["fbfbm", "FBFBM"],
    "cbfbm": ["cbfbm", "CBFBM"],
    "cbfs": ["cbfs", "CBFS"],
    "cbqx": ["cbqx", "CBQX"],
    "cbqxq": ["cbqxq", "CBQXQ"],
    "cbqxz": ["cbqxz", "CBQXZ"],
    "cbjyqzlsh": ["cbjyqzlsh", "CBJYQZLSH"],
    "djbfj": ["djbfj", "DJBFJ"],
    "ycbjyqzlsh": ["ycbjyqzlsh", "YCBJYQZLSH"],
    "dbr": ["dbr", "DBR"],
    "djsj": ["djsj", "DJSJ"],
}

CBJYQZ_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "fzjg": ["fzjg", "FZJG"],
    "fzrq": ["fzrq", "FZRQ"],
    "qzsfly": ["qzsfly", "QZSFLY"],
    "qzlqrq": ["qzlqrq", "QZLQRQ"],
    "qzlqrxm": ["qzlqrxm", "QZLQRXM"],
    "qzlqrzjlx": ["qzlqrzjlx", "QZLQRZJLX"],
    "qzlqrzjhm": ["qzlqrzjhm", "QZLQRZJHM"],
}

CBJYQZ_QZBF_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "qzbfyy": ["qzbfyy", "QZBFYY"],
    "bfrq": ["bfrq", "BFRQ"],
    "qzbflqrq": ["qzbflqrq", "QZBFLQRQ"],
    "qzbflqrxm": ["qzbflqrxm", "QZBFLQRXM"],
    "bflqrzjlx": ["bflqrzjlx", "BFLQRZJLX"],
    "bflqrzjhm": ["bflqrzjhm", "BFLQRZJHM"],
}

CBJYQZ_QZHF_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "qzhfyy": ["qzhfyy", "QZHFYY"],
    "hfrq": ["hfrq", "HFRQ"],
    "qzhflqrq": ["qzhflqrq", "QZHFLQRQ"],
    "qzhflqrxm": ["qzhflqrxm", "QZHFLQRXM"],
    "hflqrzjlx": ["hflqrzjlx", "HFLQRZJLX"],
    "hflqrzjhm": ["hflqrzjhm", "HFLQRZJHM"],
}

CBJYQZ_QZZX_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "zxyy": ["zxyy", "ZXYY"],
    "zxrq": ["zxrq", "ZXRQ"],
}

QSLYZLFJ_FIELD_MAP: dict[str, list[str]] = {
    "cbjyqzbm": ["cbjyqzbm", "CBJYQZBM"],
    "zlfjbh": ["zlfjbh", "ZLFJBH"],
    "zlfjmc": ["zlfjmc", "ZLFJMC"],
    "zlfjrq": ["zlfjrq", "ZLFJRQ"],
}

# 空间层公共属性（BSM/YSDM）+ 各层专有属性；几何在行导入后写 Shape 列
KZD_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "kzdmc": ["kzdmc", "KZDMC"], "kzddh": ["kzddh", "KZDDH"],
    "kzdlx": ["kzdlx", "KZDLX"], "kzddj": ["kzddj", "KZDDJ"],
    "bslx": ["bslx", "BSLX"], "bzlx": ["bzlx", "BZLX"],
    "kzdzt": ["kzdzt", "KZDZT"], "dzj": ["dzj", "DZJ"],
    "x2000": ["x2000", "X2000"], "y2000": ["y2000", "Y2000"],
    "x80": ["x80", "X80"], "y80": ["y80", "Y80"],
}

XJXZQ_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "xzqdm": ["xzqdm", "XZQDM"], "xzqmc": ["xzqmc", "XZQMC"],
}

XJQY_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "xjqydm": ["xjqydm", "XJQYDM"], "xjqymc": ["xjqymc", "XJQYMC"],
}

CJQY_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "cjqydm": ["cjqydm", "CJQYDM"], "cjqymc": ["cjqymc", "CJQYMC"],
}

ZJQY_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "zjqydm": ["zjqydm", "ZJQYDM"], "zjqymc": ["zjqymc", "ZJQYMC"],
}

QYJX_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "jxlx": ["jxlx", "JXLX"], "jxxz": ["jxxz", "JXXZ"],
}

DZDW_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "dwmc": ["dwmc", "DWMC"], "bz": ["bz", "BZ"],
}

XZDW_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "dwmc": ["dwmc", "DWMC"], "cd": ["cd", "CD"], "kd": ["kd", "KD"],
    "bz": ["bz", "BZ"],
}

MZDW_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "dwmc": ["dwmc", "DWMC"], "mj": ["mj", "MJ"], "mjm": ["mjm", "MJM"],
    "bz": ["bz", "BZ"],
}

ZJ_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "zjnr": ["zjnr", "ZJNR"], "zt": ["zt", "ZT"], "yc": ["yc", "YC"],
    "bs": ["bs", "BS"], "xz": ["xz", "XZ"], "xhx": ["xhx", "XHX"],
    "kd": ["kd", "KD"], "gd": ["gd", "GD"], "jg": ["jg", "JG"],
    "zjdzxjxzb": ["zjdzxjxzb", "ZJDZXJXZB"], "zjdzxjyzb": ["zjdzxjyzb", "ZJDZXJYZB"],
    "zjfx": ["zjfx", "ZJFX"],
}

# JBNTBHQ shp 只取规范字段 + 常用三调字段，落 jbntbhq 表
JBNTBHQ_FIELD_MAP: dict[str, list[str]] = {
    "bsm": ["bsm", "BSM"], "ysdm": ["ysdm", "YSDM"],
    "bhqbh": ["bhqbh", "BHQBH"],
    "xzqdm": ["xzqdm", "XZQDM"], "xzqmc": ["xzqmc", "XZQMC"],
    "tbbh": ["tbbh", "TBBH", "yjjbnttbbh", "YJJBNTTBBH"],
    "dlbm": ["dlbm", "DLBM"], "dlmc": ["dlmc", "DLMC"],
    "jbntmj": ["jbntmj", "JBNTMJ", "yjjbntmj", "YJJBNTMJ"],
    "bz": ["bz", "BZ"],
}

FIELD_MAPS: dict[str, dict[str, list[str]]] = {
    "cbf": CBF_FIELD_MAP,
    "cbf_jtcy": MEMBER_FIELD_MAP,
    "fbf": FBF_FIELD_MAP,
    "cbdkxx": CBDKXX_FIELD_MAP,
    "cbht": CBHT_FIELD_MAP,
    "dk": DK_FIELD_MAP,
    "lzht": LZHT_FIELD_MAP,
    "cbjyqzdjb": CBJYQZDJB_FIELD_MAP,
    "cbjyqz": CBJYQZ_FIELD_MAP,
    "cbjyqz_qzbf": CBJYQZ_QZBF_FIELD_MAP,
    "cbjyqz_qzhf": CBJYQZ_QZHF_FIELD_MAP,
    "cbjyqz_qzzx": CBJYQZ_QZZX_FIELD_MAP,
    "qslyzlfj": QSLYZLFJ_FIELD_MAP,
    "kzd": KZD_FIELD_MAP,
    "xjxzq": XJXZQ_FIELD_MAP,
    "xjqy": XJQY_FIELD_MAP,
    "cjqy": CJQY_FIELD_MAP,
    "zjqy": ZJQY_FIELD_MAP,
    "qyjx": QYJX_FIELD_MAP,
    "dzdw": DZDW_FIELD_MAP,
    "xzdw": XZDW_FIELD_MAP,
    "mzdw": MZDW_FIELD_MAP,
    "zj": ZJ_FIELD_MAP,
    "jbntbhq": JBNTBHQ_FIELD_MAP,
}

# ---------------------------------------------------------------------------
# GDB layer metadata
# ---------------------------------------------------------------------------

# 层顺序：属性表在前、空间层在后，dk 放最后（JZD/JZX 推导依赖它已入库）。
GDB_LAYER_ORDER: tuple[str, ...] = (
    "fbf", "cbf", "cbf_jtcy", "cbdkxx", "lzht",
    "cbjyqzdjb", "cbjyqz", "cbjyqz_qzbf", "cbjyqz_qzhf", "cbjyqz_qzzx", "qslyzlfj",
    "kzd", "xjxzq", "xjqy", "cjqy", "zjqy", "qyjx", "dzdw", "xzdw", "mzdw", "zj", "jbntbhq",
    "dk",
)

GDB_LAYER_ALIASES: dict[str, set[str]] = {
    "fbf": {"fbf"},
    "cbf": {"cbf"},
    "cbf_jtcy": {"cbfjtcy", "cbf_jtcy", "jtcy"},
    "cbdkxx": {"cbdkxx"},
    "dk": {"dk"},
    # NY/T 2539 规范补齐层（2026-11-25）：属性表 + 空间层
    "lzht": {"lzht"},
    "cbjyqzdjb": {"cbjyqzdjb"},
    "cbjyqz": {"cbjyqz"},
    "cbjyqz_qzbf": {"cbjyqz_qzbf", "cbjyqzqzbf"},
    "cbjyqz_qzhf": {"cbjyqz_qzhf", "cbjyqzqzhf"},
    "cbjyqz_qzzx": {"cbjyqz_qzzx", "cbjyqzqzzx"},
    "qslyzlfj": {"qslyzlfj"},
    "kzd": {"kzd"},
    "xjxzq": {"xjxzq", "xzq"},
    "xjqy": {"xjqy"},
    "cjqy": {"cjqy"},
    "zjqy": {"zjqy"},
    "qyjx": {"qyjx"},
    "dzdw": {"dzdw"},
    "xzdw": {"xzdw"},
    "mzdw": {"mzdw"},
    "zj": {"zj"},
    "jbntbhq": {"jbntbhq", "jbntbhtb", "yjjbntbhtb"},
}

# ---------------------------------------------------------------------------
# 国标包（NY/T 2539 标准数据包）元数据
# ---------------------------------------------------------------------------

#: 权属 mdb 里的表 → file_type，按导入顺序排列（cbht 依赖 cbf 先入库）
GB_MDB_TABLE_ORDER: tuple[str, ...] = (
    "fbf", "cbf", "cbf_jtcy", "cbht", "cbdkxx",
    # NY/T 2539 规范补齐表（2026-11-25）：登记簿/权证依赖 cbf，附件依赖登记簿
    "lzht", "cbjyqzdjb", "cbjyqz", "qslyzlfj",
    "cbjyqz_qzbf", "cbjyqz_qzhf", "cbjyqz_qzzx",
)

GB_MDB_TABLE_NAMES: dict[str, str] = {
    "fbf": "FBF",
    "cbf": "CBF",
    "cbf_jtcy": "CBF_JTCY",
    "cbht": "CBHT",
    "cbdkxx": "CBDKXX",
    "lzht": "LZHT",
    "cbjyqzdjb": "CBJYQZDJB",
    "cbjyqz": "CBJYQZ",
    "qslyzlfj": "QSLYZLFJ",
    "cbjyqz_qzbf": "CBJYQZ_QZBF",
    "cbjyqz_qzhf": "CBJYQZ_QZHF",
    "cbjyqz_qzzx": "CBJYQZ_QZZX",
}

#: 规范表名在 mdb 里可能写作带空格的「CBJYQZ QZBF」（规范原文）或带下划线
GB_MDB_TABLE_ALIASES: dict[str, tuple[str, ...]] = {
    "cbjyqz_qzbf": ("CBJYQZ_QZBF", "CBJYQZ QZBF"),
    "cbjyqz_qzhf": ("CBJYQZ_QZHF", "CBJYQZ QZHF"),
    "cbjyqz_qzzx": ("CBJYQZ_QZZX", "CBJYQZ QZZX"),
}

#: mdb 中允许缺表（旧包只导前 5 张）；缺了跳过并告警，不阻断导入
GB_MDB_TABLE_OPTIONAL: frozenset[str] = frozenset({
    "lzht", "cbjyqzdjb", "cbjyqz", "qslyzlfj",
    "cbjyqz_qzbf", "cbjyqz_qzhf", "cbjyqz_qzzx",
})

#: 矢量目录下的 shp 文件名前缀 → file_type（文件名形如 DK1505262019.shp）
GB_SHP_LAYER_ALIASES: dict[str, set[str]] = {
    "dk": {"dk"},
    "jzd": {"jzd"},
    "jzx": {"jzx"},
    # NY/T 2539 规范空间层（可选层，缺层不阻断）
    "kzd": {"kzd"},
    "xjxzq": {"xjxzq"},
    "xjqy": {"xjqy"},
    "cjqy": {"cjqy"},
    "zjqy": {"zjqy"},
    "qyjx": {"qyjx"},
    "dzdw": {"dzdw"},
    "xzdw": {"xzdw"},
    "mzdw": {"mzdw"},
    "zj": {"zj"},
    "jbntbhq": {"jbntbhq", "jbntbhtb", "yjjbntbhtb"},
}

GB_SHP_LAYER_ORDER: tuple[str, ...] = ("dk", "jzd", "jzx")

#: 可选 shp 层：缺层不影响「标准包」判定，按 GB_SHP_OPTIONAL_ORDER 顺序导入
GB_SHP_OPTIONAL_ORDER: tuple[str, ...] = (
    "kzd", "xjxzq", "xjqy", "cjqy", "zjqy", "qyjx", "dzdw", "xzdw", "mzdw", "zj", "jbntbhq",
)


# ---------------------------------------------------------------------------
# CSV template definitions
# ---------------------------------------------------------------------------

TEMPLATE_HEADERS: dict[str, list[str]] = {
    "cbf": [
        "\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393",
        "\u2557\u2552\u2559\u256b\u2553\u255c\u2550\u0393",
        "\u2557\u2552\u2559\u256b\u2553\u2567\u2556\u2552",
        "\u93f8\u2568\u2553\u00b7\u2569\u2556\u2563\u256a",
        "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2552\u256c",
        "\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a",
        "\u255a\u00d7\u255d\u2553\u2551\u2567\u252c",
        "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2552\u256c\u2550\u2554\u2554\u2552",
        "\u2553\u2550\u255e\u2565\u255e\u2562\u2550\u0393",
        "\u2514\u256a\u2553\u2568\u2553\u2562\u255a\u255e",
        "\u2554\u2555\u252c\u2555\u2558\u2553\u2568\u2553\u2591\u2550\u2564",
        "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u2569\u252c\u2555\u2551",
        "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u2559\u2568",
        "\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u255f\u2552\u00b7\u2553\u2568",
        "\u255c\u2555\u2553\u255e\u255f\u2552\u2551\u255c",
        "\u255c\u2555\u2553\u255e\u255f\u2552\u2551\u255c\u2553\u2568\u2553\u2552\u00b7",
        "\u255c\u2555\u2553\u255e\u2567\u2591\u2567\u2560\u2569\u252c\u2555\u2551",
        "\u255c\u2555\u2553\u255e\u2567\u2591\u2567\u2560\u2553\u2568\u2553\u2552\u00b7",
        "\u93f8\u2592\u255c\u2552\u256b\u256c\u2553\u255c\u2550\u0393",
        "\u93f8\u2592\u255c\u2552\u256b\u256c\u2553\u2567\u2556\u2552",
    ],
    "cbf_jtcy": [
        "\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393",
        "\u2558\u2553\u2568\u2552\u2557\u256b\u256b\u255c\u255a",
        "\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a",
        "\u255a\u00d7\u255d\u2553\u2551\u2567\u252c",
        "\u256c\u2550\u256c\u2591",
        "\u2553\u2568\u2558\u2559\u2553\u2568\u256b\u2551\u2553\u2552",
        "\u2558\u2553\u2568\u2552\u2554\u256b\u255c\u2553\u2550\u0393",
        "\u2554\u2569\u2551\u2554\u2555\u255c\u256a\u2553\u2568\u2553\u2552\u00b7",
        "\u2558\u2553\u2568\u2552\u2554\u256b\u255c\u2553\u2558\u2556\u2562\u255f\u2559",
    ],
}

TEMPLATE_FIELD_NOTES: dict[str, list[tuple[str, str]]] = {
    "cbf": [
        ("\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393", "\u255c\u2553\u2553\u2564\u00b7\uff1a8\u256c\u2554\u256c\u2593\u2558\u2524\u2558\u2524\u2550\u2554\u256c\u2550\u00b7\u2550\u0393"),
        ("\u2557\u2552\u2559\u256b\u2553\u255c\u2550\u0393", "\u255c\u2553\u2553\u2564\u00b7\uff0c\u2553\u2553\u2568\u2553\u2552\u2558\u2553\u2568\u2552\u2553\u255e\u2558\u2553\u2558\u2556\u2564\u255c\u2591\u2553\u256a\u256b\u2553\u256c\u2550\u2557\u2552\u2559\u256b\u2553\u255c\u2550\u0393"),
        ("\u2557\u2552\u2559\u256b\u2553\u2567\u2556\u2552", "\u256f\u2553\u2553\u00b7\uff0c\u255c\u2550\u256c\u2566\u2569\u256c\u2567\u252c\u2557\u2552\u2559\u256b\u2553\u255c\u2550\u0393\u2569\u2550\u256c\u2591"),
        ("\u93f8\u2568\u2553\u00b7\u2569\u2556\u2563\u256a", "\u255c\u2553\u2553\u2564\u00b7\uff0c1=\u255c\u256a\u2592\u255c\u255f\uff0c2=\u2553\u2568\u2553\u2552\u255f\uff0c3=\u2551\u2553\u256c\u2553"),
        ("\u93f8\u2568\u2553\u00b7\u255c\u255a\u2552\u256c", "\u255c\u2553\u2553\u2564\u00b7\uff0c\u255c\u256a\u2592\u255c\u2553\u2553\u2564\u256b\u2553\u255c\u255a\u256c\u255a\u2556\u2552"),
        ("\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a", "\u255c\u2553\u2553\u2564\u00b7\uff0c1=\u2553\u2552\u2592\u255c\u2552\u2557\u255e\u2550\u2559\u00d7\uff0c4=\u2592\u255b\u256b\u256c\u2560\u2553\uff0c9=\u255c\u2555\u2553\u255c"),
        ("\u255a\u00d7\u255d\u2553\u2551\u2567\u252c", "\u255c\u2553\u2553\u2564\u00b7"),
        ("\u93f8\u2568\u2553\u00b7\u255c\u255a\u2552\u256c\u2550\u2554\u2554\u2552", "\u255c\u2553\u2553\u2564\u00b7"),
        ("\u2553\u2550\u255e\u2565\u255e\u2562\u2550\u0393", "\u255c\u2553\u2553\u2564\u00b7\uff0c7\u256c\u2554"),
        ("\u2514\u256a\u2553\u2568\u2553\u2562\u255a\u255e", "\u256f\u2553\u2553\u00b7"),
        ("\u2554\u2555\u252c\u2555\u2558\u2553\u2568\u2553\u2591\u2550\u2564", "\u256f\u2553\u2553\u00b7\uff0c\u2565\u256c\u2553\u255c\u2550\u2553\u2568\u2552\u2557\u255e\u2569\u252c\u2555\u256b\u2592\u2569\u252c\u2555\u2563\u256a\u2552\u2550\u2564"),
        ("\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u2569\u252c\u2555\u2551", "\u256f\u2553\u2553\u00b7\uff0c\u2567\u2556\u2552 YYYY-MM-DD"),
        ("\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u2559\u2568", "\u255c\u2553\u2553\u2564\u00b7"),
        ("\u93f8\u2568\u2553\u00b7\u255c\u255a\u2561\u2553\u2551\u255c\u255f\u2552\u00b7\u2553\u2568", "\u256f\u2553\u2553\u00b7"),
        ("\u255c\u2555\u2553\u255e\u255f\u2552\u2551\u255c", "\u256f\u2553\u2553\u00b7"),
        ("\u255c\u2555\u2553\u255e\u255f\u2552\u2551\u255c\u2553\u2568\u2553\u2552\u00b7", "\u256f\u2553\u2553\u00b7"),
        ("\u255c\u2555\u2553\u255e\u2567\u2591\u2567\u2560\u2569\u252c\u2555\u2551", "\u256f\u2553\u2553\u00b7\uff0c\u2567\u2556\u2552 YYYY-MM-DD"),
        ("\u255c\u2555\u2553\u255e\u2567\u2591\u2567\u2560\u2553\u2568\u2553\u2552\u00b7", "\u256f\u2553\u2553\u00b7"),
        ("\u93f8\u2592\u255c\u2552\u256b\u256c\u2553\u255c\u2550\u0393", "\u256f\u2553\u2553\u00b7\uff0c\u255c\u2553\u2567\u2569\u256c\u2591\u256b\u2553\u256b\u2552\u2561\u2553\u2551\u255c\u2559\u2568\u2567\u252c\u2557\u255c\u255c\u255e\u2553\u2591\u2559\u2565\u2566\u256b\u256c\u2550\u2564"),
        ("\u93f8\u2592\u255c\u2552\u256b\u256c\u2553\u2567\u2556\u2552", "\u256f\u2553\u2553\u00b7\uff0c\u255c\u2550\u256c\u2566\u2569\u256c\u2567\u252c\u2557\u2552\u2559\u256b\u2553\u255c\u2550\u0393\u255e\u2566\u2553\u255f\u2557\u2552\u2559\u256b\u2553\u2567\u2556\u2552"),
    ],
    "cbf_jtcy": [
        ("\u93f8\u2568\u2553\u00b7\u2550\u2554\u256c\u2550\u00b7\u2550\u0393", "\u255c\u2553\u2553\u2564\u00b7\uff0c\u255c\u2553\u2567\u2569\u256c\u2591\u256b\u2553\u256b\u2552\u2565\u256c\u2553\u256b\u255c\u2550\u2592\u2569\u255e\u2553\u2568\u2553\u2552"),
        ("\u2558\u2553\u2568\u2552\u2557\u256b\u256b\u255c\u255a", "\u255c\u2553\u2553\u2564\u00b7"),
        ("\u255a\u00d7\u255d\u2553\u2514\u255c\u2563\u256a", "\u255c\u2553\u2553\u2564\u00b7\uff0c1=\u2553\u2552\u2592\u255c\u2552\u2557\u255e\u2550\u2559\u00d7\uff0c4=\u2592\u255b\u256b\u256c\u2560\u2553\uff0c9=\u255c\u2555\u2553\u255c"),
        ("\u255a\u00d7\u255d\u2553\u2551\u2567\u252c", "\u255c\u2553\u2553\u2564\u00b7\uff0c\u256d\u2566\u2568\u2592\u255c\u255b\u2592\u2568\u2569\u252c\u2551\u2567\u252c"),
        ("\u256c\u2550\u256c\u2591", "\u255c\u2553\u2553\u2564\u00b7\uff0c1=\u2562\u255c\uff0c2=\u256b\u255c"),
        ("\u2553\u2568\u2558\u2559\u2553\u2568\u256b\u2551\u2553\u2552", "\u255c\u2553\u2553\u2564\u00b7\uff0c11=\u2592\u255c\u256a"),
        ("\u2558\u2553\u2568\u2552\u2554\u256b\u255c\u2553\u2550\u0393", "\u256f\u2553\u2553\u00b7"),
        ("\u2554\u2569\u2551\u2554\u2555\u255c\u256a\u2553\u2568\u2553\u2552\u00b7", "\u256f\u2553\u2553\u00b7\uff0c1=\u2554\u2569\uff0c2=\u2554\u255c"),
        ("\u2558\u2553\u2568\u2552\u2554\u256b\u255c\u2553\u2558\u2556\u2562\u255f\u2559", "\u256f\u2553\u2553\u00b7"),
    ],
}
