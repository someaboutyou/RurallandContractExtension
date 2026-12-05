# -*- coding: utf-8 -*-
"""Access (mdb) ODBC 驱动启动自检与自动安装。

背景：权属数据包 mdb 读取走 pyodbc + 64 位 ACE ODBC 驱动
（gb_package.read_mdb_table，连接串 Driver={Microsoft Access Driver (*.mdb, *.accdb)}）。
部署机若未安装 Microsoft Access Database Engine，pyodbc.connect 报
IM002「未发现数据源名称并且未指定默认驱动程序」。

口径（2026-12-04 定）：
- 后端启动（lifespan）用注册表检测 64 位 ACE 驱动是否已注册；
- 缺失则静默运行随包安装器 ``datas/accessdatabaseengine_X64.exe /quiet /norestart``
  （ShellExecute runas 提权，现场桌面会弹一次 UAC 确认），安装完成轮询注册表回读；
- 安装失败（用户取消 UAC / 无交互会话 / 安装器缺失）**不阻断启动**，只记 warning；
  mdb 导入接口在连接失败时会给出带安装器路径的明确报错，用户可手动安装后重启。
- 环境变量 ``ACE_AUTO_INSTALL=0`` 可跳过自动安装（仅自检 + 记日志）。

为什么不用 Start-Process -Wait：ACE 安装器派生 msiexec 子进程，PS 5.1 的
-Wait 等整个进程树、存在永不返回风险（项目记忆 2026-11-10 pg_ctl 实锤）。
这里改用 ShellExecuteW 触发 + 注册表轮询确认，超时上限 180s。
"""

import logging
import os
import time
from pathlib import Path

from app.paths import PROJECT_ROOT

logger = logging.getLogger(__name__)

ACCESS_DRIVER_NAME = "Microsoft Access Driver (*.mdb, *.accdb)"
INSTALLER_FILENAME = "accessdatabaseengine_X64.exe"
INSTALLER_PATH = PROJECT_ROOT / "datas" / INSTALLER_FILENAME
DEFAULT_TIMEOUT_SECONDS = 180


def has_access_driver() -> bool:
    """按 64 位注册表视图检查 ACE ODBC 驱动是否已注册。

    64 位 Python 读 HKLM\\SOFTWARE（64 位视图），32 位 ACE 装在 WOW6432Node
    下、此处不可见——这正是我们想要的：64 位进程只能用 64 位驱动。
    """
    try:
        import winreg
    except ImportError:  # 非 Windows（理论上不会走到）
        return False
    try:
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\ODBC\ODBCINST.INI"
        )
    except OSError:
        return False
    try:
        index = 0
        while True:
            try:
                subkey_name = winreg.EnumKey(key, index)
            except OSError:
                break
            if subkey_name.strip().lower() == ACCESS_DRIVER_NAME.lower():
                return True
            index += 1
    finally:
        key.Close()
    return False


def _run_installer(installer: Path) -> bool:
    """提权静默运行安装器。返回 False = 触发失败（用户取消 UAC 等）。"""
    try:
        import ctypes

        ret = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            str(installer),
            "/quiet /norestart",
            None,
            0,  # SW_HIDE
        )
        if ret <= 32:
            logger.warning(
                "ACE driver installer could not be launched (ShellExecute returned %s). "
                "UAC prompt was likely cancelled or no interactive desktop session. "
                "mdb import will fail until %s is installed manually.",
                ret,
                installer,
            )
            return False
        return True
    except Exception:
        logger.exception("ACE driver installer failed to launch: %s", installer)
        return False


def ensure_access_driver(timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS) -> bool:
    """启动自检：驱动缺失则自动安装。返回最终驱动是否可用。

    调用时机在 lifespan（bootstrap_database 之后）。安装期间会阻塞启动
    （UAC 确认 + 静默安装约 30~60s），保证后续 mdb 导入请求不踩 IM002。
    """
    if has_access_driver():
        logger.info("ACE ODBC driver present: %s", ACCESS_DRIVER_NAME)
        return True

    logger.warning(
        "ACE ODBC driver missing (%s). mdb package import would fail with IM002.",
        ACCESS_DRIVER_NAME,
    )
    if os.environ.get("ACE_AUTO_INSTALL", "").strip() == "0":
        logger.warning("ACE_AUTO_INSTALL=0 — skipping auto install.")
        return False

    if not installer_exists():
        logger.warning(
            "ACE installer not found at %s. Install Microsoft Access Database "
            "Engine 2016 x64 manually, then restart the service.",
            INSTALLER_PATH,
        )
        return False

    logger.info("Installing ACE driver silently: %s /quiet (UAC prompt expected)", INSTALLER_PATH)
    if not _run_installer(INSTALLER_PATH):
        return False

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if has_access_driver():
            logger.info("ACE ODBC driver installed successfully.")
            return True
        time.sleep(2)

    logger.warning(
        "ACE ODBC driver still not registered after %ss. It may have finished after "
        "timeout or require a reboot — restart the service later if mdb import fails.",
        timeout_seconds,
    )
    return False


def installer_exists() -> bool:
    return INSTALLER_PATH.is_file()
