# Reference UI — baseline analysis (before repair)

Evidence: `docs/frontend-qa/screenshots/before/` (Playwright/Chromium 1440x900 light + dark; 2 tests passed, 22.4s, run by Lead under escalated sandbox).
Raw data: `audit-light-desktop.json`, `audit-dark-desktop.json`, `checks-light-desktop.json`, `diagnostics-{light,dark}-desktop.json`, 30 PNGs.
Code: `frontend/src/components/chat/{ReferenceDetail,ReferenceChipList,Composer.module.css,references}.ts(x)`.
Method note: all numeric values below are `getComputedStyle()` / `getBoundingClientRect()` values captured in the real browser. Audit `chips`/`detail` blocks are document-order-scoped (see §4 caveats).

## 1. Root causes (composer, light, 1440)

| # | Defect | Measured baseline | Cause |
|---|---|---|---|
| 1 | Detail block is a tall form-like stack | media detail `774x142`, quote detail `774x170`; composer card grows `96 -> 280 -> 308` (+184/+212 px) | `ReferenceDetail.tsx` renders 5 separate blocks: header, title, subtitle, target label, textarea; `.referenceDetail` gap 4px, padding 8px 10px, border 1px (Composer.module.css:224). Arithmetic: 16(header)+20(title)+16(subtitle)+16(target)+40(textarea)+4x4(gaps)+16(padding)+2(border)=142. |
| 2 | Duplicated source rows | media: header `来源 · 媒体` + subtitle `媒体库` + target `媒体库 · 42`; quote: header `来源 · 引用` + subtitle `引用消息` + target `来源消息 · entry-user-1` | Header string is hardcoded in ReferenceDetail (`来源 · {type label}`), subtitle is passed per reference, and `referenceTargetLabel()` (references.ts) appends a *second* meta row (`媒体库 · ${media_id}`, `来源消息 · ${message_id}`). Three sources of the same fact. |
| 3 | Raw ids / library wording leak | textPresence: `hasSourceMediaHeader=true`, `hasMediaLibraryLabel=true`, `hasSourceMessageUuid=true` (quote row); real ids can become UUIDs because `sourceId` falls back to `id` | `references.ts` `referenceTargetLabel` + `readMediaChatReferenceEvent` sourceId fallback. |
| 4 | Native textarea chrome | border-width 0 all sides (Tailwind preflight), visible ring = UA focus outline `outline: 1px auto rgb(16,16,16)` when focused (unfocused style none); `resize: vertical`; fixed `height: 40px` (rows=2 x 20px line-height), `scrollHeight=clientHeight=40` | `Composer.module.css:286` `.referenceDetailEditor` sets only `font-size/line-height/border-radius`; no `appearance/outline/resize` reset. `ReferenceDetail.tsx` textarea has `rows={2}` and no auto-grow. Tailwind preflight (`globals.css:1 @import "tailwindcss"`) zeroes the native border, so only the UA focus ring is visible. |
| 5 | No cover thumbnail | chip `coverImgCount=0`, `coverImgSrc=null`; history media chip shows a Film icon badge (`badges=2` = media+quote icon glyphs) | `ReferenceChipList.tsx` renders `ReferenceIcon` only; `MediaChatReference.cover` is available in state but never used. |
| 6 | Pill radius | chip `height:32px`, `border-radius:999px`, border 1px `#d9d9d9` (1.41:1 on white), bg `rgba(0,0,0,.02)`, title 12/16 max-width 220px (140px <=480vw), remove 24x24 radius 999 | Composer.module.css:305 `.referenceChip` radius 999px; capsule look is the current style. |
| 7 | Wrong type hierarchy | header 12/16 `rgba(0,0,0,.45)`; subtitle and target row both 12/16 `rgba(0,0,0,.45)`; title 14/20 w500 `rgba(0,0,0,.88)`; quote text 13/20 `rgba(0,0,0,.65)` | Reference type is stated only in a 12px gray word; meta rows have equal weight to each other, so the eye reads rows of equal importance. |
| 8 | Detail container nearly invisible | detail bg `rgba(0,0,0,.02)` (=#fafafa on #fff), border `#f0f0f0` (1.14:1); card bg #fff | `.referenceDetail` uses fill-quaternary + border-secondary, i.e. both at ~2% delta, so there is no visual grouping. |
| 9 | Card focus-within border jumps | idle card border `#d9d9d9`; after clicking a chip the card border becomes `rgba(0,0,0,.25)` (measured `border-top-color` in mediaDetail/commentFocused) | `.card:focus-within` (Composer.module.css:51) recolours the whole card border whenever any child has focus (chip button/textarea). |
| 10 | History annotation never rendered | history detail: `hasTextarea=false` (correct read-only), `hasComment=false`, `hasAnnotationText=false`, no `[data-testid=reference-comment]` even though refs were submitted with annotations `开场画面很震撼` / `这句台词很经典` | `references.ts` `historyReferenceViews()` hardcodes `annotation: undefined`, so submitted comments are dropped from history display. |
| 11 | Run POST check fails at baseline | `checks-light-desktop.json`: FAIL "collapsed references + annotation reach Run POST" — `expect(received).toBe(expected) Expected 1 Received 0` (15s timeout) | 2 collapsed refs + annotation did not reach the POST body. Behaviour bug or test race (clear+re-inject immediately before send); must be re-verified after fix. |

### 1b. Stray vertical whitespace — mechanism confirmed
Not a `<ul>` reset issue and not detail padding:
- `frontend/src/app/globals.css:1` is `@import "tailwindcss";` -> preflight resets `ul {margin:0; padding:0; list-style:none}` and `border-width:0`. No bullets/margins in screenshots; chip row = exactly 32px li + 2px list padding-top = 34px.
- No default `<p>` margins: the media detail's 5 children sum exactly to 142px (formula in §1 row 1), margins are 0.
- Vertical model measured from card heights (96/134/280/308, all consistent):
  `card = 18 padding (10+8) + scrollRegion [ detail + 4 gap + list 34 ] + 4 gap + input row 40 + toolbar 38`
  => empty 96; +chips 134; +media detail 280; +quote detail 308.
- The airy "blank line" impression comes from: (a) fixed 40px textarea row even when empty (only 20px used, plus native resize handle), (b) duplicated 12px meta rows (16+4px each), (c) detail padding 8px 10px + 4px gaps around 5 blocks whose own line-heights are small (16/20/16/16). If the design wants compact, fix = 1-line/auto-grow comment row, drop the duplicate rows, and tighten detail padding/gap; no margin reset needed.
- Outline: empty composer card 800x96 @top 792; narrow (390x844) card 366 wide, max-height 354.48px (=42dvh), padding-inline 10; toolbar 38px visible in all stages; no horizontal overflow (scrollWidth 390 = innerWidth 390).

## 2. Theme token resolution (light / dark)

Provider writes only 4 vars inline on `<html>` (`LobeProvider.tsx:145-146`): `--ant-color-primary`, `--ant-color-primary-hover`, `--ant-color-primary-active`, `--ant-color-text-light-solid`. Everything else resolves inside the antd `cssVar: {key:'app'}` scope (`LobeProvider.tsx:181-199`), which is where the composer lives.

| token | documentElement (root, legacy/fallback) light | composer scope light | documentElement dark | composer scope dark |
|---|---|---|---|---|
| `--ant-color-primary` | `#0072f5` | `#0072f5` | `#0364d3` | `#0364d3` |
| `--ant-color-primary-hover` | `#2994ff` (provider) | `#2994ff` | `#2787e8` | `#2787e8` |
| `--ant-color-primary-active` | `#005acf` (provider) | `#005acf` | `#0751a6` | `#0751a6` |
| `--ant-color-primary-border` | `#aaaaaa` (NOT provider) | `#59a3f9` (=mix(primary,#fff,35%)) | `#666666` (NOT provider) | `#094890` (=mix(primary,#141414,35%)) |
| `--ant-color-primary-bg` | `#f5f5f5` (NOT provider) | `#e6f6ff` | `#111111` (NOT provider) | `#0e3058` |
| `--ant-color-border` | `#dcddde` (NOT provider) | `#d9d9d9` | `#2e2f32` (NOT provider) | `#424242` |
| `--ant-color-border-secondary` | `#ebebec` | `#f0f0f0` | `#242527` | `#303030` |
| `--ant-color-border-tertiary` | `""` | `""` | `""` | `""` |
| `--ant-color-fill-quaternary` | `rgba(0,0,0,.015)` | `rgba(0,0,0,.02)` | `rgba(255,255,255,.02)` | `rgba(255,255,255,.04)` |
| `--ant-color-fill-tertiary` | `rgba(55,55,88,.03)` | `rgba(0,0,0,.04)` | `rgba(225,233,242,.12)` | `rgba(255,255,255,.08)` |
| `--ant-color-bg-container` | `#ffffff` | `#ffffff` | `#1b1c1d` (NOT provider) | `#141414` |
| `--ant-color-text-quaternary` | `#b1b3b5` | `rgba(0,0,0,.25)` | `#4e5052` | `rgba(255,255,255,.25)` |
| `--ant-color-text-secondary` | not captured | `rgba(0,0,0,.65)` (measured: quote text) | not captured | `rgba(255,255,255,.65)` (antd token) |
| `--ant-color-text-tertiary` | not captured | `rgba(0,0,0,.45)` (measured: header) | not captured | `rgba(255,255,255,.45)` (measured: header) |

Root documentElement carries an older palette (`#aaaaaa/#f5f5f5/#dcddde/#ebebec/#b1b3b5/#1b1c1d`) that the provider does not write; it is not antd and must not be used outside the `.app` scope. Inside the composer the CSS-module `var(--ant-color-*)` usages resolve correctly (measured colors equal the antd token values, not the CSS fallbacks).

### Focus-border recommendation (contrast measured, WCAG 3:1 needed for UI components)
- `--ant-color-primary-border` is **not usable as the sole focus indicator**: `#59a3f9` on `#fff` = **2.61:1** (light), `#094890` on `#141414` = **2.05:1** (dark).
- Usable substitutes: `--ant-color-primary` (`#0072f5` on white = **4.44:1**; `#0364d3` on `#141414` = **3.30:1**) or `--ant-color-primary-hover` (`#2994ff` = **3.10:1** light, `#2787e8` = **5.02:1** dark).
- A genuinely low-saturation derived border (`color-mix(in srgb, primary 55%, border)`: `#62a0e8` / `#1f5592`) is 2.72:1 / 2.43:1 — still below 3:1, acceptable only as an extra soft ring next to a 1px primary border.
- Suggested rule for the comment editor: `outline: none; resize: none; border: 1px solid var(--ant-color-border); border-radius: 8px; background: var(--ant-color-fill-tertiary);` + `:focus-visible { border-color: var(--ant-color-primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--ant-color-primary) 18%, transparent); }` (auto-adapts both themes). Override target: `.referenceDetailEditor` in `frontend/src/components/chat/Composer.module.css:286`.

## 3. Baseline behaviour checks (light)
PASS: chip count 2; Enter inserts newline (`value="这段很重要\n第二行评论\n"`); clicking expanded chip collapses; switching chip keeps annotation; open another chip switches detail; history detail read-only (no textarea, no remove); history comment row (recorded pass with note "NO comment paragraph (baseline bug)" — see §1 row 10); no horizontal overflow at 390; toolbar visible at 390; delete removes chip without expanding.
FAIL: "collapsed references + annotation reach Run POST" — 0 captured requests (see §1 row 11).
Diagnostics: `pageErrors=[]`; failedRequests dominated by unmocked `GET /api/v2/agent/events/snapshot` and `GET /api/v2/features` (`net::ERR_FAILED`, repeating) plus initial 401 `/api/v2/me`; console errors are antd deprecations (`Modal maskClosable`, `Image rootClassName`) — pre-existing, not visual.

## 4. Audit caveats (do not over-read raw JSON)
- `chips` block reads the **first** chip list in document order = the history message list (quote chip), so `chips.count=1/first.type=quote` even in `emptyComposer`; composer chip truth = checks + `[data-testid=composer-card] [data-testid=reference-chip-list] li[data-reference-id]`.
- `detail` block reads the **first** `[data-testid=reference-detail]` in the document; in `narrowCollapsed/narrowMediaDetail` that is the still-open history detail (212x110), not the composer detail. Composer detail values are only valid in mediaDetail/commentFocused/quoteDetail stages.
- For the "after" run both collectors should be scoped to `[data-testid=composer-card]` (I can patch the temporary spec; no screenshot/state change).

## 5. After acceptance checklist ("after" artifacts: `docs/frontend-qa/screenshots/after/`)

| ID | Check | Selector / assertion |
|---|---|---|
| A1 | chips render both refs, collapsed by default | `[data-testid=composer-card] li[data-reference-id]` count 2, types media+quote; `[data-testid=reference-detail]` count 0 |
| A2 | media chip uses real cover, not icon-only | `li[data-reference-type=media] img` count 1, `naturalWidth>0`, src = cover URL; no Film glyph badge |
| A3 | chip geometry per new spec | computed height/border-radius/font-size equal target values (fill exact numbers from user spec; baseline 32/999px/12px must change if spec says so) |
| A4 | chip expands/collapses one detail | click main button -> `aria-expanded=true` + exactly 1 `[data-testid=reference-detail]`; click again -> 0 |
| A5 | switching chips swaps detail without losing comment | type comment on media, switch to quote and back -> comment text still present |
| A6 | annotation indicator only when comment exists | `[data-testid=reference-annotation-indicator]` absent initially, present after comment, still present when collapsed |
| B1 | no duplicated/raw source text | detail `innerText` does NOT match `媒体库 ·|来源 · 媒体|来源消息|entry-user-\d|UUID regex`; line count per spec |
| B2 | compact grouped detail | detail height < 142 (target per spec), visually grouped: detail bg/border differ from card bg in both themes |
| B3 | media detail shows cover + title; quote detail shows `[data-testid=reference-quote-text]` text 第二句 with quote styling | count/img/naturalWidth assertions |
| B4 | composer card with detail no longer jumps to 280/308 | card height per spec (target TBD), no clipped toolbar |
| C1 | comment editor is not native-looking | `textarea` in detail: computed `resize:none`; `outline-style` none OR custom border/box-shadow; height is 1-line (~<=36px) when empty |
| C2 | multiline auto-grow | fill 3 lines -> offsetHeight increases; at max-height `scrollHeight>clientHeight` and no layout break |
| C3 | Enter inserts newline, does not send | value contains `\n`; no new Run POST |
| C4 | comment survives collapse/reopen/switch and reaches Run POST | POST `/api/v2/agent/runs` body.input.references[quote].annotation == entered text (baseline FAIL must PASS) |
| C5 | delete removes chip+comment without opening detail | click `button[aria-label^="移除引用"]`; count 1, no expanded detail, indicator gone |
| C6 | bridge events still inject refs (media+quote) exactly once each | dispatch both events -> count 2, no duplicates |
| D1 | 390x844 no horizontal overflow; toolbar visible | `documentElement.scrollWidth === innerWidth`; toolbar box bottom <= viewport; chips wrap |
| D2 | dark theme tokens | bg `#141414`; detail bg `rgba(255,255,255,.04)`; border ~`#303030`; focus border contrast >= 3:1 |
| D3 | screenshots regenerated for every baseline state | `after/light-01..08`, `dark-09..11`, `narrow-390-07-*` (full + region) |
| E1 | history read-only | click history chip -> detail `[data-reference-mode=readonly]`, no textarea, no remove button |
| E2 | history annotation rendered read-only (baseline bug) | `[data-testid=reference-comment]` present with `开场画面很震撼` and `这句台词很经典` |
| E3 | history keeps 查看来源, composer does not | button text 查看来源 only inside `article[data-entry-id=entry-user-h]` |
| F1 | a11y/contracts | chip `aria-expanded` toggles; `aria-label^=引用：`; remove `aria-label^=移除引用：`; detail `aria-label=引用详情` |
| F2 | no page errors / no unexpected failed requests | `pageErrors=[]`; failedRequests only known mock gaps (or mocked now) |

Notes: exact numeric targets for A3/B2/B4 must come from the user spec ("compact", chip radius/height); everything else is measurable with the selectors above. For the after run I will compare each row against `before/` JSON and report PASS/FAIL + evidence paths.
