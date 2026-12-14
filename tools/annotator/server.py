"""Local annotator server for data/annotations_v2 (stdlib only, binds to 127.0.0.1).

Usage: python server.py <data/annotations_v2 dir> [port]
"""
import json, re, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

V2 = Path(sys.argv[1]).resolve()
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
HERE = Path(__file__).resolve().parent
W, H = 1920, 1080
STEM = re.compile(r"^[A-Za-z0-9_\-]+$")


def load_status():
    p = V2 / "status.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save_status(st):
    tmp = V2 / "status.json.tmp"; tmp.write_text(json.dumps(st, indent=1)); tmp.replace(V2 / "status.json")


def read_labels(s):
    p = V2 / "labels" / f"{s}.txt"; out = []
    if p.exists():
        for line in p.read_text().split("\n"):
            if line.strip():
                c, x, y, w, h = line.split()[:5]; x, y, w, h = map(float, (x, y, w, h))
                out.append([round((x-w/2)*W, 2), round((y-h/2)*H, 2), round((x+w/2)*W, 2), round((y+h/2)*H, 2), int(c)])
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def stem_from(self, prefix):
        s = self.path[len(prefix):].split("?")[0]
        if s.endswith(".jpg"):
            s = s[:-4]
        if not STEM.match(s):
            raise ValueError("bad name")
        return s

    def do_GET(self):
        try:
            if self.path in ("/", "/index.html"):
                return self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/list":
                st = load_status()
                q = json.loads((V2 / "queue.json").read_text()) if (V2 / "queue.json").exists() else []
                queued = {i["stem"] for i in q}
                rest = [{"stem": s, "category": "all", "score": 0, "reason": v.get("source", "")}
                        for s, v in sorted(st.items()) if s not in queued]
                return self.send(200, {"items": q + rest, "status": st})
            if self.path.startswith("/img/"):
                s = self.stem_from("/img/")
                return self.send(200, (V2 / "images" / f"{s}.jpg").read_bytes(), "image/jpeg")
            if self.path.startswith("/api/item/"):
                s = self.stem_from("/api/item/")
                mp, pp = V2 / "masks" / f"{s}.json", V2 / "preds" / f"{s}.json"
                return self.send(200, {
                    "stem": s, "labels": read_labels(s),
                    "masks": json.loads(mp.read_text()) if mp.exists() else [],
                    "preds": json.loads(pp.read_text()) if pp.exists() else {"full": [], "crop": []},
                    "status": load_status().get(s, {}),
                })
            self.send(404, {"error": "not found"})
        except (ValueError, FileNotFoundError) as e:
            self.send(404, {"error": str(e)})

    def do_POST(self):
        try:
            if not self.path.startswith("/api/save/"):
                return self.send(404, {"error": "not found"})
            s = self.stem_from("/api/save/")
            if not (V2 / "images" / f"{s}.jpg").exists():
                return self.send(404, {"error": "unknown image"})
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            lines = []
            for x1, y1, x2, y2, c in data["labels"]:
                x1, x2 = sorted((max(0, min(W, x1)), max(0, min(W, x2))))
                y1, y2 = sorted((max(0, min(H, y1)), max(0, min(H, y2))))
                if x2 - x1 >= 2 and y2 - y1 >= 2:
                    lines.append(f"{int(c)} {(x1+x2)/2/W:.6f} {(y1+y2)/2/H:.6f} {(x2-x1)/W:.6f} {(y2-y1)/H:.6f}\n")
            masks = [[round(v, 1) for v in m[:4]] for m in data.get("masks", [])]
            mp = V2 / "masks" / f"{s}.json"
            # keep every saved version: data/annotations_v2/history/<stem>/<time>.txt / .masks.json
            hist = V2 / "history" / s; hist.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            (hist / f"{ts}.txt").write_text("".join(lines))
            (hist / f"{ts}.masks.json").write_text(json.dumps(masks))
            (V2 / "labels" / f"{s}.txt").write_text("".join(lines))
            if masks:
                mp.write_text(json.dumps(masks))
            elif mp.exists():
                mp.unlink()
            st = load_status()
            e = st.setdefault(s, {"source": "manual"})
            e["reviewed"] = bool(data.get("reviewed", e.get("reviewed", False)))
            e["prelabel"] = False
            if "excluded" in data:
                e["excluded"] = bool(data["excluded"])
            save_status(st)
            self.send(200, {"ok": True, "boxes": len(lines), "masks": len(masks)})
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            self.send(400, {"error": str(e)})


if __name__ == "__main__":
    print(f"Annotator on http://127.0.0.1:{PORT}  (data: {V2})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
