import os
import queue
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
import base64
import io
from pathlib import Path
from tkinter import filedialog, messagebox
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

try:
    # 纯 Python 零依赖的二维码生成器（PNG 直接写入 BytesIO，不需要 Pillow）。
    # 缺失时只降级「服务器地址二维码」按钮，不影响其他功能。
    import segno
except ImportError:
    segno = None

try:
    # 圆角按钮 / 状态徽章靠 PIL 出抗锯齿 PNG；缺失时 button() 自动回退原生扁平按钮
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:
    Image = None

# 浅色玻璃卡片风格（参考后台 UI 设计）：淡蓝底 + 白卡片 + 细描边 + 蓝色主色
BG, PANEL, BORDER = '#eef3fc', '#f4f8ff', '#e2eaf7'
SURFACE = '#f4f8ff'                 # 卡片内浅面（输入框 / 日志底 / 滚动条槽）
TEXT, MUTED, BLUE = '#1c2b45', '#7e8da8', '#3478f6'
GREEN, ORANGE, RED = '#16a34a', '#c47a0b', '#dc3f4d'
PILL_OK = Image is not None
APP_VERSION = 'v2026.12.02-1'  # 构建版本号：打包时间变更时同步修改，用于核对 exe 是否为最新构建


# ── 圆角按钮样式层（Tkinter 原生 Button 无圆角/无阴影，统一用 PIL 渲染 PNG） ──
# 参考「后台 UI 设计」：浅色玻璃卡片、蓝色主按钮、白色带描边次按钮、
# 分段式激活胶囊、状态徽章。所有按钮仍返回 tk.Button 子类，业务侧
# .config(text/bg/state) 全部照旧可用。
_FONT_FILE = 'C:/Windows/Fonts/msyh.ttc'
_BTN_STYLES = {
    'primary':   ((52, 120, 246, 255), (52, 120, 246, 255), (255, 255, 255, 255)),
    'primary_h': ((37, 99, 235, 255), (37, 99, 235, 255), (255, 255, 255, 255)),
    'secondary': ((255, 255, 255, 255), (219, 229, 244, 255), (28, 43, 69, 255)),
    'secondary_h': ((239, 245, 255, 255), (52, 120, 246, 255), (37, 99, 235, 255)),
    'danger':    ((255, 255, 255, 255), (242, 212, 216, 255), (220, 63, 77, 255)),
    'danger_h':  ((255, 241, 242, 255), (220, 63, 77, 255), (220, 63, 77, 255)),
    'active':    ((232, 240, 255, 255), (201, 220, 255, 255), (37, 99, 235, 255)),
    'disabled':  ((242, 245, 250, 255), (232, 237, 245, 255), (179, 191, 210, 255)),
    'badge_idle': ((230, 237, 249, 255), (230, 237, 249, 255), (126, 141, 168, 255)),
    'badge_ok':  ((224, 246, 233, 255), (224, 246, 233, 255), (22, 163, 74, 255)),
}


def _pill_png(text, variant, hover=False, small=False, bg_crop=None):
    """生成圆角胶囊 PNG 的 base64（Tk 8.6 的 PhotoImage 可直接吃 PNG）。"""
    s = 3                                     # 3 倍超采样后缩小，边缘抗锯齿
    try:
        font = ImageFont.truetype(_FONT_FILE, (12 if small else 14) * s)
    except (OSError, NameError):
        font = ImageFont.load_default()
    probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    box = probe.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    h = (28 if small else 38) * s
    pad = (14 if small else 18) * s
    w = tw + pad * 2
    gap = 5 * s                              # 留给阴影的透明边
    W, H = w + gap * 2, h + gap * 2
    key = variant + ('_h' if hover and variant in ('primary', 'secondary', 'danger') else '')
    fill, line, fg = _BTN_STYLES.get(key, _BTN_STYLES['secondary'])
    if bg_crop is not None:
        # 垫入按钮所在位置的玻璃渐变：透明边/四角显示的是背景本身，而不是控件 background
        canvas = bg_crop.convert('RGBA').resize((W, H), Image.BILINEAR)
        canvas.putalpha(255)
    else:
        canvas = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    if variant != 'disabled' and not small:
        shadow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (gap, gap + 2 * s, gap + w, gap + h + 2 * s), radius=11 * s,
            fill=(52, 120, 246, 52) if variant == 'primary' else (30, 60, 110, 26))
        canvas = Image.alpha_composite(canvas, shadow.filter(ImageFilter.GaussianBlur(3 * s)))
    draw = ImageDraw.Draw(canvas)
    radius = (14 if small else 11) * s
    draw.rounded_rectangle((gap, gap, gap + w, gap + h), radius=radius,
                           fill=fill, outline=line, width=max(1, s // 2))
    draw.text((gap + (w - tw) / 2 - box[0], (H - th) / 2 - box[1]),
              text, font=font, fill=fg)
    buf = io.BytesIO()
    canvas.resize((W // s, H // s), Image.LANCZOS).save(buf, format='PNG')
    return base64.b64encode(buf.getvalue()).decode('ascii')


class _ImageLabel(tk.Widget):
    """用图片显示的控件基类：拦截 config(text/bg/fg/state) 并重绘。"""

    def _redraw(self):
        variant = self._variant
        if self._state == 'disabled':
            variant = 'disabled'
        crop, gkey = None, None
        app = getattr(self.winfo_toplevel(), '_glass_app', None)
        if app is not None:
            try:
                gkey = (self.winfo_rootx() - app.r.winfo_rootx(),
                        self.winfo_rooty() - app.r.winfo_rooty(),
                        self.winfo_width(), self.winfo_height())
                crop = app._glass_crop_for(self)
            except tk.TclError:
                pass
        key = (self._text, variant, self._hover, self._small, gkey)
        b64 = self._cache.get(key)
        if b64 is None:
            b64 = _pill_png(self._text, variant, self._hover, self._small, crop)
            if len(self._cache) > 240:
                self._cache.clear()
            self._cache[key] = b64
        old = getattr(self, '_image', None)
        self._image = tk.PhotoImage(data=b64)   # 必须挂在实例上防 GC
        tk.Widget.configure(self, image=self._image)
        if old is not None:
            try:
                self.tk.call('image', 'delete', str(old))
            except tk.TclError:
                pass

    def configure(self, cnf=None, **kw):
        if not getattr(self, '_ready', False):
            return tk.Widget.configure(self, cnf, **kw)
        opts = dict(cnf or {}, **kw)
        changed = False
        if 'text' in opts:
            self._text = opts.pop('text')
            changed = True
        bg = opts.pop('bg', None) or opts.pop('background', None)
        if bg:
            self._variant = ('primary' if bg == BLUE else 'active' if bg == BORDER
                             else 'secondary')
            changed = True
        if 'fg' in opts:
            fg = opts.pop('fg')
            self._variant = 'badge_ok' if fg == GREEN else 'badge_idle'
            changed = True
        if 'state' in opts:
            # ⛔ 不传给 tk.Button：Tk 在 disabled 时会淡化整张 image，
            #    玻璃底片被冲淡即出现矩形托盘。禁用语义由 _invoke 自己拦。
            self._state = opts.pop('state')
            changed = True
        result = tk.Widget.configure(self, opts)
        if changed:
            self._redraw()
        return result

    config = configure                          # Tk 的 config 别名不会自动指向子类覆写


class PillButton(_ImageLabel, tk.Button):
    """可点击的圆角胶囊按钮（兼容原生 .config(text/bg/state)）。"""

    def __init__(self, parent, text='', command=None, bg=PANEL, side='left', variant=None):
        self._command = command
        tk.Button.__init__(self, parent, bd=0, relief='flat', highlightthickness=0,
                           background=PANEL, activebackground=PANEL,
                           cursor='hand2', command=self._invoke)
        self._text = text
        self._variant = variant or ('primary' if bg == BLUE else 'active' if bg == BORDER
                                    else 'secondary')
        self._state, self._hover, self._small = 'normal', False, False
        self._cache, self._image = {}, None
        self.pack(side=side, padx=4)
        self.bind('<Enter>', self._enter)
        self.bind('<Leave>', self._leave)
        self._ready = True
        self._redraw()

    def _invoke(self):
        if self._state != 'normal':
            return
        if callable(self._command):
            self._command()

    def _enter(self, _event):
        if self._state == 'normal' and not self._hover:
            self._hover = True
            self._redraw()

    def _leave(self, _event):
        if self._hover:
            self._hover = False
            self._redraw()

    def configure(self, cnf=None, **kw):
        result = _ImageLabel.configure(self, cnf, **kw)
        opts = dict(cnf or {}, **kw)
        if 'state' in opts:
            tk.Widget.configure(self, cursor='hand2' if self._state == 'normal' else 'arrow')
        return result

    config = configure


class BadgeLabel(_ImageLabel, tk.Label):
    """右上角运行状态徽章（只读，圆角软色底）。"""

    def __init__(self, parent, text='', bg=PANEL):
        tk.Label.__init__(self, parent, bd=0, relief='flat', highlightthickness=0,
                          background=PANEL)
        self._text, self._variant = text, 'badge_idle'
        self._state, self._hover, self._small = 'normal', False, True
        self._cache, self._image = {}, None
        self.pack(side='right', ipadx=10, ipady=4)
        self._ready = True
        self._redraw()



# ── 磨砂玻璃层 ────────────────────────────────────────────────
# Tkinter 的子控件没有 alpha 通道，做不到真正的 backdrop-filter。
# 做法：在根窗口最底层铺一张「淡蓝底 + 高斯模糊冷暖光斑」的壁纸，
# 再按每张卡片的实际位置裁壁纸 → 模糊 → 叠半透明白 → 圆角蒙版 → 软阴影，
# 画在同一张 Canvas 上。卡片框比玻璃面板内缩 8px，圆角与阴影露出在框外，
# 于是视觉上是「半透明磨砂卡片浮在渐变壁纸上」，且不影响任何控件布局。
_CAPTION_RGB = (150, 195, 238)   # 系统标题栏 = 玻璃顶部同色，扁平融合
_GLASS_OUT = 8        # 玻璃面板超出卡片框的边
_GLASS_SHADOW = 10    # 面板图留给阴影的透明边
_GLASS_RADIUS = 16


def _photo_from_image(img):
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return tk.PhotoImage(data=base64.b64encode(buf.getvalue()).decode('ascii'))


def _blur_down(img, radius, factor=3):
    """低分辨率上做高斯模糊再放大：磨砂本来就是低频信号，视觉等价但快得多。"""
    w, h = img.size
    sw, sh = max(1, w // factor), max(1, h // factor)
    small = img.resize((sw, sh), Image.BILINEAR)
    if radius > 0:
        small = small.filter(ImageFilter.GaussianBlur(max(0.4, radius / factor)))
    return small.resize((w, h), Image.BILINEAR) if (sw, sh) != (w, h) else small


def _wallpaper(w, h):
    """淡蓝渐变壁纸 + 四团高斯模糊的蓝/青/橙/紫光斑（参考图的玻璃底）。"""
    w, h = max(64, int(w)), max(64, int(h))
    sw, sh = max(64, w // 4), max(64, h // 4)
    base = Image.new('RGB', (1, sh))
    base.putdata([
        (int(231 + 16 * y / max(1, sh - 1)), int(241 + 8 * y / max(1, sh - 1)),
         min(255, int(255 - 6 * y / max(1, sh - 1))))
        for y in range(sh)])
    wall = base.resize((sw, sh), Image.BILINEAR).convert('RGBA')
    glow = Image.new('RGBA', (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    for fx, fy, fw, fh, color in [
            (-0.10, -0.12, 0.60, 0.68, (70, 135, 255, 178)),
            (0.66, -0.16, 0.58, 0.64, (70, 210, 230, 155)),
            (0.80, 0.62, 0.52, 0.62, (255, 165, 85, 150)),
            (0.06, 0.84, 0.44, 0.46, (150, 125, 255, 110))]:
        draw.ellipse((int(fx * sw), int(fy * sh), int((fx + fw) * sw), int((fy + fh) * sh)),
                     fill=color)
    glow = glow.filter(ImageFilter.GaussianBlur(max(5, sw // 16)))
    tint = Image.alpha_composite(wall, glow).convert('RGB').resize((w, h), Image.BILINEAR)
    # 顶部与系统标题栏同色并向下 40px 渐隐，形成「标题栏颜色自然流进界面」的扁平过渡
    band_h = min(40, h)
    mask = Image.new('L', (1, band_h))
    mask.putdata([int(255 * (1 - y / max(1, band_h - 1))) for y in range(band_h)])
    band = Image.composite(Image.new('RGB', (w, band_h), _CAPTION_RGB),
                           tint.crop((0, 0, w, band_h)), mask.resize((w, band_h)))
    tint.paste(band, (0, 0))
    return tint


def _glass_panel_photo(pw, ph, wall_crop):
    """一张半透明磨砂玻璃面板：壁纸裁片模糊 + 乳白覆盖 + 圆角 + 描边 + 软阴影。"""
    pw, ph = max(20, int(pw)), max(20, int(ph))
    pad = _GLASS_SHADOW
    W, H = pw + pad * 2, ph + pad * 2
    canvas = Image.new('RGBA', (W, H), (0, 0, 0, 0))

    shadow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (pad, pad + 3, pad + pw, pad + ph + 3), radius=_GLASS_RADIUS,
        fill=(40, 70, 125, 48))
    canvas = Image.alpha_composite(canvas, _blur_down(shadow, 7))

    frosted = wall_crop.convert('RGBA').resize((pw, ph), Image.BILINEAR)
    frosted = _blur_down(frosted, 11)
    # 乳白覆盖 alpha：越低越透（132→96，约 38% 不透明，能明显透出壁纸光斑）
    frosted = Image.alpha_composite(frosted, Image.new('RGBA', (pw, ph), (255, 255, 255, 96)))
    # 顶部再压一层极淡的高光，制造玻璃的上下通透差
    highlight = Image.new('RGBA', (1, ph))
    highlight.putdata([(255, 255, 255, int(26 * (1 - y / max(1, ph - 1)))) for y in range(ph)])
    frosted = Image.alpha_composite(frosted, highlight.resize((pw, ph)))

    mask = Image.new('L', (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1),
                                          radius=_GLASS_RADIUS, fill=255)
    canvas.paste(frosted, (pad, pad), mask)
    ImageDraw.Draw(canvas).rounded_rectangle(
        (pad, pad, pad + pw - 1, pad + ph - 1), radius=_GLASS_RADIUS,
        outline=(255, 255, 255, 235), width=1)
    return _photo_from_image(canvas)



def _frosted_image(pw, ph, wall_crop):
    """卡片框内部的磨砂纹理：壁纸裁片模糊 + 半透明白（返回 PIL 图，可采样底色）。"""
    pw, ph = max(20, int(pw)), max(20, int(ph))
    frosted = wall_crop.convert('RGBA').resize((pw, ph), Image.BILINEAR)
    frosted = _blur_down(frosted, 12)
    # 与外框同步降低乳白覆盖，面板内部透出更多壁纸渐变
    frosted = Image.alpha_composite(frosted, Image.new('RGBA', (pw, ph), (255, 255, 255, 102)))
    highlight = Image.new('RGBA', (1, ph))
    highlight.putdata([(255, 255, 255, int(22 * (1 - y / max(1, ph - 1)))) for y in range(ph)])
    return Image.alpha_composite(frosted, highlight.resize((pw, ph)))



def project_root():
    base = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
    for candidate in (base, *base.parents):
        if (candidate / 'scripts/start-all.ps1').is_file():
            return candidate
    raise FileNotFoundError('找不到项目 scripts/start-all.ps1')


class App:
    def __init__(self, root):
        self.r, self.home = root, project_root()
        root._glass_app = self          # 图片按钮反查玻璃裁片用
        self.events, self.entries = queue.Queue(), []
        self.state, self.since, self.filter = '未启动', None, '全部'
        self.busy = False
        self.tif_running = False
        self.cards = []                 # 需要磨砂玻璃底的卡片框
        self._surfaces = []             # 需要随玻璃底色融色的内部框/标签
        self._glass_sig = None
        self.url = 'http://127.0.0.1:8000/login'
        root.title('系统控制中心')
        root.geometry('1180x880')
        root.minsize(960, 700)
        root.configure(bg=BG)
        root.protocol('WM_DELETE_WINDOW', self.close)
        # 底层玻璃画布：第一个创建 + lower()，所有控件天然浮在它上面
        self.glass = tk.Canvas(root, highlightthickness=0, bd=0, bg=BG)
        self.glass.place(x=0, y=0, relwidth=1, relheight=1)
        # Canvas.lower() 是画布图元的方法；控件层级要用 Misc.lower
        tk.Misc.lower(self.glass)
        self._glass_job = None
        self._wall_cache = None
        self._glass_photos = []
        root.bind('<Configure>', self._on_glass_resize)
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / 'UI'
        if (assets / 'startup.ico').exists():
            root.iconbitmap(str(assets / 'startup.ico'))
        header = self.frame(root, BG)
        header.pack(fill='x', padx=26, pady=24)
        if (assets / 'startup.png').exists():
            self.logo = tk.PhotoImage(file=str(assets / 'startup.png'))
            tk.Label(header, image=self.logo, bg=BG).pack(side='left', padx=(0, 16))
        title = self.frame(header, BG)
        title.pack(side='left')
        self.label(title, '系统控制中心', 24, True, BG).pack(anchor='w')
        self.badge = BadgeLabel(header, '● 未启动') if PILL_OK else self.label(header, '● 未启动', 12, bg=PANEL)
        if PILL_OK and hasattr(self, '_surfaces'):
            self._surfaces.append(self.badge)
        if not PILL_OK:
            self.badge.pack(side='right', ipadx=16, ipady=9)
        controls = self.card(root)
        controls.pack(fill='x', padx=26)
        self.label(controls, '控制面板', 14, True).pack(anchor='w', padx=20, pady=16)
        self.line(controls)
        actions = self.frame(controls)
        actions.pack(fill='x', padx=20, pady=20)
        self.start_btn = self.button(actions, '启动系统', self.start, BLUE)
        self.open_btn = self.button(actions, '打开系统', self.open_system)
        self.stop_btn = self.button(actions, '停止系统', self.stop)
        self.restart_btn = self.button(actions, '重启', lambda: self.stop(True))
        self.button(actions, '打开日志目录', self.open_logs)
        self.button(actions, '清空数据', self.clear_data, variant='danger')
        self.tif_btn = self.button(actions, 'TIF 金字塔转换', self.convert_tif)
        self.button(actions, '服务器地址二维码', self.show_server_qr)
        self.button(actions, '自检', self.check, side='right')
        self.address = self.label(controls, '● 未启动', 11, fg=MUTED)
        self.address.pack(anchor='w', padx=20, pady=(0, 20))
        # ── 内网穿透 (frp) 面板 ─────────────────────────────────────
        # 部署机常在内网、没有公网静态 IP：frpc（runtime\windows\frp）把本地
        # 后端端口映射到公网 frps 服务器，互联网用户经 公网IP:公网访问端口
        # 访问系统 / 下载 APK。保存配置写 frpc.toml，并同步字典 app_download
        # （ip/port/path）——PC 端二维码、农户门户地址随之生效。
        self.frpc_proc, self.frp_running, self.frp_sync_pending = None, None, None
        frp = self.card(root)
        # 玻璃外扩 18px：pady 32px 留约 8px 可见间隙（比之前的 44px 紧凑）
        frp.pack(fill='x', padx=26, pady=(32, 0))
        frp_head = self.frame(frp)
        frp_head.pack(fill='x', padx=20, pady=(14, 0))
        self.label(frp_head, '内网穿透 (frp)', 14, True).pack(side='left', padx=(0, 12))
        self.frp_state = self.label(frp_head, '● 检测中', 11, fg=MUTED)
        self.frp_state.pack(side='left')
        self.frp_note = self.label(frp_head, '', 10, fg=MUTED)
        self.frp_note.pack(side='right')
        self.line(frp)
        frp_grid = self.frame(frp)
        frp_grid.pack(fill='x', padx=20, pady=(12, 0))
        self.frp_vars = {}
        for col, (title, key, placeholder) in enumerate([
                ('公网服务器 IP / 域名（frps 所在机器）', 'frp_server', '如 118.89.152.254'),
                ('服务器端口', 'frp_server_port', '7003'),
                ('鉴权 Token', 'frp_token', '与服务端 frps.toml 一致'),
                ('本地端口', 'frp_local_port', '8000'),
                ('公网访问端口 (remotePort)', 'frp_remote_port', '18000'),
                ('APK 下载路径', 'frp_apk_path', '/downloads/rural.apk')]):
            cell = self.frame(frp_grid)
            cell.grid(row=0, column=col, sticky='ew', padx=(0 if col == 0 else 14, 0))
            frp_grid.columnconfigure(col, weight=1)
            self.label(cell, title, 10, fg=MUTED).pack(anchor='w', pady=(0, 4))
            var = tk.StringVar(value=placeholder)
            tk.Entry(cell, textvariable=var, font=('Microsoft YaHei UI', 10), relief='flat', bd=0,
                     highlightthickness=1, highlightbackground=BORDER, highlightcolor=BLUE,
                     bg=SURFACE, fg=TEXT, insertbackground=TEXT).pack(fill='x', ipady=5)
            var.trace_add('write', lambda *_: self.update_frp_url())
            self.frp_vars[key] = var
        frp_actions = self.frame(frp)
        frp_actions.pack(fill='x', padx=20, pady=(14, 16))
        self.frp_save_btn = self.button(frp_actions, '保存配置', self.save_frp, BLUE)
        self.frp_start_btn = self.button(frp_actions, '启动 frp', self.start_frp)
        self.frp_stop_btn = self.button(frp_actions, '停止 frp', self.stop_frp)
        self.frp_url = self.label(frp_actions, '', 10, fg=MUTED)
        self.frp_url.pack(side='left', padx=(14, 0))
        self.load_frp_config()
        threading.Thread(target=self.prefill_apk_path, daemon=True).start()
        threading.Thread(target=self.frp_watch, daemon=True).start()
        # ⛔ 四张独立卡片之间会露出壁纸底色（偏白），与卡片的磨砂白形成突兀的白色竖条。
        #   改为「一整块磨砂面板 + 内部四列 + 细分隔线」：列间有距离感，又不露白、不堆叠。
        stats = self.card(root)
        stats.pack(fill='x', padx=26, pady=(32, 32))
        self.values = []
        for i, (name, value) in enumerate([('运行状态', '未启动'), ('已运行时长', '--:--:--'), ('服务模块', '-- / 5'), ('日志条目', '0')]):
            stats.columnconfigure(i, weight=1, uniform='stats')
            cell = self.frame(stats, BG)
            cell.grid(row=0, column=i, sticky='nsew')
            if i > 0:
                # 列间细分隔线（不占独立 grid 列，避免把等宽列打乱）
                bar = tk.Frame(cell, bg=BORDER, width=1)
                bar.pack(side='left', fill='y', padx=(0, 22), pady=(20, 20))
            inner = self.frame(cell, BG)
            inner.pack(side='left', fill='both', expand=True)
            self.label(inner, name, 11, fg=MUTED).pack(anchor='w', pady=(14, 6))
            value_label = self.label(inner, value, 20, True)
            value_label.pack(anchor='w', pady=(0, 14))
            self.values.append(value_label)
        logs = self.card(root)
        logs.pack(fill='both', expand=True, padx=26, pady=(0, 24))
        toolbar = self.frame(logs)
        toolbar.pack(fill='x', padx=16, pady=14)
        self.label(toolbar, '运行日志', 14, True).pack(side='left', padx=(0, 12))
        self.tabs = {}
        for level in ['全部', '信息', '警告', '错误']:
            self.tabs[level] = self.button(toolbar, level, lambda v=level: self.select(v))
        self.button(toolbar, '清空', self.clear, side='right')
        self.button(toolbar, '复制', self.copy, side='right')
        self.auto = tk.BooleanVar(value=True)
        tk.Checkbutton(toolbar, text='自动滚动', variable=self.auto, bg=PANEL, fg=MUTED,
                          selectcolor=SURFACE, activebackground=PANEL,
                          activeforeground=TEXT).pack(side='right')
        self.line(logs)
        body = self.frame(logs, SURFACE)
        body.pack(fill='both', expand=True)
        scroll = tk.Scrollbar(body, troughcolor=SURFACE, bg='#dfe7f4',
                                 activebackground='#c8d6ee', relief='flat', width=10)
        scroll.pack(side='right', fill='y')
        self.log = tk.Text(body, bg=SURFACE, fg='#41536f', relief='flat', state='disabled', font=('Microsoft YaHei UI', 10), padx=18, pady=16, wrap='word', yscrollcommand=scroll.set)
        self.log.pack(fill='both', expand=True)
        scroll.config(command=self.log.yview)
        for level, color in [('信息', '#5b6b86'), ('警告', ORANGE), ('错误', RED)]:
            self.log.tag_configure(level, foreground=color)
        root.bind('<Control-Return>', lambda _: self.start())
        root.bind('<Escape>', lambda _: self.stop())
        self.out('控制台已就绪')
        self.set_state('未启动')
        # 重开启动器时探测既有服务：后端已在监听则恢复「运行中」状态，
        # 避免服务实际在跑、界面却显示「未启动」的误导（停止/自检本就不依赖界面状态）。
        def detect_existing():
            try:
                with socket.create_connection(('127.0.0.1', 8000), timeout=1):
                    self.events.put(('resumed', None))
            except OSError:
                pass
        threading.Thread(target=detect_existing, daemon=True).start()
        root.after(150, self.poll)
        root.after(120, self._paint_glass)
        root.after(60, self._apply_titlebar_theme)

    def frame(self, parent, bg=PANEL):
        frame = tk.Frame(parent, bg=bg, highlightthickness=0)
        canvas = tk.Canvas(frame, highlightthickness=0, bd=0, bg=bg)
        canvas.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lower(canvas)          # 铺满的画布显示整屏玻璃图的对应切片
        frame._frost = canvas
        if hasattr(self, '_surfaces'):
            self._surfaces.append(frame)
        return frame

    def card(self, parent, bg=PANEL):
        # 卡片框比玻璃面板内缩 _GLASS_OUT，圆角/阴影/半透明由底层画布绘制
        frame = self.frame(parent, bg)
        if hasattr(self, 'cards'):
            self.cards.append(frame)
        return frame

    def _on_glass_resize(self, _event):
        # ⛔ 旧实现每次 Configure 都清空签名并 after_idle 排队整套重绘：
        #    窗口构建期连发 24 次，每次 ~280ms，合计 6.5s（启动卡顿的根因）。
        job = getattr(self, '_glass_job', None)
        if job:
            try:
                self.r.after_cancel(job)
            except tk.TclError:
                pass
        self._glass_job = self.r.after(120, self._paint_glass)

    def _paint_glass(self):
        """按当前窗口尺寸与各卡片几何重绘磨砂玻璃底（带签名缓存防重绘抖动）。"""
        if not PILL_OK:
            return
        w, h = self.r.winfo_width(), self.r.winfo_height()
        if w < 200 or h < 200:
            return
        rx, ry = self.r.winfo_rootx(), self.r.winfo_rooty()
        geo = [(f.winfo_rootx() - rx, f.winfo_rooty() - ry,
                f.winfo_width(), f.winfo_height()) for f in self.cards]
        sig = (w, h, tuple(geo))
        if sig == self._glass_sig:
            return
        self._glass_sig = sig
        self._collect_surfaces()
        cache = getattr(self, '_wall_cache', None)
        if cache is None or cache[0] != (w, h):
            wall = _wallpaper(w, h)
            cache = ((w, h), wall, _photo_from_image(wall))
            self._wall_cache = cache
        wall, bg_photo = cache[1], cache[2]
        # 旧图留到所有画布重画完再删，避免中间态引用已删除的图像
        old_photos = [ph for ph in getattr(self, '_glass_photos', ()) if ph is not bg_photo]
        self._glass_photos = []
        self._glass_photos.append(bg_photo)
        self.glass.delete('all')
        self.glass.create_image(0, 0, anchor='nw', image=bg_photo)
        out, shadow = _GLASS_OUT, _GLASS_SHADOW
        for frame, (x, y, fw, fh) in zip(self.cards, geo):
            if fw < 30 or fh < 30:
                continue
            left, top = x - out - shadow, y - out - shadow
            right, bottom = x + fw + out + shadow, y + fh + out + shadow
            cw, ch = fw + 2 * (out + shadow), fh + 2 * (out + shadow)
            crop = wall.crop((max(0, left), max(0, top), min(w, right), min(h, bottom)))
            if crop.size != (cw, ch):
                crop = crop.resize((cw, ch), Image.BILINEAR)
            photo = _glass_panel_photo(fw + 2 * out, fh + 2 * out, crop)
            self._glass_photos.append(photo)
            self.glass.create_image(left, top, anchor='nw', image=photo)
            # 卡片框内部：同一块壁纸再糊一层半透明白，形成真正的磨砂透视
            inner = crop.crop((out + shadow, out + shadow,
                               out + shadow + fw, out + shadow + fh))
            frost_img = _frosted_image(fw, fh, inner)
            frame._frost_img = frost_img
        # 整屏「最终玻璃图」= 壁纸 + 各卡片内部磨砂层：只出一张图，
        # 每个容器画布按自身窗口坐标偏移引用它，渐变连续、没有单点纯色带
        comp = wall.convert('RGBA')
        for frame, (x, y, fw, fh) in zip(self.cards, geo):
            img = getattr(frame, '_frost_img', None)
            if img is not None:
                comp.paste(img, (x, y))       # paste 自动裁越界，img 本身不透明
        self._comp = comp
        comp_photo = _photo_from_image(comp)
        self._glass_photos.append(comp_photo)
        for widget in self._surfaces:
            cv = getattr(widget, '_frost', None)
            if cv is None:
                continue
            x = widget.winfo_rootx() - rx
            y = widget.winfo_rooty() - ry
            cv.delete('all')
            cv.create_image(-x, -y, anchor='nw', image=comp_photo)
        self._blend_surfaces(rx, ry, comp)
        # 图片按钮此时才拿到玻璃裁片，重绘一次（缓存命中后 hover/禁用态不再生成）
        for widget in self._surfaces:
            if isinstance(widget, _ImageLabel):
                widget._redraw()
        for ph in old_photos:
            try:
                self.r.tk.call('image', 'delete', str(ph))
            except tk.TclError:
                pass

    def label(self, parent, text, size=11, bold=False, bg=PANEL, fg=TEXT):
        label = tk.Label(parent, text=text, bg=bg, fg=fg, font=('Microsoft YaHei UI', size, 'bold' if bold else 'normal'))
        if hasattr(self, '_surfaces'):
            self._surfaces.append(label)
        return label

    def line(self, parent):
        tk.Frame(parent, height=1, bg=BORDER).pack(fill='x')

    def button(self, parent, text, command, bg=PANEL, side='left', variant=None):
        if PILL_OK:
            btn = PillButton(parent, text=text, command=command, bg=bg,
                             side=side, variant=variant)
            # PNG 的透明阴影边会露出控件自身 background，必须一并融进玻璃底色
            if hasattr(self, '_surfaces'):
                self._surfaces.append(btn)
            return btn
        button = tk.Button(parent, text=text, command=command, bg=bg, fg=TEXT,
                           relief='flat', bd=1, padx=12, pady=9, cursor='hand2',
                           font=('Microsoft YaHei UI', 10))
        button.pack(side=side, padx=3)
        return button

    def _apply_titlebar_theme(self, win=None, rgb=None):
        """Win11 DWM：把系统标题栏/边框/文字染成玻璃色，保留原生拖动、最小化、贴边。"""
        if sys.platform != 'win32':
            return
        try:
            import ctypes
            get_parent = ctypes.windll.user32.GetParent
            get_parent.argtypes = [ctypes.c_void_p]
            get_parent.restype = ctypes.c_void_p
            target, cap = win or self.r, rgb or _CAPTION_RGB
            hwnd = get_parent(target.winfo_id()) or target.winfo_id()
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            dwm.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            dwm.restype = ctypes.c_int
            def cref(rgb):
                r, g, b = rgb
                return (b << 16) | (g << 8) | r
            for attr, value in ((35, cref(cap)),             # DWMWA_CAPTION_COLOR
                                (34, cref(cap)),             # DWMWA_BORDER_COLOR
                                (36, cref((28, 43, 69))),   # DWMWA_TEXT_COLOR
                                (20, 0)):                   # 浅色模式，保证按钮图标深色可见
                v = ctypes.c_int(value)
                dwm(ctypes.c_void_p(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))
        except (AttributeError, OSError, tk.TclError):
            pass        # 非 Win11 / DWM 不可用：保留系统默认标题栏，功能不受影响

    def _glass_crop_for(self, widget):
        """按控件几何从整屏玻璃图裁一块，供图片按钮垫底（越界安全）。"""
        comp = getattr(self, '_comp', None)
        if comp is None:
            return None
        rx, ry = self.r.winfo_rootx(), self.r.winfo_rooty()
        x, y = widget.winfo_rootx() - rx, widget.winfo_rooty() - ry
        w, h = widget.winfo_width(), widget.winfo_height()
        if w < 2 or h < 2:
            return None
        out = Image.new('RGB', (w, h), (244, 248, 255))
        out.paste(comp.convert('RGB'), (-x, -y))
        return out

    def _collect_surfaces(self):
        """把未走 frame()/label() helper 的原生控件也纳入融色（只做一次）。"""
        if getattr(self, '_surfaces_collected', False):
            return
        self._surfaces_collected = True

        def walk(widget):
            for child in widget.winfo_children():
                if (not isinstance(child, (_ImageLabel, tk.Canvas))
                        and isinstance(child, (tk.Label, tk.Entry, tk.Checkbutton, tk.Text))
                        and child not in self._surfaces):
                    self._surfaces.append(child)
                walk(child)
        walk(self.r)

    def _blend_surfaces(self, rx, ry, comp):
        """文字/输入类控件取所在位置的玻璃底色；卡片外的页头不再是 BG 平白块。"""
        for widget in self._surfaces:
            if hasattr(widget, '_frost'):
                continue          # 容器已贴整屏玻璃切片
            try:
                if str(widget.winfo_toplevel()) != str(self.r):
                    continue      # Toplevel 弹窗的控件不属于主窗口玻璃坐标系
                x = widget.winfo_rootx() - rx
                y = widget.winfo_rooty() - ry
                ww, hh = widget.winfo_width(), widget.winfo_height()
                if ww < 2 or hh < 2:
                    continue
                # 大控件（日志区等）取区域平均色，单色块的边界更柔和
                if ww * hh > 20000:
                    box = (max(0, x), max(0, y),
                           min(comp.width, x + ww), min(comp.height, y + hh))
                    if box[2] > box[0] and box[3] > box[1]:
                        rgb = comp.crop(box).resize((1, 1), Image.BOX).getpixel((0, 0))[:3]
                    else:
                        continue
                else:
                    rgb = comp.getpixel((min(comp.width - 1, max(0, int(x + ww / 2))),
                                         min(comp.height - 1, max(0, int(y + hh / 2)))))[:3]
                color = '#%02x%02x%02x' % rgb
                if isinstance(widget, _ImageLabel):
                    # 必须用 tk.Misc.configure 绕过 _ImageLabel.configure 的 bg 变体拦截
                    tk.Misc.configure(widget, background=color, activebackground=color)
                else:
                    tk.Misc.configure(widget, bg=color)
            except (tk.TclError, ValueError, AttributeError):
                continue


    def set_state(self, state):
        self.state = state
        self.badge.config(text='● ' + state, fg=GREEN if state == '运行中' else MUTED)
        self.values[0].config(text=state)
        self.start_btn.config(state='normal' if not self.busy and state != '运行中' else 'disabled')
        # 停止/重启不依赖界面状态：服务可能是启动器之外拉起的（或启动器重开后状态回到未启动），
        # 只要当前没有操作在执行，就允许停止，避免有残留进程却点不动按钮。
        for button in (self.stop_btn, self.restart_btn):
            button.config(state='normal' if not self.busy else 'disabled')

    def out(self, text):
        for line in text.splitlines():
            level = '错误' if any(x in line.lower() for x in ['error', 'exception', '失败', '错误']) else '警告' if any(x in line.lower() for x in ['warn', '警告']) else '信息'
            self.entries.append((level, time.strftime('%H:%M:%S') + '  ' + line))
        self.entries = self.entries[-5000:]
        self.render()

    def render(self):
        self.log.config(state='normal')
        self.log.delete('1.0', 'end')
        for level, line in self.entries:
            if self.filter in ('全部', level):
                self.log.insert('end', line + '\n', level)
        self.log.config(state='disabled')
        if self.auto.get():
            self.log.see('end')
        self.values[3].config(text=str(len(self.entries)))
        for level, button in self.tabs.items():
            count = sum(1 for item in self.entries if level == '全部' or item[0] == level)
            button.config(text=f'{level} {count}', bg=BORDER if level == self.filter else PANEL)

    def select(self, level):
        self.filter = level
        self.render()

    def clear(self):
        self.entries.clear()
        self.render()

    def copy(self):
        self.r.clipboard_clear()
        self.r.clipboard_append(self.log.get('1.0', 'end-1c'))

    def open_logs(self):
        path = self.home / 'runtime/logs'
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    # ── TIF 金字塔转换：把普通/外挂 .ovr 金字塔的影像转成「内嵌金字塔 + 压缩」的
    # 浏览器友好版（前端叠加本地 TIF 只认内嵌金字塔）。实际转换由 bundled Python
    # 跑 scripts/build_web_tif.py，进度经 stdout 进运行日志。

    def bundled_python(self):
        for candidate in (self.home / 'runtime/windows/python/python.exe', Path(sys.executable)):
            if candidate.is_file():
                return candidate
        return None

    def convert_tif(self):
        if self.tif_running:
            messagebox.showinfo('TIF 金字塔转换', '已有转换任务在进行，请等待完成（进度见运行日志）。')
            return
        python = self.bundled_python()
        if python is None:
            messagebox.showerror('TIF 金字塔转换', '未找到系统自带 Python（runtime\\windows\\python\\python.exe），无法转换。')
            return
        script = self.home / 'scripts' / 'build_web_tif.py'
        if not script.is_file():
            messagebox.showerror('TIF 金字塔转换', '未找到转换脚本：' + str(script))
            return
        src = filedialog.askopenfilename(
            title='选择要转换的 TIF 影像',
            initialdir=str(self.home / 'datas') if (self.home / 'datas').is_dir() else str(self.home),
            filetypes=[('TIF 影像', '*.tif *.tiff'), ('全部文件', '*.*')])
        if not src:
            return
        if messagebox.askyesno(
                'TIF 金字塔转换',
                '将把影像转换为「内嵌金字塔 + 无损压缩」版本：\n' + src +
                '\n\n输出为同目录下的 *_web.tif（不改动原文件）。'
                '\n大影像转换需要几分钟，进度见运行日志。是否继续？'):
            self.tif_running = True
            self.tif_btn.config(state='disabled')
            self.out('开始 TIF 金字塔转换：' + src)

            def worker():
                try:
                    command = [str(python), str(script), src]
                    process = subprocess.Popen(
                        command, cwd=self.home, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        encoding='utf-8', errors='replace',
                        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    dst_holder = []

                    def reader():
                        for line in process.stdout:
                            text = line.rstrip('\r\n')
                            if text.startswith('TIF_DONE'):
                                dst_holder.append(text[len('TIF_DONE'):].strip())
                            self.events.put(('tif_log', text))

                    threading.Thread(target=reader, daemon=True).start()
                    code = process.wait()
                    if code == 0:
                        self.events.put(('tif_done', dst_holder[0] if dst_holder else None))
                    else:
                        self.events.put(('tif_failed', code))
                except Exception as exc:  # noqa: BLE001
                    self.events.put(('tif_failed', str(exc)))

            threading.Thread(target=worker, daemon=True).start()

    def finish_tif(self, ok, detail):
        """转换收尾（poll 主线程调用）：恢复按钮 + 结果提示 + 可选发布到服务器影像库。"""
        self.tif_running = False
        self.tif_btn.config(state='normal')
        if not ok:
            self.out('错误：TIF 金字塔转换失败（' + str(detail) + '），详情见运行日志。')
            messagebox.showerror('TIF 金字塔转换', '转换失败，请查看运行日志中的错误信息。')
            return
        self.out('TIF 金字塔转换完成：' + (detail or '输出路径见运行日志'))
        publish = messagebox.askyesno(
            'TIF 金字塔转换',
            '转换完成：\n' + (detail or '')
            + '\n\n是否发布到服务器影像库？发布后所有用户在系统里「叠加TIF → 服务器影像」'
              '可直接选择（按需分块加载，无需每台电脑拷贝）。')
        if not publish:
            return
        if not detail or not Path(detail).is_file():
            messagebox.showerror('发布影像', '转换产物不存在，无法发布：' + str(detail))
            return
        target_dir = self.home / 'backend' / 'storage' / 'tif_imagery'
        dest = target_dir / Path(detail).name
        if dest.exists() and not messagebox.askyesno('发布影像', '服务器影像库已有同名文件，覆盖？\n' + str(dest)):
            return
        self.out('开始发布影像到服务器：' + str(dest))
        self.tif_btn.config(state='disabled', text='发布中...')

        def worker():
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(detail, dest)
                self.events.put(('tif_published', str(dest)))
            except OSError as exc:
                self.events.put(('tif_publish_failed', str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    # ── 内网穿透 (frp) 管理 ─────────────────────────────────────
    # frpc.exe 随包分发在 runtime\windows\frp；frps.exe 是公网 VPS 侧的
    # 服务端（不归本机管，仅供需要时拷走部署）。启动器职责：编辑 frpc.toml
    # 的关键字段、启停 frpc、把「公网IP:公网端口 + APK路径」同步进字典
    # app_download（二维码 / 农户门户地址源，PSQL 直写，密码取 runtime.env）。

    def frp_dir(self):
        return self.home / 'runtime' / 'windows' / 'frp'

    @staticmethod
    def parse_frpc_toml(text):
        """从 frpc.toml 抽取面板字段；解析不到返回空串（由表单默认值兜底）。"""
        def grab(pattern):
            match = re.search(pattern, text, re.MULTILINE)
            return match.group(1).strip() if match else ''
        return {
            'frp_server': grab(r'^\s*serverAddr\s*=\s*["\']([^"\']*)["\']'),
            'frp_server_port': grab(r'^\s*serverPort\s*=\s*(\d+)'),
            'frp_token': grab(r'^\s*auth\.token\s*=\s*["\']([^"\']*)["\']'),
            'frp_local_port': grab(r'^\s*localPort\s*=\s*(\d+)'),
            'frp_remote_port': grab(r'^\s*remotePort\s*=\s*(\d+)'),
        }

    def load_frp_config(self):
        """启动时读 frpc.toml 回填表单；frpc.exe 缺失时面板降级为提示。"""
        toml = self.frp_dir() / 'frpc.toml'
        values = self.parse_frpc_toml(toml.read_text(encoding='utf-8-sig')) if toml.is_file() else {}
        defaults = {'frp_server': '', 'frp_server_port': '7003', 'frp_token': '',
                    'frp_local_port': '8000', 'frp_remote_port': '18000', 'frp_apk_path': '/downloads/rural.apk'}
        for key, var in self.frp_vars.items():
            var.set(values.get(key) or defaults.get(key, ''))
        if not (self.frp_dir() / 'frpc.exe').is_file():
            # 只禁启动/停止（没 frpc.exe 拉不起进程）；保存配置始终可用——
            # 它只写 frpc.toml 和同步字典，允许先把配置存好、补装 frp 后直接启动。
            for button in (self.frp_start_btn, self.frp_stop_btn):
                button.config(state='disabled')
            self.frp_note.config(text='未随包安装 frp（runtime\\windows\\frp 缺失）')
        self.update_frp_url()

    def update_frp_url(self):
        ip = self.frp_vars['frp_server'].get().strip()
        remote = self.frp_vars['frp_remote_port'].get().strip()
        path = self.frp_vars['frp_apk_path'].get().strip()
        if not ip or not remote:
            self.frp_url.config(text='')
            return
        self.frp_url.config(text=f'系统入口 http://{ip}:{remote}/login    APK 下载 http://{ip}:{remote}{path}')

    def frp_config_valid(self, values, allow_empty_ip):
        """校验表单；非法时弹窗提示并返回 None，合法返回 (ip, sport, lport, rport)。"""
        titles = {'frp_server_port': '服务器端口', 'frp_local_port': '本地端口', 'frp_remote_port': '公网访问端口'}
        for key, title in titles.items():
            port = values[key]
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                messagebox.showwarning('frp 配置', f'{title}必须是 1-65535 的数字，当前：{port or "（空）"}')
                return None
        if re.search(r'["\'\\]', values['frp_token']):
            messagebox.showwarning('frp 配置', 'Token 不能包含引号或反斜杠。')
            return None
        ip = values['frp_server']
        if not ip:
            if allow_empty_ip:
                return '', int(values['frp_server_port']), int(values['frp_local_port']), int(values['frp_remote_port'])
            messagebox.showwarning('frp 配置', '请填写公网服务器 IP / 域名（frps 所在机器）。')
            return None
        if not re.match(r'^[A-Za-z0-9.\-_]+$', ip):
            messagebox.showwarning('frp 配置', '公网服务器 IP / 域名格式不正确。')
            return None
        return ip, int(values['frp_server_port']), int(values['frp_local_port']), int(values['frp_remote_port'])

    def save_frp(self):
        values = {key: var.get().strip() for key, var in self.frp_vars.items()}
        parsed = self.frp_config_valid(values, allow_empty_ip=True)
        if parsed is None:
            return
        ip, sport, lport, rport = parsed
        if not ip and not messagebox.askyesno(
                'frp 配置', '公网服务器 IP 为空：配置将只保存端口，frp 不会自启、字典也不同步。继续？'):
            return
        token = values['frp_token']
        lines = [
            '# 由 RurallandLauncher「保存配置」生成；手工修改后重启 frpc 生效。',
            f'serverAddr = "{ip}"',
            f'serverPort = {sport}',
            '',
            'auth.method = "token"',
            f'auth.token = "{token}"',
            '',
            '[[proxies]]',
            # 代理名带 remotePort：同一台 frps 上多套部署各占一个 remotePort，
            # 名字跟着走天然不撞（撞名会导致后注册的代理被 frps 拒绝）。
            f'name = "web-{rport}"',
            'type = "tcp"',
            'localIP = "127.0.0.1"',
            f'localPort = {lport}',
            f'remotePort = {rport}',
            '',
        ]
        toml = self.frp_dir() / 'frpc.toml'
        try:
            toml.write_text('\n'.join(lines), encoding='utf-8')
        except OSError as exc:
            messagebox.showerror('frp 配置', '写入 frpc.toml 失败：' + str(exc))
            return
        self.out(f'frp 配置已保存：{toml}')
        self.update_frp_url()
        if ip:
            # 同步字典 app_download（DB 没起会失败并挂起，系统启动后自动重试）
            threading.Thread(target=self.sync_app_download_worker,
                             args=(ip, str(rport), values['frp_apk_path']), daemon=True).start()
        if self.frp_running:
            self.out('frpc 正在运行，正在按新配置重启...')
            self.stop_frp(silent=True)
            self.start_frp()
        else:
            self.out('配置未生效：点击「启动 frp」，或配置了公网 IP 后随「启动系统」自动拉起。')

    def sync_app_download_worker(self, ip, port, path):
        sql = self.build_app_download_sql(ip, port, path)
        if sql is None:
            self.events.put(('frp_synced', '未填写公网 IP，跳过字典同步'))
            return
        ok, detail = self.run_psql(sql)
        if ok:
            self.events.put(('frp_synced', None))
        else:
            self.frp_sync_pending = (ip, port, path)
            self.events.put(('frp_sync_failed', detail))

    def retry_sync_worker(self, ip, port, path):
        """系统启动成功后重试挂起的字典同步（DB 已就绪，一般一次成功）。"""
        sql = self.build_app_download_sql(ip, port, path)
        if sql is None:
            self.frp_sync_pending = None
            return
        ok, detail = self.run_psql(sql)
        if ok:
            self.frp_sync_pending = None
            self.events.put(('frp_synced', None))
        else:
            self.events.put(('frp_sync_retry_failed', detail))

    @staticmethod
    def build_app_download_sql(ip, port, path):
        """字典 app_download 的 upsert：先 UPDATE 再补缺 INSERT（对齐 seed 口径，不覆盖空值以外的键）。"""
        def literal(value):
            return "'" + value.replace("'", "''") + "'"

        items = [('ip', ip, 0, '外网下载服务器的 IP 或域名。例：221.226.214.70'),
                 ('port', port, 1, '外网下载端口，留空按默认 80。例：8090')]
        if path:
            items.append(('path', path, 2, '下载路径（URL 中 IP:端口 后面的部分）。安装包放 backend\\storage\\app-downloads\\ 下，填 /downloads/<文件名>，例：/downloads/rural.apk'))
        statements = []
        for key, value, sort, remark in items:
            if not value:
                continue
            statements.append(
                f"UPDATE dictionary_items SET item_name = {literal(value)}, enabled = TRUE "
                f"WHERE dict_type = 'app_download' AND item_value = '{key}';\n"
                "INSERT INTO dictionary_items (dict_type, dict_name, item_value, item_name, sort_order, enabled, remark) "
                f"SELECT 'app_download', '手机App下载地址（外网）', '{key}', {literal(value)}, {sort}, TRUE, {literal(remark)} "
                f"WHERE NOT EXISTS (SELECT 1 FROM dictionary_items WHERE dict_type = 'app_download' AND item_value = '{key}');")
        return '\n'.join(statements) or None

    def db_connect_args(self):
        """从 runtime\.state\runtime.env 读 DB 连接参数（start-all/init 写入）。"""
        env = {}
        path = self.home / 'runtime' / '.state' / 'runtime.env'
        if path.is_file():
            for line in path.read_text(encoding='utf-8-sig').splitlines():
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, _, value = line.partition('=')
                    env[key.strip()] = value.strip()
        return {'host': env.get('DATABASE_HOST', '127.0.0.1'), 'port': env.get('DATABASE_PORT', '15432'),
                'name': env.get('DATABASE_NAME', 'erlunyanbao'),
                'user': env.get('DATABASE_USER', 'RurallandContractExtension'),
                'password': env.get('DATABASE_PASSWORD', '')}

    def run_psql(self, sql):
        """随包 psql 执行 SQL；返回 (ok, 输出或失败原因)。DB 未启动等静默为失败。

        SQL 走 stdin 且显式 PGCLIENTENCODING=UTF8：-c 命令行参数在中文
        Windows 上会被按本地代码页（GBK）转字节，含中文 remark 的 upsert
        会报 invalid byte sequence for encoding "UTF8"（e2e 实锤）。
        """
        psql = self.home / 'runtime' / 'windows' / 'postgresql' / 'bin' / 'psql.exe'
        if not psql.is_file():
            return False, '未找到 psql：runtime\\windows\\postgresql\\bin\\psql.exe'
        db = self.db_connect_args()
        env = {**os.environ, 'PGPASSWORD': db['password'], 'PGCONNECT_TIMEOUT': '3', 'PGCLIENTENCODING': 'UTF8'}
        try:
            result = subprocess.run(
                [str(psql), '-X', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1', '-h', db['host'],
                 '-p', db['port'], '-U', db['user'], '-d', db['name'], '-f', '-'],
                input=sql.encode('utf-8'), capture_output=True,
                env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        if result.returncode != 0:
            return False, (result.stderr or b'').decode('utf-8', 'replace').strip() or f'psql 退出码 {result.returncode}'
        return True, (result.stdout or b'').decode('utf-8', 'replace').strip()

    def prefill_apk_path(self):
        """启动时尝试从字典 app_download 回填已配置的 ip/port/path（DB 没起就跳过）。"""
        # 两列输出靠 psql 的 | 分隔符切分；不用 || 拼接，避免特殊字符传参歧义
        ok, out = self.run_psql(
            "SELECT item_value, item_name FROM dictionary_items "
            "WHERE dict_type = 'app_download' AND enabled AND item_name <> ''")
        if not ok or not out:
            return
        rows = {}
        for line in out.splitlines():
            key, _, value = line.partition('|')
            if key and value:
                rows[key.strip()] = value.strip()
        if rows:
            self.events.put(('frp_prefill', rows))

    def maybe_autostart_frp(self):
        """系统启动成功后：frpc.toml 配置了公网 IP 且 frpc 未运行 → 自动拉起。"""
        toml = self.frp_dir() / 'frpc.toml'
        if not (self.frp_dir() / 'frpc.exe').is_file() or not toml.is_file():
            return
        cfg = self.parse_frpc_toml(toml.read_text(encoding='utf-8-sig'))
        if not cfg.get('frp_server'):
            return
        if self.frp_running:
            self.out('frp：frpc 已在运行，跳过随系统自启')
            return
        self.start_frp(auto=True)

    def start_frp(self, auto=False):
        frpc = self.frp_dir() / 'frpc.exe'
        toml = self.frp_dir() / 'frpc.toml'
        if not frpc.is_file() or not toml.is_file():
            messagebox.showerror('启动 frp', '未找到 frpc.exe 或 frpc.toml：\n' + str(self.frp_dir()))
            return
        cfg = self.parse_frpc_toml(toml.read_text(encoding='utf-8-sig'))
        if not cfg.get('frp_server'):
            messagebox.showinfo('启动 frp', '尚未配置公网服务器 IP，请先填写并「保存配置」。')
            return
        if self.frp_running or (self.frpc_proc and self.frpc_proc.poll() is None):
            self.out('frp 已在运行，无需重复启动')
            return
        log_dir = self.home / 'runtime' / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        # 输出重定向到日志文件而非管道：启动器关闭后 frpc 继续驻留，管道写满会卡死 frpc
        log_file = (log_dir / 'frpc.log').open('ab')
        try:
            self.frpc_proc = subprocess.Popen(
                [str(frpc), '-c', str(toml)], cwd=str(self.frp_dir()),
                stdout=log_file, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            log_file.close()
            # WinError 5 实锤（2026-12-02）：Defender 把 frpc 判为 PUA:Win32/FRProxy
            # 拦截进程创建，文件和权限都正常也照样拒绝执行。
            hint = ''
            if getattr(exc, 'winerror', None) == 5:
                hint = ('\n极可能被杀毒软件（Windows Defender 等）拦截：请双击运行'
                        ' scripts\\add-defender-exclusion.cmd 把 frp 目录加入白名单后重试。')
            self.out('错误：frp 启动失败：' + str(exc) + hint)
            messagebox.showerror('启动 frp',
                                 'frp 启动失败：' + str(exc) + hint + '\n\n详情见运行日志。')
            return
        log_file.close()
        prefix = '随系统自启 frp' if auto else 'frp 已启动'
        self.out(f'{prefix}：{cfg["frp_server"]}，本地 {cfg["frp_local_port"]} → 公网 {cfg["frp_remote_port"]}'
                 f'（日志 runtime\\logs\\frpc.log）')

    def stop_frp(self, silent=False):
        stopped = False
        if self.frpc_proc and self.frpc_proc.poll() is None:
            self.frpc_proc.terminate()
            try:
                self.frpc_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.frpc_proc.kill()
            stopped = True
        # 兜底 taskkill：清掉启动器重开后失去句柄的残留 frpc
        try:
            result = subprocess.run(['taskkill', '/IM', 'frpc.exe', '/F'], capture_output=True,
                                    text=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
            if result.returncode == 0:
                stopped = True
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not silent:
            self.out('frp 已停止' if stopped else 'frp 未在运行')

    def detect_frpc(self):
        """tasklist 探测 frpc 进程；探测失败返回 None（界面保持上次状态）。"""
        try:
            result = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq frpc.exe', '/NH', '/FO', 'CSV'],
                                    capture_output=True, text=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=6)
            return 'frpc.exe' in (result.stdout or '').lower()
        except (OSError, subprocess.TimeoutExpired):
            return None

    def frp_watch(self):
        while True:
            self.events.put(('frp_status', self.detect_frpc()))
            time.sleep(5)

    def system_url(self):
        """系统访问地址：优先用当前机器 IP，取不到时退回本机回环地址。"""
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = '127.0.0.1'
        return f'http://{ip}:8000/login'

    def _server_addresses(self):
        """手机 App 要填的「服务器根地址」候选（内网 + frp 公网，按需）。"""
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = '127.0.0.1'
        local_port = self.frp_vars['frp_local_port'].get().strip() or '8000'
        entries = [('内网地址', f'http://{ip}:{local_port}')]
        pub_ip = self.frp_vars['frp_server'].get().strip()
        remote = self.frp_vars['frp_remote_port'].get().strip()
        if pub_ip and remote:
            entries.append(('公网地址 (frp)', f'http://{pub_ip}:{remote}'))
        return entries

    def show_server_qr(self):
        """服务器地址二维码：手机 App「服务器设置 → 扫码填入」扫这里，免手输地址。"""
        if segno is None:
            messagebox.showinfo('服务器地址二维码', '当前环境缺少二维码组件（segno），请在手机上手动填写服务器地址。')
            return
        entries = self._server_addresses()

        # 两个地址一次只显示一个码；统一贴进 320×320 白画布，切换时尺寸不变。
        # PhotoImage 必须挂在窗口属性上防 GC（Tk 的经典坑：局部变量回收后图片空白）
        qr_images = []
        for title, url in entries:
            qr = segno.make(url, error='m')
            border = 3
            scale = max(1, 300 // (len(qr.matrix) + 2 * border))
            buf = io.BytesIO()
            qr.save(buf, kind='png', scale=scale, border=border,
                    dark='#1f2d3d', light='#ffffff')
            tile = Image.open(buf).convert('RGB')
            tile_canvas = Image.new('RGB', (320, 320), '#ffffff')
            tile_canvas.paste(tile, ((320 - tile.width) // 2, (320 - tile.height) // 2))
            out = io.BytesIO()
            tile_canvas.save(out, format='PNG')
            qr_images.append(tk.PhotoImage(data=base64.b64encode(out.getvalue()).decode('ascii')))

        hint = ('点上方按钮切换内网 / 公网，一次只显示一个二维码。\n'
                '手机 App：登录页底部「后端地址」→「扫码填入」，\n'
                '把二维码放进取景框即自动识别填入。\n'
                '内网需同局域网；公网需已启动 frp。')

        # 按最宽一行动态定窗口宽度：标题含长 URL、提示文字都不被裁切。
        # ⛔ 用 Tk 自身字体测量（与 Canvas 渲染同一坐标系），PIL 字体会偏小导致截断。
        import tkinter.font as tkfont

        def text_w(s, size, bold=False):
            f = tkfont.Font(family='Microsoft YaHei UI', size=size,
                            weight='bold' if bold else 'normal')
            return f.measure(s)

        content_w = 320
        for title, url in entries:
            content_w = max(content_w, text_w(f'{title}（{url}）', 11, True))
        for line in hint.splitlines():
            content_w = max(content_w, text_w(line, 10))
        PAD, QR = 26, 320
        WIN_W = PAD * 2 + content_w + 8
        TAB_Y, TAB_H = 14, 48
        TITLE_Y = TAB_Y + TAB_H + 4
        QR_Y = TITLE_Y + 26
        HINT_Y = QR_Y + QR + 14
        WIN_H = HINT_Y + 5 * 18 + 20

        win = tk.Toplevel(self.r)
        win.title('服务器地址二维码 | 手机 App 扫码填入')
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.r)
        win.geometry(f'{WIN_W}x{WIN_H}')
        win._qr_images = qr_images

        # 整窗磨砂玻璃图。文字/二维码/按钮全部画在同一张 Canvas 上，
        # ⛔ 不再用 tk.Label/Frame 承载文字：它们的不透明 bg 是「一条条底色」的根源。
        wall_img = _wallpaper(WIN_W, WIN_H)
        frosted = wall_img.convert('RGBA')
        wall_img = Image.alpha_composite(
            frosted, Image.new('RGBA', frosted.size, (255, 255, 255, 150))).convert('RGB')
        win._qr_wall = _photo_from_image(wall_img)

        class _DialogGlass:
            """给弹窗里的图片按钮提供「相对弹窗」的玻璃裁片（主窗口那套坐标不适用）。"""

            def __init__(self):
                self.r = win     # _ImageLabel._redraw 的 gkey 缓存键会读 app.r

            def _glass_crop_for(self, widget):
                x = widget.winfo_rootx() - win.winfo_rootx()
                y = widget.winfo_rooty() - win.winfo_rooty()
                w, h = widget.winfo_width(), widget.winfo_height()
                if w < 2 or h < 2:
                    return None
                out = Image.new('RGB', (w, h), (244, 248, 255))
                out.paste(wall_img, (-x, -y))
                return out

        win._glass_app = _DialogGlass()
        win.update_idletasks()

        canvas = tk.Canvas(win, highlightthickness=0, bd=0, bg=BG,
                           width=WIN_W, height=WIN_H)
        canvas.pack(fill='both', expand=True)
        canvas.create_image(0, 0, anchor='nw', image=win._qr_wall)

        title_item = canvas.create_text(
            PAD, TITLE_Y, anchor='nw', text='',
            font=('Microsoft YaHei UI', 11, 'bold'), fill=TEXT)
        canvas.create_text(PAD, HINT_Y, anchor='nw', text=hint,
                           font=('Microsoft YaHei UI', 10), fill='#41536f', justify='left')
        qr_item = canvas.create_image(PAD, QR_Y, anchor='nw', image=qr_images[0])

        tabs = []
        if len(entries) > 1:
            tx = PAD
            for index, (tab_title, _url) in enumerate(entries):
                btn = self.button(win, tab_title, lambda i=index: select(i), bg=PANEL)
                # 不污染主窗口的融色清单
                if hasattr(self, '_surfaces') and btn in self._surfaces:
                    self._surfaces.remove(btn)
                btn.pack_forget()
                canvas.create_window(tx, TAB_Y, anchor='nw', window=btn)
                tabs.append(btn)
                tx += btn.winfo_reqwidth() + 12

        def select(index):
            title, url = entries[index]
            canvas.itemconfig(title_item, text=f'{title}（{url}）')
            canvas.itemconfig(qr_item, image=qr_images[index])
            for pos, btn in enumerate(tabs):
                # 触发 PillButton 重绘：按钮 PNG 垫入它正后方的玻璃切片，透明边不再露白托盘
                btn.config(bg=BORDER if pos == index else PANEL)

        win.update()               # 先让 Toplevel 映射，按钮 root 坐标才准确
        select(0)
        # 弹窗按整屏居中（固定尺寸，切换不跳）
        ww, wh = win.winfo_width(), win.winfo_height()
        win.geometry(f'+{(win.winfo_screenwidth() - ww) // 2}+{(win.winfo_screenheight() - wh) // 2}')
        self._apply_titlebar_theme(win, (212, 230, 248))
        win.lift()

    def active_services(self):
        """返回仍在监听的服务名，用于阻止「未启动」状态误删正在使用的数据。"""
        active = []
        for name, port in [('PostgreSQL', 15432), ('Redis', 16379), ('GeoServer', 8080), ('后端', 8000), ('AI助手', 8010)]:
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.5):
                    active.append(f'{name}({port})')
            except OSError:
                continue
        return active

    @staticmethod
    def _force_remove(func, path, _exc_info):
        """删除只读文件时先去掉只读属性再重试。"""
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            raise

    def clear_data(self):
        """清空 runtime/data 下的全部文件和文件夹（仅系统未启动时可用）。"""
        if self.busy or self.state in ('启动中', '停止中'):
            messagebox.showinfo('清空数据', '系统正在启动或停止，请稍后再试。')
            return
        if self.state == '运行中':
            messagebox.showinfo('清空数据', '请先点击「停止系统」，停止后再清空数据。')
            return
        # 状态可能是启动器启动前就已存在的外部服务，再按端口兜底确认一次。
        active = self.active_services()
        if active:
            messagebox.showinfo('清空数据', '以下服务仍在运行：' + '、'.join(active) + '\n请先停止系统后再清空数据。')
            return
        data_dir = self.home / 'runtime' / 'data'
        if not data_dir.is_dir():
            messagebox.showinfo('清空数据', f'数据目录不存在：\n{data_dir}')
            return
        if not messagebox.askyesno('清空数据', '本操作将删除当前系统下的所有数据，请慎重检查后操作！！！'):
            return
        # 顺带重跑安装配置：坐标系/行政区码固化在数据库里，清空后正好可以重新选。
        # 不真的重跑 install.ps1——启动器的 PowerShell 是无窗口非交互宿主，Read-Host 拿不到输入；
        # install.ps1 的体力活（initdb、建库）由 start-all.ps1 在下次启动时自动补齐。
        reconfigure = messagebox.askyesno(
            '清空数据',
            '清空完成后是否重新进行安装配置（目标坐标系 / 行政区划代码）？\n\n'
            '选「是」：清空后弹出配置窗口，下次启动按新配置重建空环境。\n'
            '选「否」：保留现有配置，下次启动按原配置重建。')
        self.busy = True
        self.address.config(text='正在清空数据...')
        self.out('开始清空数据目录：' + str(data_dir))

        def worker():
            removed, errors = 0, []
            for item in list(data_dir.iterdir()):
                try:
                    if item.is_dir() and not item.is_symlink():
                        shutil.rmtree(item, onerror=self._force_remove)
                    else:
                        item.unlink()
                    removed += 1
                except OSError as exc:
                    errors.append(f'{item.name}: {exc}')
            self.events.put(('cleared', (removed, errors, reconfigure)))

        threading.Thread(target=worker, daemon=True).start()

    def reconfigure(self):
        """清空数据后重新收集安装配置（坐标系 / 行政区划码），写入 backend\\.env。

        等价于重跑 install.ps1 的交互部分；initdb、建库等体力活由 start-all.ps1
        在下次启动时自动补齐（pgdata 已清空会重新 initdb，空间表由后端 bootstrap 重建）。
        """
        self.out('开始重新安装配置（目标坐标系 / 行政区划代码）...')
        result = self.setup_dialog(
            title='重新安装配置',
            confirm_text='保存配置',
            heading='请确认部署地的两项配置（将写入 backend\\.env，坐标系首次启动后固化不可改）')
        if result is None:
            self.out('已取消重新配置：backend\\.env 保留原 TARGET_SRID / REGION_SEED_COUNTIES，下次启动仍按原配置初始化。')
            return
        srid, counties = result
        self.write_env_value('TARGET_SRID', str(srid))
        if counties:
            self.write_env_value('REGION_SEED_COUNTIES', counties)
        else:
            # 这次明确选择不自动建区域树：必须清掉旧码，否则残留配置会把旧区域树灌回"空环境"。
            self.remove_env_key('REGION_SEED_COUNTIES')
        self.out('新安装配置已写入 backend\\.env：TARGET_SRID=' + str(srid)
                 + '，REGION_SEED_COUNTIES=' + (counties if counties else '（未配置，跳过区域自动建树）'))
        messagebox.showinfo('重新安装配置', '配置已保存。点击「启动系统」即可按新配置重建空环境。')

    def open_system(self):
        """在默认浏览器中打开系统界面。"""
        url = self.url or self.system_url()
        try:
            with urlopen(url, timeout=2):
                pass
        except HTTPError:
            # 服务有响应（如 401/403）说明已启动，照常打开浏览器。
            pass
        except (URLError, OSError):
            messagebox.showinfo('打开系统', '系统尚未启动，请先点击「启动系统」。')
            return
        webbrowser.open(url)
        self.out('已在浏览器打开：' + url)

    def check(self):
        def worker():
            count = 0
            for name, port in [('PostgreSQL', 15432), ('Redis', 16379), ('GeoServer', 8080), ('后端', 8000), ('AI助手', 8010)]:
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=1):
                        count += 1
                    self.events.put(('log', f'{name}: 端口 {port} 可连接'))
                except OSError:
                    self.events.put(('log', f'警告：{name} 端口 {port} 无响应'))
            self.events.put(('modules', count))
        threading.Thread(target=worker, daemon=True).start()

    # ── 首次安装配置：控制中心是非交互宿主，install.ps1 的 Read-Host 拿不到输入
    # （2026-11-10 实踩：目标机直接点「启动系统」报"目标坐标系尚未配置"）。
    # 预检到未安装且未配置 TARGET_SRID 时，先弹窗收集配置写入 backend\.env，
    # 再走正常启动，install.ps1 读到配置即全程零输入。

    @staticmethod
    def parse_srid(text):
        """带号 25-45 → EPSG 4488+带号；或直接接受 EPSG 4513-4533。"""
        if not text or not text.isdigit():
            raise ValueError('带号必须是数字：25-45 的带号，或 EPSG 代码 4513-4533。')
        value = int(text)
        if 25 <= value <= 45:
            return 4488 + value
        if 4513 <= value <= 4533:
            return value
        raise ValueError('带号超出范围：请输入 25-45 的带号，或 EPSG 代码 4513-4533。')

    @staticmethod
    def parse_counties(text):
        """区县码：6 位数字，多个用逗号分隔；空 = 跳过区域自动建树。"""
        if not text:
            return None
        parts = [p.strip() for p in re.split(r'[，,;；、]', text) if p.strip()]
        bad = [p for p in parts if not re.match(r'^\d{6}$', p)]
        if bad:
            raise ValueError('行政区划码必须是 6 位数字，收到：' + '、'.join(bad))
        return ','.join(parts) if parts else None

    def read_env_text(self):
        path = self.home / 'backend' / '.env'
        if path.is_file():
            return path.read_text(encoding='utf-8-sig')
        return ''

    @staticmethod
    def env_value(text, key):
        match = re.search(rf'^\s*{key}\s*=\s*(.*)$', text, re.MULTILINE)
        return match.group(1).strip() if match else None

    def write_env_value(self, key, value):
        """覆盖写单个键，保留 .env 其余行；UTF-8 无 BOM（pydantic-settings 不认 BOM）。"""
        path = self.home / 'backend' / '.env'
        lines = [l for l in self.read_env_text().splitlines() if not re.match(rf'^\s*{key}\s*=', l)]
        lines.append(f'{key}={value}')
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def remove_env_key(self, key):
        """从 .env 删除单个键；键不存在或文件不在时静默返回。"""
        path = self.home / 'backend' / '.env'
        if not path.is_file():
            return
        lines = [l for l in self.read_env_text().splitlines() if not re.match(rf'^\s*{key}\s*=', l)]
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def needs_setup(self):
        """已安装（有 installed.json 标记）或已配置 TARGET_SRID 都视为不用弹窗。"""
        if (self.home / 'runtime' / '.state' / 'installed.json').is_file():
            return False
        return not self.env_value(self.read_env_text(), 'TARGET_SRID')

    def setup_dialog(self, title='首次安装配置', confirm_text='✔  保存并启动', heading='首次安装需要两项配置（将写入 backend\\.env）'):
        """模态对话框收集安装配置，返回 (srid, counties) 或取消时 None。"""
        dialog = tk.Toplevel(self.r)
        dialog.title(title)
        dialog.geometry('620x540')
        dialog.minsize(620, 540)
        dialog.configure(bg=BG)
        dialog.transient(self.r)
        dialog.grab_set()

        header = tk.Frame(dialog, bg=BG)
        header.pack(fill='x', padx=24, pady=(20, 4))
        self.label(header, heading, 13, True, bg=BG).pack(anchor='w')
        tk.Label(header, text='目标坐标系用于地图投影，初始化后不可更改，请按项目所在县经度选择。',
                 bg=BG, fg=MUTED, font=('Microsoft YaHei UI', 10)).pack(anchor='w', pady=(4, 0))

        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill='both', expand=True, padx=24, pady=(12, 0))

        self.label(body, '① 目标坐标系带号（必填）', 11, True).pack(anchor='w', padx=16, pady=(14, 4))
        srid_entry = tk.Entry(body, font=('Microsoft YaHei UI', 11), relief='flat', bd=0, highlightthickness=1, highlightbackground=BORDER)
        srid_entry.pack(fill='x', padx=16, ipady=6)
        tk.Label(body, text='3 度带：填 25-45 的带号（中央子午线 = 带号×3°），或直接填 EPSG 代码 4513-4533。\nEPSG = 4488 + 带号。例：39 带（117°E）= 4527，40 带（120°E）= 4528。',
                 bg=PANEL, fg=MUTED, font=('Microsoft YaHei UI', 9), wraplength=540, justify='left').pack(anchor='w', padx=16, pady=(4, 10))

        self.label(body, '② 区县行政区划代码（可选，6 位数字）', 11, True).pack(anchor='w', padx=16, pady=(0, 4))
        county_entry = tk.Entry(body, font=('Microsoft YaHei UI', 11), relief='flat', bd=0, highlightthickness=1, highlightbackground=BORDER)
        county_entry.pack(fill='x', padx=16, ipady=6)
        tk.Label(body, text='国家统计局县级码（如 150523）或市级码（末两位 00，初始化全市旗县），多个用逗号分隔。\n留空则跳过区域自动建树，之后可在系统「区域管理」里手工维护。',
                 bg=PANEL, fg=MUTED, font=('Microsoft YaHei UI', 9), wraplength=540, justify='left').pack(anchor='w', padx=16, pady=(4, 10))

        result = {'srid': None, 'counties': None}

        def confirm(_event=None):
            try:
                srid = self.parse_srid(srid_entry.get().strip())
                counties = self.parse_counties(county_entry.get().strip())
            except ValueError as exc:
                messagebox.showwarning('首次安装配置', str(exc), parent=dialog)
                return
            result['srid'], result['counties'] = srid, counties
            dialog.destroy()

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill='x', padx=24, pady=16)
        ok_btn = self.button(buttons, confirm_text, confirm, bg=BLUE)
        self.button(buttons, '取消', dialog.destroy)
        dialog.bind('<Return>', confirm)
        dialog.bind('<Escape>', lambda _: dialog.destroy())
        srid_entry.focus_set()
        self.r.wait_window(dialog)
        return (result['srid'], result['counties']) if result['srid'] else None

    def start(self):
        if not self.busy and self.state != '运行中':
            if self.needs_setup():
                result = self.setup_dialog()
                if result is None:
                    self.out('已取消首次安装配置，系统未启动。也可在命令行运行 scripts\\install.ps1 完成安装。')
                    return
                srid, counties = result
                self.write_env_value('TARGET_SRID', str(srid))
                if counties:
                    self.write_env_value('REGION_SEED_COUNTIES', counties)
                message = '首次安装配置已写入 backend\\.env：TARGET_SRID=' + str(srid)
                if counties:
                    message += '，REGION_SEED_COUNTIES=' + counties
                self.out(message)
            self.run('start-all.ps1')

    @staticmethod
    def _decode_log_line(raw: bytes) -> str:
        """backend.log 是多写入方混合编码：PS Out-File utf8(BOM) 头、cmd 重定向的
        Python 输出、以及实测存在的 UTF-16 尾段（2026-12-12 dev 机：同文件内
        utf-8 行与 NUL 夹字符的 UTF-16 行并存）——必须逐行探测，统一按 utf-8
        解会把尾段解成空格乱码。NUL 在前 → UTF-16-BE，NUL 在字符后 → UTF-16-LE，
        无 NUL 依次试 utf-8 / gbk。"""
        if b'\x00' not in raw:
            for enc in ('utf-8', 'gbk'):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode('utf-8', 'replace')
        enc = 'utf-16-be' if raw[:1] == b'\x00' else 'utf-16-le'
        return raw.decode(enc, 'replace')

    def tail_backend_log(self, lines=40):
        """后端未就绪/启动脚本失败时，把 backend.log 末尾打进运行日志框。

        后端是隐藏窗口进程，uvicorn 全部输出重定向进 runtime\logs\backend.log，
        启动器日志框里永远看不到真正死因——只能看到泛泛的「等待超时」
        （2026-12-12 部署机实锤：外键违约 traceback 只有 log 文件里有）。
        读文件按字节截尾（文件可能很大），逐行探测解码（见 _decode_log_line）。
        """
        path = self.home / 'runtime' / 'logs' / 'backend.log'
        try:
            data = path.read_bytes()
        except OSError:
            self.events.put(('log', '（未找到 backend.log：' + str(path) + '）'))
            return
        if not data:
            self.events.put(('log', '（backend.log 为空，后端可能没跑到写日志那一步）'))
            return
        tail = data[-20000:].split(b'\n')[-lines:]
        self.events.put(('log', '── backend.log 末尾 ──'))
        for raw in tail:
            text = self._decode_log_line(raw).rstrip('\r\x00')
            if text.strip():
                self.events.put(('log', '  ' + text))
        self.events.put(('log', '── 完整日志见 runtime\\logs\\backend.log ──'))

    def stop(self, restart=False):
        # 未启动状态下也允许停止：用于清理启动器之外遗留的进程。
        if not self.busy:
            self.run('stop-all.ps1', restart)

    def run(self, script, restart=False):
        self.busy = True
        starting = script.startswith('start')
        self.set_state('启动中' if starting else '停止中')
        self.address.config(text=self.state + '...')
        self.out(self.state + '...')
        def worker():
            try:
                path = self.home / 'scripts' / script
                command = "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); & '" + str(path).replace("'", "''") + "'" + (" -NonInteractive" if starting else "")
                process = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command], cwd=self.home, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW)
                # stdout 读取放独立守护线程：start-all.ps1 用 Start-Process -NoNewWindow
                # 派生的长驻子进程（AI orchestrator 等）会以继承方式拿到本进程管道的写端
                # 句柄，即使脚本进程正常退出 EOF 也永远不来。若在主线程逐行读到 EOF，
                # worker 会永久卡住，「启动中」永不翻转为「运行中」（2026-11-24 实锤，
                # 与 pg_ctl start | tail 挂死同根：长驻子进程继承管道写句柄）。
                def reader():
                    for line in process.stdout:
                        self.events.put(('log', line))
                threading.Thread(target=reader, daemon=True).start()
                if process.wait() != 0:
                    self.tail_backend_log()
                    raise RuntimeError('脚本执行失败，请查看运行日志（上方已附 backend.log 末尾）')
                if starting:
                    for _ in range(90):
                        try:
                            with urlopen('http://127.0.0.1:8000/login', timeout=2) as response:
                                if response.status == 200:
                                    break
                        except OSError:
                            pass
                        time.sleep(1)
                    else:
                        self.tail_backend_log()
                        raise RuntimeError('登录页面等待超时：后端可能启动失败，死因见上方 backend.log 末尾')
                self.events.put(('started' if starting else 'stopped', restart))
            except Exception as exc:
                self.events.put(('failed', str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        for _ in range(200):
            try:
                event, value = self.events.get_nowait()
            except queue.Empty:
                break
            if event == 'log':
                self.out(value)
            elif event == 'tif_log':
                self.out(value)
            elif event == 'tif_done':
                self.finish_tif(True, value)
            elif event == 'tif_failed':
                self.finish_tif(False, value)
            elif event == 'tif_published':
                self.tif_btn.config(state='normal', text='TIF 金字塔转换')
                self.out('影像已发布到服务器影像库：' + value)
                messagebox.showinfo('发布影像',
                                    '发布完成。用户在系统里「叠加TIF → 服务器影像」点「刷新」即可看到并加载。')
            elif event == 'tif_publish_failed':
                self.tif_btn.config(state='normal', text='TIF 金字塔转换')
                self.out('错误：影像发布失败：' + str(value))
                messagebox.showerror('发布影像', '发布失败：' + str(value))
            elif event == 'modules':
                self.values[2].config(text=f'{value} / 5')
            elif event == 'frp_status':
                if value is not None:
                    if value != self.frp_running:
                        self.frp_state.config(text='● 运行中' if value else '● 未运行',
                                              fg=GREEN if value else MUTED)
                    self.frp_running = value
                    self.frp_start_btn.config(state='disabled' if value else 'normal')
                    self.frp_stop_btn.config(state='normal' if value else 'disabled')
            elif event == 'frp_prefill':
                rows = value
                if rows.get('ip'):
                    self.frp_vars['frp_server'].set(rows['ip'])
                if rows.get('port'):
                    self.frp_vars['frp_remote_port'].set(rows['port'])
                if rows.get('path'):
                    self.frp_vars['frp_apk_path'].set(rows['path'])
                self.out('frp：已从字典 app_download 回填外网下载配置')
            elif event == 'frp_synced':
                self.frp_sync_pending = None if value is None else self.frp_sync_pending
                self.out('字典 app_download 已同步（公网 IP / 端口 / APK 路径），'
                         '二维码与农户门户地址即时生效' if value is None else value)
            elif event == 'frp_sync_failed':
                self.out('警告：字典 app_download 同步失败（数据库未启动？）：' + str(value))
                self.out('系统启动成功后会自动重试；也可在系统启动后重新点「保存配置」。')
            elif event == 'frp_sync_retry_failed':
                self.out('警告：字典 app_download 自动重试仍失败：' + str(value))
            elif event == 'cleared':
                removed, errors, reconfigure = value
                self.busy = False
                if self.state == '未启动':
                    self.address.config(text='● 已停止')
                if errors:
                    self.out(f'清空数据完成：已删除 {removed} 项，{len(errors)} 项未能删除')
                    for line in errors:
                        self.out('  清理失败：' + line)
                    messagebox.showwarning('清空数据', f'已删除 {removed} 项，{len(errors)} 项未能删除（可能被占用），详情见运行日志。')
                    if reconfigure:
                        # 旧库没删干净时 system_config 里还固化着旧坐标系，此时换 .env
                        # 会和库内固化值打架（启动校验不一致），宁可跳过让用户先处理。
                        self.out('警告：数据目录未清空彻底，本次跳过重新配置（新旧配置混用会导致坐标系校验冲突）。')
                else:
                    self.out(f'数据目录已清空（{removed} 项）')
                    messagebox.showinfo('清空数据', f'已清空数据目录（{removed} 项）。')
                    if reconfigure:
                        self.reconfigure()
            else:
                self.busy = False
                if event == 'started':
                    self.since = time.monotonic()
                    self.set_state('运行中')
                    try:
                        ip = socket.gethostbyname(socket.gethostname())
                        self.url = url = f'http://{ip}:8000/login'
                        self.address.config(text='系统访问地址：' + url)
                        webbrowser.open(url)
                    except OSError as exc:
                        self.out('警告：' + str(exc))
                    self.check()
                    # frp 随系统自启（frpc.toml 配了公网 IP 才拉起）；顺带补做
                    # 上次保存时因数据库未启动而失败的字典同步。
                    self.maybe_autostart_frp()
                    if self.frp_sync_pending:
                        pending = self.frp_sync_pending
                        self.out('frp：重试字典 app_download 同步...')
                        threading.Thread(target=self.retry_sync_worker, args=pending, daemon=True).start()
                elif event == 'resumed':
                    # 重开启动器时服务已在跑：恢复状态，但不自动弹浏览器、
                    # 不重置计时（已运行时长未知，保持 --:--:--）。
                    self.set_state('运行中')
                    self.url = self.system_url()
                    self.address.config(text='系统已在运行（启动器重开），访问地址：' + self.url)
                    self.out('检测到后端已在运行，状态已恢复为「运行中」')
                    self.check()
                elif event == 'stopped':
                    self.since = None
                    self.set_state('未启动')
                    self.address.config(text='● 已停止')
                    self.values[2].config(text='0 / 5')
                    if value:
                        self.start()
                elif event == 'failed':
                    self.set_state('异常')
                    self.address.config(text='执行失败，请查看运行日志')
                    self.out('错误：' + value)
        elapsed = int(time.monotonic() - self.since) if self.since else None
        self.values[1].config(text=f'{elapsed // 3600:02}:{elapsed // 60 % 60:02}:{elapsed % 60:02}' if elapsed is not None else '--:--:--')
        self.r.after(150, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo('系统控制中心', '服务操作正在执行，请等待完成。')
        elif self.state == '运行中':
            if messagebox.askyesno('关闭控制中心', '关闭窗口后服务仍会继续运行，确认关闭？'):
                self.r.destroy()
        else:
            self.r.destroy()


if __name__ == '__main__':
    window = tk.Tk()
    App(window)
    window.mainloop()
