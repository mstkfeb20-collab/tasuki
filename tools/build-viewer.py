#!/usr/bin/env python3
"""model/flow.yaml を viewer/index.html に JSON として埋め込む。

viewer/index.html はこの埋め込みだけで動くため、ダウンロードしてダブルクリックで開ける。
flow.yaml を変更したら実行する。

使い方:
  python3 tools/build-viewer.py          埋め込みを更新する
  python3 tools/build-viewer.py --check  埋め込みが flow.yaml と一致しているか確認する（CI 用）
"""
import json, pathlib, re, sys

import yaml  # pip install pyyaml

root = pathlib.Path(__file__).resolve().parent.parent
viewer = root / "viewer" / "index.html"
model = yaml.safe_load((root / "model" / "flow.yaml").read_text(encoding="utf-8"))
data = json.dumps(model, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
html = viewer.read_text(encoding="utf-8")
pattern = re.compile(r'(<script id="model" type="application/json">)(.*?)(</script>)', re.S)
if not pattern.search(html):
    sys.exit("viewer/index.html に埋め込み先（script#model）が見つかりません")
new = pattern.sub(lambda m: m.group(1) + data + m.group(3), html, count=1)

if "--check" in sys.argv:
    if new != html:
        sys.exit("viewer/index.html の埋め込みが model/flow.yaml と一致しません。python3 tools/build-viewer.py を実行してください")
    print("ok")
else:
    viewer.write_text(new, encoding="utf-8")
    print(viewer)
