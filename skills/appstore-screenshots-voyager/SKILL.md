---
name: appstore-screenshots-voyager
description: Localize any app's App Store screenshots into other languages with the Voyager API. Translates the text, runs Ideogram 4.6 masked edits on Voyager (model `ideogram-4.6`, operation `edit`) so only the text boxes change, composites the result over the source-language master and exports App Store sizes. Use when asked to translate, localize, fix or add a language to App Store screenshots.
---

# App Store screenshots with Voyager

Localizes a set of finished source-language screenshots (usually English) into other languages. Only the text
changes: everything outside the text boxes stays pixel-identical to the master.

The bundled script `scripts/voyager_edit.py` (in this skill's folder) runs every step that touches Voyager or
images. It needs Python 3 with Pillow and nothing else. Run it with `python3 <skill dir>/scripts/voyager_edit.py`;
`python3 … voyager_edit.py` with no arguments prints its help.

## Project layout

Work in the app's screenshot folder (default `screenshots/appstore/`; pass `--root <dir>` for another).
Create what's missing:

| Path | What |
|---|---|
| `_masters/<slide>.png` | Source-language masters. The only base for every language. Never edit them. |
| `_masks/boxes.json` | Text boxes per slide, in master pixels: `{"<slide>": {"<box>": [x0, y0, x1, y1]}}`. |
| `_masks/spec.json` | What each box contains: `{"<slide>": {"<box>": [["<where and style>", "<text key>"], …]}}`. Several keys per box are allowed (e.g. a headline box with two lines and a subline). |
| `<source>/texts.json` | Source strings (default source `en-US`). |
| `<locale>/texts.json` | Same keys translated: `{"language": "Spanish (Mexico)", "direction": "ltr", "slides": {"<slide>": {"<key>": "…"}}}`. `direction` is `rtl` for Arabic and Hebrew. |
| `_masks/<slide>-mask.png` | Generated: white = keep, black = edit. |
| `<locale>/raw/` | Generated: raw model outputs and `<slide>-comp.png` (full-res composite, base for fix passes). |
| `<locale>/<slide>.png` | Generated: final screenshot at App Store size. |

Name locale folders with App Store Connect codes (`en-US`, `es-MX`, `fr-FR`, `de-DE`, `ja`, `ko`, `zh-Hans`,
`zh-Hant`, `pt-BR`, `ar-SA`, `he`, `hi`, `th`, …) so they upload straight to the right localization.

### Setting up a new project

1. Put the masters in `_masters/`. Use the size you'll ship in the same aspect ratio (e.g. 1290x2796 for 6.7"/6.9", or a model-friendly size with that ratio such as 1248x2704). Never crop later.
2. Measure every text area on each master and write `boxes.json`. Pad boxes a little beyond the glyphs, but keep them off icons and pill edges. Look at the masters to measure; check by drawing the boxes on a copy.
3. Write `spec.json`. Describe each string's place and look precisely ("headline line 2, heavy red #FF3B47 caps", "small pill with red fill and white text"), because the model redraws from this description.
4. Write the source `texts.json`. Add `_notes.do_not_translate` for brand names and anything that must stay.
5. `voyager_edit.py masks` builds the masks. Check them over the masters.

## Voyager setup

- `VOYAGER_API_KEY` (`vy_live_…`) must be in the environment. Create it at https://voyager.so/dashboard/api. Never commit it; keep it in an untracked `.env`.
- The workspace needs a paid plan or Pay-as-you-go credits (Free returns `402 paid_plan_required`). Ideogram 4.6 needs Starter or higher.
- Check the key: `curl -s https://api.voyager.so/v1/account -H "Authorization: Bearer $VOYAGER_API_KEY"`.
- Model: **`ideogram-4.6`**, operation `edit`. Edit pricing (voyager.so/pricing, 2026-12): low 3, medium 6, **high 22 credits per image**. Budget slides × locales × 22 at high quality.
- Read the live schema once: `voyager_edit.py schema ideogram-4.6`. The script fills `image`/`images`, the mask field (if the schema has one), `quality: high`, `magic_prompt` off, and `image_size` (master size) or `aspect_ratio: auto`. Add anything else with `--set key=value`. If the schema has no mask field the edit still works, because the composite clips the change to the mask.
- `--dry-run` prints the request body and its cost estimate (`POST /v1/estimate`) without spending credits. Use it before the first real run.
- Docs: https://docs.voyager.so/llms.txt. API basics: `POST /v1/files`, PUT the bytes to `upload_url`, `POST /v1/files/{id}/complete`; `POST /v1/jobs` with an `Idempotency-Key`; poll `GET /v1/jobs/{id}?wait=25` until `succeeded`; download `outputs[0].url` (signed, 1 hour). Uploads are kept 7 days; the script caches their ids in `_masks/voyager_files.json` and re-uploads when stale or changed.

## Localizing

`S=<skill dir>/scripts/voyager_edit.py`

1. **Translate.** Write `<locale>/texts.json` with exactly the source's keys.
   - Keep the source's casing style (ALL CAPS headlines stay caps where the script has case). Keep lines about as long as the source so they fit the box.
   - Never translate `_notes.do_not_translate` items.
   - If the app is localized, reuse its own UI strings for text that appears inside the phone, so the screenshot matches the app.
   - A string identical to the source is kept from the master automatically.
2. **Check the prompt and cost once:** `python3 $S prompt <locale> <slide>`, then `python3 $S run ideogram-4.6 <locale> --dry-run`.
3. **Run:** `python3 $S run ideogram-4.6 <locale> [<locale>…] [--slides a,b]`. For each slide this writes `<locale>/raw/<slide>.png`, composites it inside the mask and saves `<locale>/<slide>.png` at `--size` (default 1290x2796).
4. **QA every slide.** Look at each final image at full size. Compare every string letter for letter with `texts.json`. Check that pills, buttons and colours are unchanged, and that RTL text reads right to left.
5. **Fix pass** for boxes with errors: `python3 $S fix ideogram-4.6 <locale> <slide>:<box,box>`. This edits `<locale>/raw/<slide>-comp.png` with a mask of only those boxes and composites again. Repeat until clean.
6. If a box still fails after two fix passes (typical for small UI text and complex scripts), render that string locally instead: draw it with Pillow (built with raqm, for shaping and bidi) on a text-free copy of the box, at the source line's position, size and colour, with the platform font for the script (SF Pro, Hiragino for ja/zh, Apple SD Gothic Neo for ko, Sukhumvit for th, Kohinoor for hi, SF Arabic / SF Hebrew). Then paste it into `<locale>/<slide>.png`.

## Rules

- Only ever edit inside masks and composite over the master. Never run whole-image edits on a finished slide: each pass re-renders the image and washes out colour and detail.
- Every masked box must be in the prompt. Ideogram invents text in a masked box it gets no instruction for; that's why unchanged boxes are excluded from the composite.
- Describe colours and shapes in `spec.json` correctly. A wrong description recolours the pill or button on a fix pass.
- Ideogram reliability: large headlines are usually right. Small UI text often has typos, CJK can swap lookalike characters, and Thai, Hindi and Arabic can come out garbled. Always QA, and expect step 6 for those scripts.
- Leave unmasked any text that should stay in the source language (file names, brand names, sample data).
- After changing a master: update `boxes.json` if text moved, run `masks`, then re-run every locale. The script re-uploads changed files by itself.
