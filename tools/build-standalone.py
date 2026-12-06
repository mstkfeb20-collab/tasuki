#!/usr/bin/env python3
"""viewer/index.html に model/flow.yaml を埋め込み、1ファイルで開けるビューアを作る。

使い方: python3 tools/build-standalone.py [出力先]（既定: dist/tasuki-viewer.html）
"""
import pathlib, sys

root = pathlib.Path(__file__).resolve().parent.parent
html = (root / "viewer" / "index.html").read_text(encoding="utf-8")
model = (root / "model" / "flow.yaml").read_text(encoding="utf-8")
if "</script" in model.lower():
    sys.exit("flow.yaml に </script が含まれているため埋め込めません")
tag = '<script id="model-inline" type="text/yaml">\n' + model + "</script>\n"
marker = '<script src="https://cdnjs.cloudflare.com/ajax/libs/js-yaml/'
if marker not in html:
    sys.exit("viewer/index.html に js-yaml の読み込みが見つかりません")
out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "dist" / "tasuki-viewer.html"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(html.replace(marker, tag + marker, 1), encoding="utf-8")
print(out)
