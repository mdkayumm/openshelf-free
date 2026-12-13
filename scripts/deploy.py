#!/usr/bin/env python3
"""Deploy dist/ to Cloudflare Pages project openshelf-free (free tier).

Uses the Pages direct-upload protocol through the connected Cloudflare
connector CLI. Only missing assets are uploaded, in batches.
"""
import base64
import json
import mimetypes
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
PROJECT = "openshelf-free"

try:
    from blake3 import blake3
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                    "--target", "/tmp/pylibs", "blake3"], check=True)
    sys.path.insert(0, "/tmp/pylibs")
    from blake3 import blake3


def cf_execute(code):
    r = subprocess.run(
        ["/opt/hatch/bin/cloudflare", "execute", "--arguments-json",
         json.dumps({"code": code})],
        capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"cloudflare execute failed: {r.stdout[-800:]} {r.stderr[-400:]}")
    outer = json.loads(r.stdout)
    text = outer["content"][0]["text"]
    if outer.get("isError"):
        raise RuntimeError(text[:800])
    return json.loads(text)


def main():
    assets = []
    for path in sorted(DIST.rglob("*")):
        if not path.is_file():
            continue
        rel = "/" + str(path.relative_to(DIST))
        data = path.read_bytes()
        b64 = base64.b64encode(data).decode()
        ext = path.suffix[1:]
        h = blake3((b64 + ext).encode()).hexdigest()[:32]
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        assets.append({"path": rel, "hash": h, "b64": b64, "contentType": ctype})
    print(f"{len(assets)} files in dist")

    hashes = [a["hash"] for a in assets]
    check_code = """
async () => {
  const a = await cloudflare.request({method:'GET', path:'/accounts'});
  const acct = a.result[0].id;
  const tok = await cloudflare.request({method:'GET', path:`/accounts/${acct}/pages/projects/__PROJECT__/upload-token`});
  const jwt = tok.result.jwt;
  const r = await fetch('https://api.cloudflare.com/client/v4/pages/assets/check-missing', {
    method:'POST', headers:{'Authorization':'Bearer '+jwt,'Content-Type':'application/json'},
    body: JSON.stringify({hashes: __HASHES__})});
  const j = await r.json();
  return { jwt, missing: j.result || [] };
}
""".replace("__PROJECT__", PROJECT).replace("__HASHES__", json.dumps(hashes))
    res = cf_execute(check_code)
    jwt, missing = res["jwt"], set(res["missing"])
    print(f"{len(missing)} assets to upload")

    to_upload = [a for a in assets if a["hash"] in missing]
    batch, size = [], 0
    batches = []
    for a in to_upload:
        batch.append(a)
        size += len(a["b64"])
        if size > 60_000 or len(batch) >= 15:
            batches.append(batch)
            batch, size = [], 0
    if batch:
        batches.append(batch)

    for i, batch in enumerate(batches):
        payload = [{"key": a["hash"], "value": a["b64"],
                    "metadata": {"contentType": a["contentType"]}, "base64": True}
                   for a in batch]
        code = """
async () => {
  const auth = {'Authorization':'Bearer __JWT__','Content-Type':'application/json'};
  let r = await fetch('https://api.cloudflare.com/client/v4/pages/assets/upload',
    {method:'POST', headers:auth, body: JSON.stringify(__PAYLOAD__)});
  const up = await r.json();
  return { success: up.success, errors: up.errors || [] };
}
""".replace("__JWT__", jwt).replace("__PAYLOAD__", json.dumps(payload))
        out = cf_execute(code)
        print(f"batch {i+1}/{len(batches)}: {out}")
        if not out.get("success"):
            raise RuntimeError(f"upload batch failed: {out}")

    manifest = {a["path"]: a["hash"] for a in assets}
    final_code = """
async () => {
  const a = await cloudflare.request({method:'GET', path:'/accounts'});
  const acct = a.result[0].id;
  const auth = {'Authorization':'Bearer __JWT__','Content-Type':'application/json'};
  await fetch('https://api.cloudflare.com/client/v4/pages/assets/upsert-hashes',
    {method:'POST', headers:auth, body: JSON.stringify({hashes: __HASHES__})});
  const form = new FormData();
  form.append('manifest', JSON.stringify(__MANIFEST__));
  form.append('branch', 'main');
  const dep = await cloudflare.request({method:'POST',
    path:`/accounts/${acct}/pages/projects/__PROJECT__/deployments`, body: form});
  return { url: dep.result && dep.result.url, id: dep.result && dep.result.id };
}
""".replace("__JWT__", jwt).replace("__HASHES__", json.dumps(hashes)) \
   .replace("__MANIFEST__", json.dumps(manifest)).replace("__PROJECT__", PROJECT)
    out = cf_execute(final_code)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
