"""
授权数据模型
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class LicenseStatus(Enum):
    """授权状态"""
    VALID = "valid"                    # 有效
    NOT_FOUND = "not_found"           # 未找到授权文件
    INVALID_FORMAT = "invalid_format" # 格式错误
    MACHINE_MISMATCH = "machine_mismatch"  # 机器码不匹配
    EXPIRED = "expired"               # 已过期
    TAMPERED = "tampered"             # 被篡改
    CLOCK_TAMPERED = "clock_tampered" # 服务器时钟回拨（防续命水位检测）


@dataclass
class LicenseInfo:
    """授权信息"""
    machine_fingerprint: str   # 机器指纹（绑定机器）
    region_code: str           # 主区域码（多区域授权时为列表第一项，保持旧字段语义）
    region_name: str           # 区域名称（可选，便于显示）
    issued_at: datetime        # 授权时间
    expires_at: datetime | None  # 过期时间（None表示永久）
    version: int               # 授权格式版本
    features: list[str]        # 授权功能列表（预留扩展）
    # 多区域授权（同县内多个镇/村）：2026-12-05 方案 B。
    # 旧格式授权文件没有该字段，验证器回退为 [region_code]，消费方统一以本列表为准。
    region_codes: list[str] = field(default_factory=list)
    
    @property
    def region_level(self) -> str:
        """根据区域码长度判断级别"""
        length = len(self.region_code)
        if length == 6:
            return "county"    # 区县级
        elif length == 9:
            return "town"      # 镇级
        elif length == 12:
            return "village"   # 村级
        else:
            return "custom"


@dataclass
class LicenseValidationResult:
    """授权验证结果"""
    status: LicenseStatus
    license_info: LicenseInfo | None = None
    error_message: str | None = None
