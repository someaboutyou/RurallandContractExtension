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
from pathlib import Path
from tkinter import filedialog, messagebox
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

BG, PANEL, BORDER = '#0c1015', '#171c24', '#29313e'
TEXT, MUTED, BLUE = '#eef2f8', '#929dad', '#3478f6'
APP_VERSION = 'v2026.12.02-1'  # 构建版本号：打包时间变更时同步修改，用于核对 exe 是否为最新构建


def project_root():
    base = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
    for candidate in (base, *base.parents):
        if (candidate / 'scripts/start-all.ps1').is_file():
            return candidate
    raise FileNotFoundError('找不到项目 scripts/start-all.ps1')


class App:
    def __init__(self, root):
        self.r, self.home = root, project_root()
        self.events, self.entries = queue.Queue(), []
        self.state, self.since, self.filter = '未启动', None, '全部'
        self.busy = False
        self.tif_running = False
        self.url = 'http://127.0.0.1:8000/login'
        root.title('系统控制中心 | Ruralland Contract Extension')
        root.geometry('1180x880')
        root.minsize(960, 700)
        root.configure(bg=BG)
        root.protocol('WM_DELETE_WINDOW', self.close)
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
        self.label(title, 'Ruralland Contract Extension  ·  ' + APP_VERSION, 11, bg=BG, fg=MUTED).pack(anchor='w', pady=(5, 0))
        self.badge = self.label(header, '● 未启动', 12, bg=PANEL)
        self.badge.pack(side='right', ipadx=16, ipady=9)
        controls = self.frame(root)
        controls.pack(fill='x', padx=26)
        self.label(controls, '控制面板', 14, True).pack(anchor='w', padx=20, pady=16)
        self.line(controls)
        actions = self.frame(controls)
        actions.pack(fill='x', padx=20, pady=20)
        self.start_btn = self.button(actions, '▶  启动系统', self.start, BLUE)
        self.open_btn = self.button(actions, '打开系统', self.open_system)
        self.stop_btn = self.button(actions, '■  停止系统', self.stop)
        self.restart_btn = self.button(actions, '↻  重启', lambda: self.stop(True))
        self.button(actions, '打开日志目录', self.open_logs)
        self.button(actions, '清空数据', self.clear_data)
        self.tif_btn = self.button(actions, 'TIF 金字塔转换', self.convert_tif)
        self.button(actions, '自检', self.check, side='right')
        self.address = self.label(controls, '● 未启动', 11, fg=MUTED)
        self.address.pack(anchor='w', padx=20, pady=(0, 20))
        # ── 内网穿透 (frp) 面板 ─────────────────────────────────────
        # 部署机常在内网、没有公网静态 IP：frpc（runtime\windows\frp）把本地
        # 后端端口映射到公网 frps 服务器，互联网用户经 公网IP:公网访问端口
        # 访问系统 / 下载 APK。保存配置写 frpc.toml，并同步字典 app_download
        # （ip/port/path）——PC 端二维码、农户门户地址随之生效。
        self.frpc_proc, self.frp_running, self.frp_sync_pending = None, None, None
        frp = self.frame(root)
        frp.pack(fill='x', padx=26, pady=(18, 0))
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
                     bg=BG, fg=TEXT, insertbackground=TEXT).pack(fill='x', ipady=5)
            var.trace_add('write', lambda *_: self.update_frp_url())
            self.frp_vars[key] = var
        frp_actions = self.frame(frp)
        frp_actions.pack(fill='x', padx=20, pady=(14, 16))
        self.frp_save_btn = self.button(frp_actions, '✔  保存配置', self.save_frp, BLUE)
        self.frp_start_btn = self.button(frp_actions, '▶  启动 frp', self.start_frp)
        self.frp_stop_btn = self.button(frp_actions, '■  停止 frp', self.stop_frp)
        self.frp_url = self.label(frp_actions, '', 10, fg=MUTED)
        self.frp_url.pack(side='left', padx=(14, 0))
        self.load_frp_config()
        threading.Thread(target=self.prefill_apk_path, daemon=True).start()
        threading.Thread(target=self.frp_watch, daemon=True).start()
        stats = self.frame(root, BG)
        stats.pack(fill='x', padx=26, pady=18)
        self.values = []
        for i, (name, value) in enumerate([('运行状态', '未启动'), ('已运行时长', '--:--:--'), ('服务模块', '-- / 5'), ('日志条目', '0')]):
            stats.columnconfigure(i, weight=1, uniform='stats')
            tile = self.frame(stats)
            tile.grid(row=0, column=i, sticky='nsew', padx=(0 if i == 0 else 8, 0))
            self.label(tile, name, 11, fg=MUTED).pack(anchor='w', padx=16, pady=(14, 6))
            value_label = self.label(tile, value, 20, True)
            value_label.pack(anchor='w', padx=16, pady=(0, 14))
            self.values.append(value_label)
        logs = self.frame(root)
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
        tk.Checkbutton(toolbar, text='自动滚动', variable=self.auto, bg=PANEL, fg=MUTED, selectcolor=BG, activebackground=PANEL).pack(side='right')
        self.line(logs)
        body = self.frame(logs, BG)
        body.pack(fill='both', expand=True)
        scroll = tk.Scrollbar(body)
        scroll.pack(side='right', fill='y')
        self.log = tk.Text(body, bg=BG, fg=MUTED, relief='flat', state='disabled', font=('Microsoft YaHei UI', 10), padx=18, pady=16, wrap='word', yscrollcommand=scroll.set)
        self.log.pack(fill='both', expand=True)
        scroll.config(command=self.log.yview)
        for level, color in [('信息', MUTED), ('警告', '#e9bc6c'), ('错误', '#ff777d')]:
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

    def frame(self, parent, bg=PANEL):
        return tk.Frame(parent, bg=bg)

    def label(self, parent, text, size=11, bold=False, bg=PANEL, fg=TEXT):
        return tk.Label(parent, text=text, bg=bg, fg=fg, font=('Microsoft YaHei UI', size, 'bold' if bold else 'normal'))

    def line(self, parent):
        tk.Frame(parent, height=1, bg=BORDER).pack(fill='x')

    def button(self, parent, text, command, bg=PANEL, side='left'):
        button = tk.Button(parent, text=text, command=command, bg=bg, fg=TEXT, activebackground=BLUE, activeforeground='white', disabledforeground='#525c69', relief='flat', bd=0, padx=12, pady=9, cursor='hand2', font=('Microsoft YaHei UI', 10))
        button.pack(side=side, padx=3)
        return button

    def set_state(self, state):
        self.state = state
        self.badge.config(text='● ' + state, fg='#6ad4ad' if state == '运行中' else MUTED)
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
            for button in (self.frp_save_btn, self.frp_start_btn, self.frp_stop_btn):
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
            confirm_text='✔  保存配置',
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
                    raise RuntimeError('脚本执行失败，请查看日志')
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
                        raise RuntimeError('登录页面等待超时')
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
                                              fg='#6ad4ad' if value else MUTED)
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
