"""Public development launcher with an isolated loopback port."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import socket
import threading
import time
import webbrowser

import uvicorn

from career_core.workspace import Workspace, WorkspaceError, default_data_dir
from .lifecycle import InstanceBusy, InstanceLock
from .service import create_app
from .updates import Updater


class DesktopBridge:
    def __init__(self, webview, ready_file=None):
        self._webview = webview
        self._window = None
        self._ready_file = ready_file

    def report_ready(self):
        if self._ready_file:
            self._ready_file.write_text(json.dumps({"window_ready": True}), encoding="utf-8")

    def choose_resume_file(self, suggested: str):
        if self._window is None:
            return None
        path = Path(suggested).expanduser()
        if not path.is_absolute() or path.suffix.lower() != ".pdf":
            return None
        directory = path.parent
        while not directory.is_dir() and directory != directory.parent:
            directory = directory.parent
        selected = self._window.create_file_dialog(self._webview.FileDialog.SAVE, directory=str(directory),
                                                   save_filename=path.name, file_types=("PDF (*.pdf)",))
        if not selected:
            return None
        return str(selected if isinstance(selected, (str, Path)) else selected[0])


def main() -> int:
    parser = argparse.ArgumentParser(description="Career Workspace development launcher")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="Open in the default browser")
    mode.add_argument("--serve", action="store_true", help="Run the local service without opening a window")
    mode.add_argument("--recover-checkpoint", metavar="FILENAME", help="Restore a local upgrade checkpoint while the app is closed")
    parser.add_argument("--port", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--window-ready-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Invalid local port.")
    try:
        workspace = Workspace(args.data_dir)
        with InstanceLock(workspace.root):
            if args.recover_checkpoint:
                retained = Updater(workspace).restore_checkpoint(args.recover_checkpoint)
                print("Workspace restored. Previous data retained in", retained.name)
                return 0
            return run(workspace, args)
    except (WorkspaceError, InstanceBusy, OSError) as exc:
        print(str(exc))
        return 1


def run(workspace: Workspace, args) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(("127.0.0.1", args.port or 8781))
        except OSError:
            if args.port:
                raise
            listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(32)
        url = f"{origin}/#launch={token}"
        app = create_app(workspace, origin, launch_token=token)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                access_log=False, proxy_headers=False)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not server.started:
            server.should_exit = True
            raise WorkspaceError("The local workspace service could not start.")
        if args.ready_file:
            args.ready_file.write_text(json.dumps({"url": url, "origin": origin}), encoding="utf-8")
        print(f"Career Workspace is running at {origin}/", flush=True)
        try:
            if args.browser:
                webbrowser.open_new_tab(url)
            elif not args.serve:
                try:
                    import webview
                    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
                    webview.settings["ALLOW_DOWNLOADS"] = True
                    bridge = DesktopBridge(webview, args.window_ready_file)
                    bridge._window = webview.create_window("Career Workspace", url, width=1120, height=780,
                                                           min_size=(680, 520), js_api=bridge)
                    webview.start(private_mode=True)
                    return 0
                except Exception:
                    # The native web view can be unavailable on a clean device.
                    # Renew the local browser session even if the failed window consumed it.
                    fallback = f"{origin}/#launch={app.state.renew_launch()}"
                    if not webbrowser.open_new_tab(fallback):
                        raise WorkspaceError("The desktop window and default browser could not open.")
            while thread.is_alive():
                thread.join(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join(10)
            if args.ready_file:
                args.ready_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
