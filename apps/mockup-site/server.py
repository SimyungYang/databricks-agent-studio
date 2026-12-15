"""정적 디자인 목업 서버 (T110) — 표준 라이브러리만 사용.

site/ 폴더를 그대로 내보낸다. / 는 site/index.html.
설명 모드는 /?explain=1 (목업 status.js 가 처리).
"""
import functools
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    def end_headers(self):
        # 목업은 자주 다시 배포하므로 캐시하지 않는다.
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def list_directory(self, path):  # 폴더 목록 노출 금지
        self.send_error(404)
        return None


def main():
    port = int(os.environ.get("DATABRICKS_APP_PORT", "8000"))
    handler = functools.partial(Handler, directory=ROOT)
    httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
    print(f"mockup-site serving {ROOT} on 0.0.0.0:{port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
