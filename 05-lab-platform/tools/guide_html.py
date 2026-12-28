#!/usr/bin/env python3
"""사용 가이드(docs/guide.md)를 그림이 들어간 HTML 한 파일과 PDF 로 만든다.

  python tools/guide_html.py [--out 폴더] [--no-pdf]

- 그림과 글꼴(Pretendard)을 HTML 안에 넣어서 파일 하나만 있으면 열린다.
- PDF 는 Chrome(헤드리스)의 인쇄 기능으로 같은 HTML 을 찍는다.
- 필요한 것: markdown-it-py (pip install markdown-it-py), Google Chrome 또는 Chromium.
"""
import argparse
import base64
import html
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

from markdown_it import MarkdownIt

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs" / "guide.md"
FONT = ROOT / "labkit" / "static" / "fonts" / "PretendardVariable.woff2"
VERSION_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')

CHROMES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome", "chromium", "chromium-browser",
]


def slug(text):
    """GitHub 머리글 앵커와 같은 규칙: 소문자, 글자·숫자·공백·-·_ 만 남기고 공백은 -."""
    s = re.sub(r"<[^>]+>", "", text).strip().lower()
    s = "".join(c for c in s if c.isalnum() or c in " -_")
    return s.replace(" ", "-")


def version():
    for p in (ROOT / "labkit" / "__init__.py",):
        m = VERSION_RE.search(p.read_text(encoding="utf-8")) if p.exists() else None
        if m:
            return m.group(1)
    return ""


def data_uri(path):
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".svg": "image/svg+xml"}.get(path.suffix.lower(), "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def render(md_text):
    # 맨 위 "← README" 줄은 저장소 안에서만 뜻이 있어 뺀다
    md_text = re.sub(r"\A\[← README\]\([^)]*\)\s*\n", "", md_text)
    md = MarkdownIt("commonmark", {"html": True}).enable("table")
    body = md.render(md_text)

    seen = {}

    def head(m):
        tag, inner = m.group(1), m.group(2)
        base = slug(html.unescape(inner))
        n = seen.get(base, 0)
        seen[base] = n + 1
        hid = base if n == 0 else f"{base}-{n}"
        return f'<{tag} id="{hid}">{inner}</{tag}>'

    body = re.sub(r"<(h[1-4])>(.*?)</\1>", head, body)
    # markdown-it 는 앵커의 한글을 %XX 로 바꾼다. PDF 안 링크가 id 와 맞도록 되돌린다
    body = re.sub(r'href="#([^"]+)"',
                  lambda m: 'href="#' + html.escape(urllib.parse.unquote(m.group(1))) + '"', body)

    missing = []

    def img(m):
        src = html.unescape(m.group(1))
        p = (GUIDE.parent / src).resolve()
        if not p.exists():
            missing.append(src)
            return m.group(0)
        return f'src="{data_uri(p)}"'

    body = re.sub(r'src="([^"]+)"', img, body)
    # 다른 문서로 가는 상대 링크는 HTML 한 파일에서는 열리지 않으므로 글자만 남긴다
    body = re.sub(r'<a href="(?!#|https?:)[^"]*">(.*?)</a>', r"\1", body)
    # 그림만 있는 문단은 figure 로 (인쇄 때 쪽 사이에서 잘리지 않게)
    body = re.sub(r"<p>(<img [^>]+>)</p>", r'<figure>\1</figure>', body)
    # ①~⑳ 은 그림 속 빨간 번호와 같은 모양으로 (작은 글자 기호는 읽기 어렵다)
    body = re.sub("[\u2460-\u2473]", lambda m: f'<span class="n">{ord(m.group(0)) - 0x245F}</span>', body)
    return body, missing


CSS = """
@font-face{font-family:"Pretendard";src:url(%(font)s) format("woff2");font-weight:45 920}
:root{--fg:#1d2433;--muted:#5b6474;--line:#dfe3ea;--soft:#f5f7fa;--accent:#0f9f8f}
*{box-sizing:border-box}
html{font-family:"Pretendard",-apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;color:var(--fg);font-size:15px;line-height:1.65}
body{margin:0;background:#fff}
main{max-width:980px;margin:0 auto;padding:48px 40px 80px}
.cover{border-bottom:1px solid var(--line);padding-bottom:28px;margin-bottom:8px}
.cover .tag{font-size:13px;color:var(--accent);font-weight:600;letter-spacing:.02em}
h1{font-size:30px;line-height:1.3;margin:6px 0 10px;font-weight:750}
h2{font-size:22px;margin:48px 0 14px;padding-top:10px;border-top:2px solid var(--fg);font-weight:700}
h3{font-size:17px;margin:30px 0 10px;font-weight:650}
h4{font-size:15px;margin:22px 0 8px}
p{margin:10px 0}
a{color:var(--accent);text-decoration:none}
table{border-collapse:collapse;width:100%%;margin:12px 0 16px;font-size:14px}
th,td{border:1px solid var(--line);padding:6px 10px;vertical-align:top;text-align:left}
th{background:var(--soft);font-weight:600}
code{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-size:.88em;background:var(--soft);padding:1px 5px;border-radius:4px}
pre{background:#0f1720;color:#e6edf3;padding:12px 14px;border-radius:8px;overflow:auto;font-size:13px;line-height:1.5}
pre code{background:none;padding:0;color:inherit}
blockquote{margin:12px 0;padding:8px 14px;border-left:3px solid var(--accent);background:var(--soft);color:var(--muted)}
blockquote pre{color:#e6edf3}
hr{border:0;border-top:1px solid var(--line);margin:28px 0}
figure{margin:14px 0 18px}
img{max-width:100%%;height:auto;border:1px solid var(--line);border-radius:6px}
td img{border-radius:4px}
.n{display:inline-flex;align-items:center;justify-content:center;min-width:1.45em;height:1.45em;padding:0 .2em;border-radius:1em;background:#e5484d;color:#fff;font-size:.78em;font-weight:700;line-height:1;vertical-align:.08em;margin:0 .08em}
th:first-child,td:first-child{white-space:nowrap}
.foot{margin-top:60px;color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:12px}
@page{size:A4;margin:14mm 12mm 16mm}
@media print{
  html{font-size:12.5px}
  main{max-width:none;padding:0}
  h2{break-before:page;border-top:none;margin-top:0}
  .cover+h2,h2#차례{break-before:avoid}
  h2,h3,h4{break-after:avoid}
  figure,img,tr,pre,blockquote{break-inside:avoid}
  a{color:var(--fg)}
}
"""


def build(out_dir, make_pdf=True):
    md_text = GUIDE.read_text(encoding="utf-8")
    body, missing = render(md_text)
    if missing:
        sys.exit("그림 없음: " + ", ".join(missing))
    ver = version()
    # 첫 h1 을 표지로 옮긴다
    m = re.search(r"<h1[^>]*>(.*?)</h1>", body)
    title = re.sub(r"<[^>]+>", "", m.group(1)) if m else "사용 가이드"
    if m:
        body = body[:m.start()] + body[m.end():]
    cover = (f'<div class="cover"><div class="tag">labkit{(" " + ver) if ver else ""}</div>'
             f"<h1>{html.escape(title)}</h1></div>")
    css = CSS % {"font": data_uri(FONT) if FONT.exists() else ""}
    doc = (f'<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f"<title>labkit {html.escape(title)}</title><style>{css}</style></head>"
           f"<body><main>{cover}{body}"
           f'<div class="foot">labkit{(" " + ver) if ver else ""} · docs/guide.md 에서 만든 문서</div>'
           f"</main></body></html>\n")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"labkit-guide{('-' + ver) if ver else ''}"
    html_path = out_dir / f"{stem}.html"
    html_path.write_text(doc, encoding="utf-8")
    print(f"HTML {html_path} ({html_path.stat().st_size / 1e6:.1f} MB)")
    if not make_pdf:
        return
    chrome = next((c for c in CHROMES if shutil.which(c) or pathlib.Path(c).exists()), None)
    if not chrome:
        print("Chrome 없음 → PDF 건너뜀")
        return
    pdf_path = out_dir / f"{stem}.pdf"
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([chrome, "--headless=new", "--disable-gpu", f"--user-data-dir={prof}",
                        "--no-pdf-header-footer", "--virtual-time-budget=20000",
                        f"--print-to-pdf={pdf_path}", html_path.as_uri()],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    print(f"PDF  {pdf_path} ({pdf_path.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "dist"), help="만들 폴더 (기본 dist/)")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    build(pathlib.Path(a.out), not a.no_pdf)
