import argparse
import json
import os
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from organizer import Organizer, state_lock


WEB = Path(__file__).resolve().parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
MAX_BODY = 512 * 1024


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, format, *args):
        if isinstance(args[1] if len(args) > 1 else None, str) and args[1].startswith("5"):
            super().log_message(format, *args)

    def send_data(self, code, content_type, body):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_response(self, code, value):
        self.send_data(code, "application/json; charset=utf-8",
                       json.dumps(value, ensure_ascii=True).encode("utf-8"))

    def authorize(self, api=False):
        if self.headers.get("Host") != self.server.host:
            self.json_response(403, {"error": "Hãy mở địa chỉ 127.0.0.1 do ứng dụng cung cấp."})
            return False
        if api and (not secrets.compare_digest(
                self.headers.get("X-Sorter-Token", "").encode("latin-1"), self.server.token.encode("ascii")
        ) or self.headers.get("Origin", self.server.url) != self.server.url):
            self.json_response(403, {"error": "Phiên đã thay đổi. Hãy tải lại trang."})
            return False
        return True

    def do_GET(self):
        if not self.authorize(api=self.path.startswith("/api/")):
            return
        if self.path == "/api/state":
            organizer = self.server.organizer
            with self.server.guard:
                response = {"config": organizer.config, "last": organizer.last_batch(),
                            "recovery": organizer.recovery_messages()}
            self.json_response(200, response)
        elif self.path == "/api/history":
            organizer = self.server.organizer
            with self.server.guard:
                response = {"batches": organizer.batch_history(), "last": organizer.last_batch()}
            self.json_response(200, response)
        elif self.path == "/api/trash":
            try:
                with self.server.guard:
                    response = self.server.organizer.trash_listing()
            except (ValueError, OSError, RuntimeError) as error:
                self.json_response(400, {"error": str(error)})
                return
            self.json_response(200, response)
        elif self.path in STATIC:
            filename, content_type = STATIC[self.path]
            body = (WEB / filename).read_bytes()
            if self.path == "/":
                body = body.replace(b"__SORTER_TOKEN__", self.server.token.encode("ascii"))
            self.send_data(200, content_type, body)
        else:
            self.json_response(404, {"error": "Đường dẫn không tồn tại."})

    def do_POST(self):
        if not self.authorize(api=True):
            return
        organizer = self.server.organizer
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY or self.headers.get_content_type() != "application/json":
                raise ValueError("Yêu cầu không hợp lệ hoặc quá lớn.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Yêu cầu không hợp lệ.")
            with self.server.guard:
                if self.path == "/api/preview":
                    response = organizer.preview()
                elif self.path == "/api/settings":
                    response = {"config": organizer.save(payload)}
                elif self.path == "/api/clean":
                    response = organizer.clean(payload.get("token"), payload.get("installers"))
                elif self.path == "/api/undo":
                    response = organizer.undo(payload.get("batch"))
                elif self.path == "/api/trash/open":
                    if os.name != "nt":
                        raise ValueError("Nút mở thùng rác trong File Explorer cần Windows.")
                    organizer.trash.mkdir(parents=True, exist_ok=True)
                    os.startfile(organizer.trash, "open")
                    response = {"opened": True}
                elif self.path in ("/api/trash/empty", "/api/trash/delete"):
                    if payload.get("confirmed") is not True:
                        raise ValueError("Cần xác nhận trước khi xóa vĩnh viễn.")
                    if self.path == "/api/trash/delete":
                        items = payload.get("items")
                        if not isinstance(items, list) or not items or any(not isinstance(item, str) for item in items):
                            raise ValueError("Hãy chọn ít nhất một tệp để xóa.")
                        response = organizer.purge_trash(set(items))
                        response["trash"] = organizer.trash_listing()
                    else:
                        response = organizer.purge_trash()
                elif self.path == "/api/history/files":
                    response = {"files": organizer.batch_files(payload.get("batch"))}
                elif self.path == "/api/history/undo":
                    response = organizer.undo(payload.get("batch"), latest_only=False)
                    response["batches"] = organizer.batch_history()
                else:
                    self.json_response(404, {"error": "Đường dẫn không tồn tại."})
                    return
        except (ValueError, OSError, RuntimeError) as error:
            self.json_response(400, {"error": str(error)})
            return
        self.json_response(200, response)


def main():
    fallback = Path.home() / ".local" / "share"
    local_data = Path(os.environ.get("LOCALAPPDATA", fallback))
    parser = argparse.ArgumentParser(description="Smart File Sorter · Dọn tệp cục bộ")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--state-dir", type=Path, default=local_data / "SmartFileSorter")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    state = args.state_dir.resolve()
    with state_lock(state):
        organizer = Organizer(state)
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.organizer = organizer
            server.guard = threading.Lock()
            server.host = f"127.0.0.1:{server.server_port}"
            server.url = f"http://{server.host}"
            server.token = secrets.token_urlsafe(32)
            print(f"Smart File Sorter · {server.url}", flush=True)
            if not args.no_browser:
                threading.Thread(target=webbrowser.open, args=(server.url,), daemon=True).start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nĐã dừng Smart File Sorter.")


if __name__ == "__main__":
    main()
