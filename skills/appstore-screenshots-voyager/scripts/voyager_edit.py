"""Localize App Store screenshots with masked Ideogram edits through the Voyager API (https://docs.voyager.so).

Needs VOYAGER_API_KEY (vy_live_...) in the environment and Pillow (standard library otherwise).
Every command takes --root <dir> (default: screenshots/appstore, relative to the current directory).

Layout under <root> (see SKILL.md):
  _masters/<slide>.png          source-language masters (never edited)
  _masks/boxes.json             {"<slide>": {"<box>": [x0, y0, x1, y1], ...}, ...}  pixels in the master
  _masks/spec.json              {"<slide>": {"<box>": [["<where/style>", "<text key>"], ...], ...}, ...}
  <locale>/texts.json           {"language": "Spanish (Mexico)", "direction": "ltr", "slides": {"<slide>": {"<key>": "..."}}}

Commands:
  models                                   list models that run the `edit` operation
  schema <model>                           print the model (edit input_schema, defaults, price)
  masks [slide ...]                        build _masks/<slide>-mask.png from boxes.json (white = keep, black = edit)
  prompt <locale> <slide>                  print the edit prompt
  run <model> <locale>... [--slides a,b]   masked edit of every slide -> <locale>/raw/<slide>.png, then composite
  fix <model> <locale> <slide>:<box,box>   redo some boxes on <locale>/raw/<slide>-comp.png, then composite
  composite <locale> [slide ...]           re-composite existing raw outputs

Options: --source en-US (source locale)  --size 1290x2796 (final size)  --set key=value (extra model input,
JSON-parsed when possible)  --dry-run (print body + POST /v1/estimate, spend nothing).
Use model ideogram-4.6 (Ideogram 4.6, edit operation). quality defaults to high when the model has it.
The mask is sent when the model's schema has a mask field; the composite clips the edit to the mask either way.
"""
import json, os, sys, time, uuid, urllib.error, urllib.parse, urllib.request

from PIL import Image, ImageDraw, ImageFilter

API = "https://api.voyager.so/v1"
OPTS = {"root": "screenshots/appstore", "source": "en-US", "size": "1290x2796"}


# ---------- project files ----------

def P(*parts):
    return os.path.join(OPTS["root"], *parts)


def load(*parts):
    return json.load(open(P(*parts), encoding="utf-8"))


def spec():
    return load("_masks", "spec.json")


def boxes():
    return load("_masks", "boxes.json")


def texts(loc):
    return load(loc, "texts.json")


def master_size(slide):
    return Image.open(P("_masters", f"{slide}.png")).size


def make_mask(slide, box_names, out):
    im = Image.new("L", master_size(slide), 255)
    d = ImageDraw.Draw(im)
    for b in box_names:
        d.rectangle(boxes()[slide][b], fill=0)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.convert("RGB").save(out)
    return out


def unchanged_boxes(loc, slide):
    src, dst = texts(OPTS["source"])["slides"][slide], texts(loc)["slides"][slide]
    return [b for b, items in spec()[slide].items() if all(src[k] == dst[k] for _, k in items)]


def prompt_for(loc, slide, box_names):
    t, src = texts(loc), texts(OPTS["source"])["slides"][slide]
    lang, rtl = t["language"], t.get("direction") == "rtl"
    lines = []
    for box in box_names:
        for where, key in spec()[slide][box]:
            if src[key] != t["slides"][slide][key]:
                lines.append(f'- {where}: replace "{src[key]}" with "{t["slides"][slide][key]}"')
    head = (f"Edit ONLY the text inside the masked areas, translating it to {lang}. Render every new string exactly "
            f"as quoted, letter for letter, in the same font family, weight, colour, size and alignment as the "
            f"original; keep all pills, buttons, icons, chevrons and background shapes unchanged. "
            f"If a string is longer, shrink the font slightly so it fits the same space on one line (two lines for "
            f"paragraphs). ")
    if rtl:
        head += f"{lang} is a right-to-left script: render it correctly right-to-left with proper letter joining. "
    return head + "Replacements:\n" + "\n".join(lines)


def composite(loc, slide, base_p, edit_p, mask_p, keep=()):
    """Paste the edit onto the base only inside the mask; boxes in `keep` always stay as the base."""
    base = Image.open(base_p).convert("RGB")
    edit = Image.open(edit_p).convert("RGB").resize(base.size, Image.LANCZOS)
    m = Image.open(mask_p).convert("L").point(lambda v: 0 if v > 128 else 255)
    d = ImageDraw.Draw(m)
    for b in keep:
        d.rectangle(boxes()[slide][b], fill=0)
    res = Image.composite(edit, base, m.filter(ImageFilter.GaussianBlur(1.5)))
    os.makedirs(P(loc, "raw"), exist_ok=True)
    res.save(P(loc, "raw", f"{slide}-comp.png"))
    w, h = (int(v) for v in OPTS["size"].split("x"))
    res.resize((w, h), Image.LANCZOS).save(P(loc, f"{slide}.png"))
    print("composited", loc, slide)


# ---------- Voyager API ----------

def auth():
    key = os.environ.get("VOYAGER_API_KEY")
    if not key:
        sys.exit("VOYAGER_API_KEY is not set (create one at https://voyager.so/dashboard/api)")
    return {"Authorization": f"Bearer {key}"}


def http(method, url, data=None, headers=None, timeout=90):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def call(method, path, json_body=None, params=None, headers=None):
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    h = {**auth(), **(headers or {})}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode(); h["Content-Type"] = "application/json"
    status, raw = http(method, url, data, h)
    body = json.loads(raw) if raw else {}
    if status >= 400:
        e = body.get("error", {})
        sys.exit(f"{status} {e.get('code')}: {e.get('message')} {json.dumps(e.get('details') or {})}")
    return body


def upload(path):
    """Upload a PNG once per content version; reuse its file_ id until close to expiry (uploads live 7 days)."""
    cache_p = P("_masks", "voyager_files.json")
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    key = os.path.relpath(path, OPTS["root"])
    hit = cache.get(key)
    if hit and hit["mtime"] == os.path.getmtime(path) and hit["expires"] > time.time() + 3600:
        return hit["id"]
    f = call("POST", "/files", headers={"Idempotency-Key": str(uuid.uuid4())},
             json_body={"file_name": os.path.basename(path), "content_type": "image/png",
                        "size_bytes": os.path.getsize(path)})
    status, _ = http(f.get("method") or "PUT", f["upload_url"], open(path, "rb").read(), f.get("headers") or {}, 300)
    if status >= 300:
        sys.exit(f"PUT of {key} failed: HTTP {status}")
    f = call("POST", f"/files/{f['id']}/complete")
    if f["status"] != "ready":
        sys.exit(f"upload of {key} failed: {f.get('error')}")
    cache[key] = {"id": f["id"], "mtime": os.path.getmtime(path), "expires": time.time() + 6.5 * 86400}
    json.dump(cache, open(cache_p, "w"), indent=2)
    print("uploaded", key, f["id"])
    return f["id"]


def edit_schema(model):
    m = call("GET", f"/models/{model}")
    for op in m.get("operation_details") or []:
        if op.get("operation") == "edit":
            return op.get("input_schema") or {}
    sys.exit(f"{model} does not run `edit` (operations: {m.get('operations')})")


def build_input(schema, prompt, src_id, mask_id, size, extra):
    props = schema.get("properties", {})
    inp = {"prompt": prompt}
    if "image" in props:
        inp["image"] = src_id
    elif "images" in props:
        inp["images"] = [src_id]
    else:
        sys.exit(f"model schema has no image/images field: {sorted(props)}")
    mask_field = next((k for k in ("mask", "mask_image", "image_mask") if k in props), None)
    if mask_field:
        inp[mask_field] = mask_id
    if "magic_prompt" in props:
        inp["magic_prompt"] = False if props["magic_prompt"].get("type") == "boolean" else "off"
    if "quality" in props:
        inp["quality"] = "high"
    if "image_size" in props:
        inp["image_size"] = {"width": size[0], "height": size[1]}
    elif "aspect_ratio" in props:
        inp["aspect_ratio"] = "auto"
    inp.update(extra)
    return inp, mask_field


def run_job(model, inp, out_path, dry):
    body = {"model": model, "operation": "edit", "input": inp}
    if dry:
        print(json.dumps(body, ensure_ascii=False, indent=2))
        print("estimate:", json.dumps(call("POST", "/estimate", json_body=body)))
        return False
    job = call("POST", "/jobs", json_body=body, headers={"Idempotency-Key": str(uuid.uuid4()), "Prefer": "wait=30"})
    while job["status"] in ("queued", "running"):
        job = call("GET", f"/jobs/{job['id']}", params={"wait": 25})
    if job["status"] != "succeeded":
        sys.exit(f"{job['id']} {job['status']}: {job.get('error')}")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    status, data = http("GET", job["outputs"][0]["url"], timeout=300)
    if status >= 300:
        sys.exit(f"download failed: HTTP {status} (GET /v1/jobs/{job['id']} for a fresh link)")
    open(out_path, "wb").write(data)
    print("saved", os.path.relpath(out_path, OPTS["root"]), job["id"], "credits", (job.get("credits") or {}).get("charged"))
    return True


# ---------- CLI ----------

def pop_opt(args, name, multi=False):
    vals = []
    while f"--{name}" in args:
        i = args.index(f"--{name}"); vals.append(args[i + 1]); del args[i:i + 2]
    return vals if multi else (vals[-1] if vals else None)


def main():
    args = sys.argv[1:]
    for k in ("root", "source", "size"):
        OPTS[k] = pop_opt(args, k) or OPTS[k]
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    extra = {}
    for kv in pop_opt(args, "set", multi=True):
        k, v = kv.split("=", 1)
        try:
            extra[k] = json.loads(v)
        except ValueError:
            extra[k] = v
    only = pop_opt(args, "slides")
    if not args:
        sys.exit(__doc__)
    cmd = args.pop(0)

    if cmd == "models":
        for m in call("GET", "/models", params={"operation": "edit", "type": "image", "limit": 100}).get("data", []):
            print(m.get("id"), "|", m.get("name"), "| available:", m.get("available"), "|", json.dumps(m.get("price")))
    elif cmd == "schema":
        print(json.dumps(call("GET", f"/models/{args[0]}"), indent=2, ensure_ascii=False))
    elif cmd == "masks":
        for s in args or list(spec()):
            print("wrote", make_mask(s, list(spec()[s]), P("_masks", f"{s}-mask.png")))
    elif cmd == "prompt":
        print(prompt_for(args[0], args[1], list(spec()[args[1]])))
    elif cmd == "composite":
        loc = args[0]
        for s in args[1:] or list(spec()):
            composite(loc, s, P("_masters", f"{s}.png"), P(loc, "raw", f"{s}.png"), P("_masks", f"{s}-mask.png"),
                      unchanged_boxes(loc, s))
    elif cmd == "run":
        model = args.pop(0)
        schema = edit_schema(model)
        slides = only.split(",") if only else list(spec())
        for loc in args:
            for s in slides:
                mask_p = P("_masks", f"{s}-mask.png")
                if not os.path.exists(mask_p):
                    make_mask(s, list(spec()[s]), mask_p)
                src, mask = upload(P("_masters", f"{s}.png")), upload(mask_p)
                inp, mf = build_input(schema, prompt_for(loc, s, list(spec()[s])), src, mask, master_size(s), extra)
                if not mf:
                    print(f"note: {model} takes no mask field; the composite clips the edit to the mask")
                out = P(loc, "raw", f"{s}.png")
                if run_job(model, inp, out, dry):
                    composite(loc, s, P("_masters", f"{s}.png"), out, mask_p, unchanged_boxes(loc, s))
    elif cmd == "fix":
        model, loc, target = args
        s, names = target.split(":"); names = names.split(",")
        schema = edit_schema(model)
        base = P(loc, "raw", f"{s}-comp.png")
        mask_p = make_mask(s, names, P("_masks", "fix", f"{loc}-{s}-mask.png"))
        inp, _ = build_input(schema, prompt_for(loc, s, names), upload(base), upload(mask_p), master_size(s), extra)
        out = P(loc, "raw", f"{s}-fix.png")
        if run_job(model, inp, out, dry):
            composite(loc, s, base, out, mask_p)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
