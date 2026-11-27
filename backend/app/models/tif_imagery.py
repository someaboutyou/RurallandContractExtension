from sqlalchemy import BigInteger, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class TifImagery(Base, TimestampMixin):
    """服务器影像库：浏览器端「叠加TIF」可直接选择的服务器侧 GeoTIFF。

    文件存放在 STORAGE_DIR / tif_imagery / 下，filename 为带 uuid 前缀的
    磁盘文件名（防重名覆盖），name 为展示名。文件下载接口免鉴权
    （geotiff.js 的 range 请求无法附带 Authorization 头，与 /geoserver 静态资源同口径）。
    """

    __tablename__ = "tif_imagery"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    epsg: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 内嵌金字塔级数串，如 "2,4,8"；NULL/空 = 无内嵌金字塔
    overview_levels: Mapped[str | None] = mapped_column(String(64), nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # upload = 接口上传；scan = 服务器目录扫描登记（控制中心发布等）
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="upload")
