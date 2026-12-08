from __future__ import annotations
import argparse
import os
import platform
import subprocess
import signal
import threading
import webbrowser
from pathlib import Path
from .core import App
from .server import Server
from .storage import default_home


def main():
    parser=argparse.ArgumentParser(description='SwitchDesk 鸳鸯共屏 · 双机切换控制台')
    parser.add_argument('--home',type=Path,default=None,help='覆盖配置与文件目录')
    parser.add_argument('--port',type=int,default=45871,help='局域网 HTTPS 端口')
    parser.add_argument('--ui-port',type=int,default=45870,help='仅本机控制台端口')
    parser.add_argument('--bind',default='0.0.0.0',help='局域网绑定地址')
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    app=App(args.home or default_home(),args.port)
    try:
        peer=Server((args.bind,args.port),app,peer=True)
        app.peer_port=peer.server_port
        ui=Server(('127.0.0.1',args.ui_port),app)
    except OSError as e:
        app.close();parser.exit(1,f'启动失败：{e}。请确认没有其他实例占用端口。\n')
    url=f'http://127.0.0.1:{ui.server_port}/#{app.ui_secret}'
    print(f'\n  鸳鸯共屏 SwitchDesk v0.5.4\n  控制台：{url}\n  对端连接：'+', '.join(f'{ip}:{app.peer_port}' for ip in app.addresses())+'\n  Ctrl+C 退出并释放键鼠\n',flush=True)
    threading.Thread(target=peer.serve_forever,daemon=True).start()
    threading.Thread(target=ui.serve_forever,daemon=True).start()
    # Loopback-only previews and integration tests never announce on the LAN.
    if args.bind=='0.0.0.0':app.discovery.start()
    if not args.no_browser:
        edge=None
        if platform.system()=='Windows':
            for base in (os.environ.get('PROGRAMFILES(X86)',''),os.environ.get('PROGRAMFILES',''),os.environ.get('LOCALAPPDATA','')):
                candidate=Path(base)/'Microsoft/Edge/Application/msedge.exe'
                if candidate.is_file():edge=candidate;break
        if edge:subprocess.Popen([str(edge),'--app='+url,'--window-size=1280,900'])
        else:webbrowser.open(url)
    end=app.shutdown_event
    def stop(*_):end.set()
    signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
    try:end.wait()
    finally:
        app.stop(True);app.close();peer.shutdown();ui.shutdown();peer.server_close();ui.server_close()

if __name__=='__main__':main()
