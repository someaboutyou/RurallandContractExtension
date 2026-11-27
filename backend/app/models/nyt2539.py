"""NY/T 2539-2016 规范补齐表（2026-11-25 数据库结构比对后新增）。

结构依据 ``docs/NYT2539-2016农村土地承包经营权确权登记数据库规范.docx``
附录 A/B（字段逐条转录，见 ``docs/NYT2539数据库结构对比报告.md``）。

- 属性表（表B.6~B.12）跟随 ``Cbht`` 的口径：``TenantScopedMixin`` + 业务码
  主键 / 序号主键 + 国标包导入追踪列（回滚 Part 1 按
  ``source_import_batch_id`` 删）。
- 空间表（表A.1/A.3~A.5/A.7~A.9/A.14）跟随底图层（xzq/xzqjx）的口径：GIS
  导入数据、无租户归属；``Shape`` 几何列由 migrations 补加（模型不映射，
  与 ``survey_dk_result.geom`` 同一模式），行导入后经 ST_GeomFromGeoJSON
  落几何；``source_import_batch_id`` 让回滚框架能删掉本批插入的要素。
- Varbin 字段（DKSYT 地块示意图 / FJ 附件）按 bytea 落库（LargeBinary）。
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, LargeBinary, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin


class _ImportTraceMixin:
    """国标包 / GDB 导入追踪（与 Cbht 同口径，回滚依赖）。"""

    source_import_batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    last_import_batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---------------------------------------------------------------------------
# 属性表（表B.6~B.12）
# ---------------------------------------------------------------------------


class Lzht(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.6 流转合同表。主键 = 流转合同代码。"""

    __tablename__ = "lzht"

    lzhtbm: Mapped[str] = mapped_column(String(18), primary_key=True)
    ycbhtbm: Mapped[str | None] = mapped_column(String(19), nullable=True)
    cfbbm: Mapped[str | None] = mapped_column(String(18), nullable=True)
    srfbm: Mapped[str | None] = mapped_column(String(18), nullable=True)
    lzfs: Mapped[str | None] = mapped_column(String(3), nullable=True)
    lzqx: Mapped[str | None] = mapped_column(String(10), nullable=True)
    lzqxksrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lzqxjsrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lzmj: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    lzdks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lzqtdyt: Mapped[str | None] = mapped_column(String(1), nullable=True)
    lzhtdyt: Mapped[str | None] = mapped_column(String(1), nullable=True)
    lzjgsm: Mapped[str | None] = mapped_column(String(100), nullable=True)
    htqdrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lzmjm: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)


class Cbjyqzdjb(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.8 承包经营权证登记簿表。主键 = 承包经营权证(登记簿)代码。"""

    __tablename__ = "cbjyqzdjb"

    cbjyqzbm: Mapped[str] = mapped_column(String(19), primary_key=True)
    fbfbm: Mapped[str | None] = mapped_column(String(14), nullable=True)
    cbfbm: Mapped[str | None] = mapped_column(String(18), nullable=True)
    cbfs: Mapped[str | None] = mapped_column(String(3), nullable=True)
    cbqx: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cbqxq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cbqxz: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: 规范 Varbin(254)：地块示意图二进制（bytea）。
    dksyt: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    cbjyqzlsh: Mapped[str | None] = mapped_column(String(50), nullable=True)
    djbfj: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ycbjyqzlsh: Mapped[str | None] = mapped_column(String(50), nullable=True)
    dbr: Mapped[str | None] = mapped_column(String(50), nullable=True)
    djsj: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Cbjyqz(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.9 承包经营权证表。主键 = 承包经营权证(登记簿)代码。"""

    __tablename__ = "cbjyqz"

    cbjyqzbm: Mapped[str] = mapped_column(String(19), primary_key=True)
    fzjg: Mapped[str | None] = mapped_column(String(50), nullable=True)
    fzrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzsfly: Mapped[str | None] = mapped_column(String(1), nullable=True)
    qzlqrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzlqrxm: Mapped[str | None] = mapped_column(String(50), nullable=True)
    qzlqrzjlx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    qzlqrzjhm: Mapped[str | None] = mapped_column(String(20), nullable=True)


class CbjyqzQzbf(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.10 权证补发表。同一权证可多次补发，代理主键 + (cbjyqzbm, bfrq) 判重。"""

    __tablename__ = "cbjyqz_qzbf"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cbjyqzbm: Mapped[str | None] = mapped_column(String(19), nullable=True, index=True)
    qzbfyy: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bfrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzbflqrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzbflqrxm: Mapped[str | None] = mapped_column(String(50), nullable=True)
    bflqrzjlx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    bflqrzjhm: Mapped[str | None] = mapped_column(String(20), nullable=True)


class CbjyqzQzhf(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.11 权证换发表。同一权证可多次换发，代理主键 + (cbjyqzbm, hfrq) 判重。"""

    __tablename__ = "cbjyqz_qzhf"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cbjyqzbm: Mapped[str | None] = mapped_column(String(19), nullable=True, index=True)
    qzhfyy: Mapped[str | None] = mapped_column(String(200), nullable=True)
    hfrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzhflqrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    qzhflqrxm: Mapped[str | None] = mapped_column(String(50), nullable=True)
    hflqrzjlx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    hflqrzjhm: Mapped[str | None] = mapped_column(String(20), nullable=True)


class CbjyqzQzzx(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.12 权证注销表。同一权证可多次注销（注销后重发再注销），代理主键。"""

    __tablename__ = "cbjyqz_qzzx"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cbjyqzbm: Mapped[str | None] = mapped_column(String(19), nullable=True, index=True)
    zxyy: Mapped[str | None] = mapped_column(String(200), nullable=True)
    zxrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Qslyzlfj(TenantScopedMixin, _ImportTraceMixin, Base):
    """表B.7 权属来源资料附件表。代理主键 + (cbjyqzbm, zlfjbh) 判重。"""

    __tablename__ = "qslyzlfj"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cbjyqzbm: Mapped[str | None] = mapped_column(String(19), nullable=True, index=True)
    zlfjbh: Mapped[str | None] = mapped_column(String(20), nullable=True)
    zlfjmc: Mapped[str | None] = mapped_column(String(100), nullable=True)
    zlfjrq: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: 规范 Varbin：附件二进制（bytea）。
    fj: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


# ---------------------------------------------------------------------------
# 空间要素表（表A.1 控制点 / A.3~A.5 区域 / A.7~A.9 地物 / A.14 注记）
# 几何列 Shape 由 migrations 按层类型补加，模型不映射。
# ---------------------------------------------------------------------------


class _SpatialSpecMixin(_ImportTraceMixin, Base):
    """规范空间层公共列：标识码 / 要素代码 / 导入追踪。"""

    __abstract__ = True

    objectid: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bsm: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    ysdm: Mapped[str | None] = mapped_column(String(6), nullable=True)


class Kzd(_SpatialSpecMixin):
    """表A.1 控制点（Point）。"""

    __tablename__ = "kzd"

    kzdmc: Mapped[str | None] = mapped_column(String(50), nullable=True)
    kzddh: Mapped[str | None] = mapped_column(String(10), nullable=True)
    kzdlx: Mapped[str | None] = mapped_column(String(6), nullable=True)
    kzddj: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bslx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    bzlx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    kzdzt: Mapped[str | None] = mapped_column(String(100), nullable=True)
    dzj: Mapped[str | None] = mapped_column(String(254), nullable=True)
    x2000: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    y2000: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    x80: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    y80: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)


class Xjqy(_SpatialSpecMixin):
    """表A.3 乡级区域（Polygon）。"""

    __tablename__ = "xjqy"

    xjqydm: Mapped[str | None] = mapped_column(String(14), nullable=True)
    xjqymc: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Cjqy(_SpatialSpecMixin):
    """表A.4 村级区域（Polygon）。"""

    __tablename__ = "cjqy"

    cjqydm: Mapped[str | None] = mapped_column(String(14), nullable=True)
    cjqymc: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Zjqy(_SpatialSpecMixin):
    """表A.5 组级区域（Polygon）。"""

    __tablename__ = "zjqy"

    zjqydm: Mapped[str | None] = mapped_column(String(14), nullable=True)
    zjqymc: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Dzdw(_SpatialSpecMixin):
    """表A.7 点状地物（Point）。"""

    __tablename__ = "dzdw"

    dwmc: Mapped[str | None] = mapped_column(String(10), nullable=True)
    bz: Mapped[str | None] = mapped_column(String(50), nullable=True)


class Xzdw(_SpatialSpecMixin):
    """表A.8 线状地物（LineString）。"""

    __tablename__ = "xzdw"

    dwmc: Mapped[str | None] = mapped_column(String(10), nullable=True)
    cd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    kd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    bz: Mapped[str | None] = mapped_column(String(50), nullable=True)


class Mzdw(_SpatialSpecMixin):
    """表A.9 面状地物（Polygon）。"""

    __tablename__ = "mzdw"

    dwmc: Mapped[str | None] = mapped_column(String(10), nullable=True)
    mj: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    mjm: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    bz: Mapped[str | None] = mapped_column(String(50), nullable=True)


class Zj(_SpatialSpecMixin):
    """表A.14 注记（Point + 注记方向）。"""

    __tablename__ = "zj"

    zjnr: Mapped[str | None] = mapped_column(String(100), nullable=True)
    zt: Mapped[str | None] = mapped_column(String(20), nullable=True)
    yc: Mapped[str | None] = mapped_column(String(12), nullable=True)
    bs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    xz: Mapped[str | None] = mapped_column(String(1), nullable=True)
    xhx: Mapped[str | None] = mapped_column(String(1), nullable=True)
    kd: Mapped[Decimal | None] = mapped_column(Numeric(15, 1), nullable=True)
    gd: Mapped[Decimal | None] = mapped_column(Numeric(15, 1), nullable=True)
    jg: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    zjdzxjxzb: Mapped[Decimal | None] = mapped_column(Numeric(15, 3), nullable=True)
    zjdzxjyzb: Mapped[Decimal | None] = mapped_column(Numeric(15, 3), nullable=True)
    zjfx: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
