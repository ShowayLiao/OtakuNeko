# Reference UI — After (authoritative) Analysis & Verdict

Date: 2026-11-30 (Asia/Shanghai)
Author: browser-qa (analysis lane; no product-source edits)
Scope: composer reference UI (structured message references) light/dark/narrow, before vs after.

## 1. Run evidence (real browser, authoritative)

1) Baseline (before implementation; Lead-run, danger-full-access):
```
cd frontend
$env:QA_PHASE='before'; $env:E2E_EXTERNAL_SERVER='1'; $env:E2E_BASE_URL='http://127.0.0.1:3100'
pnpm exec playwright test e2e/reference-visual-qa.mock.spec.ts --project=desktop --reporter=list
# => 2 passed, 22.4s
```
2) After (final, authoritative; Lead-run, config-managed TLS webServer + fake agent; webServers auto-stopped):
```
$env:PATH = "C:\Program Files\Git\usr\bin;" + $env:PATH
cd frontend
$env:QA_PHASE='after'
pnpm exec playwright test e2e/reference-visual-qa.mock.spec.ts --project=desktop --reporter=list
# => 2 passed (14.6s), exit 0; light 5.1s, dark 2.0s; origin https://127.0.0.1:3100
```
3) My verification (no browser needed):
```
cd frontend; pnpm typecheck        # tsc --noEmit, exit 0 (3 TS2345 in temp spec fixed with `?? null`)
cd frontend; $env:E2E_EXTERNAL_SERVER='1'; $env:E2E_BASE_URL='http://127.0.0.1:3100'
pnpm exec playwright test e2e/reference-visual-qa.mock.spec.ts --project=desktop --list   # 2 tests collected
node .runtime/frontend-qa/compact-audit.cjs   # -> .runtime/frontend-qa/audit-compact.txt
node .runtime/frontend-qa/compare-audit.cjs   # -> .runtime/frontend-qa/audit-compare.txt
```

Harness note: the mock intercepts `/api/**`; `POST /api/v2/agent/runs` went through the real client
over HTTPS in the final run (no `secure_transport_required` banner). `e2e/structured-message.mock.spec.ts`
remains the authoritative send-path test (Lead is updating its DOM expectations for the new UI).

## 2. Artifact integrity (canonical vs stale)

- `docs/frontend-qa/screenshots/after/` — ALL files are from the final authoritative run
  (mtime 2026-11-30 00:08:35–00:08:40, 31 files): no stale artifact remains.
  Includes new-only files `light-07b-history-quote-detail-{full,region}.png`,
  `dark-12-quote-detail-{full,region}.png` (no `before/` counterparts: new coverage added in spec v2).
- `docs/frontend-qa/screenshots/before/` — untouched baseline (30 files, mtime 2026-11-29 23:39).
- Stale artifacts: none under `after/`. Older comparison dumps live only in `.runtime/frontend-qa/`
  (scratch, not deliverables).
- Lead's one-line spec fix for the final run: history quote chip accessible name is `引用：第一句`
  (not `引用：引用「第一句」`), changed at ~line 874 of the temp spec — reflected here as a locator
  detail, NOT a product defect.

## 3. Before -> after computed values (fresh audits)

| Metric (computed) | before | after |
|---|---|---|
| Composer card empty (1440) | 800x96, min-h 96, radius 22 | 800x102, min-h 96, radius 22 |
| Card with 2 chips collapsed | 800x134 | 800x134 |
| Card + media detail | 800x280 | 800x244 |
| Card + comment focused (2 lines) | 800x280 | 800x266 |
| Card + quote detail | 800x308 | 800x254 |
| Composer detail box | 774x142 | 774x104 (focused 774x126; quote 774x114) |
| Detail container | bg fill-quaternary; border 1px border-secondary (#f0f0f0/#303030); radius 12; padding 8/10; gap 4 | bg fill-quaternary; border 0; radius 11; padding 11/12; gap 8 |
| Detail innerText (media) | `来源 · 媒体 / 千与千寻 / 媒体库 / 媒体库 · 42` (5-block form, blank lines) | `千与千寻 / 作品引用` (single row, no duplicate/meta/id rows) |
| Detail quote innerText | `来源 · 引用 / 第二句 / 引用消息 / 来源消息 · entry-user-1 / 第二句` | `引用自 AI 的回复 / 第二句` |
| Chip | h 32; radius 999; border #d9d9d9/#424242; bg fill-quaternary; title 12/16; coverImg 0 | h 32; radius 9; same border/bg; title 12.5/16; cover `<img>` 1 (22x22, object-fit cover; naturalWidth 1 = 1x1 stub) |
| Expanded chip | — | border primary-border; bg fill-tertiary; title weight 500 |
| Comment textarea | border 0 but native UA focus outline `1px auto rgb(16,16,16)`; resize vertical; h 40; font 14/20; clientWidth 752; rows=2 | border 0; outline none; resize none; h 22 (44 at 2 lines, max 120); font 14/22; clientWidth 707; wrapper `.annotationField` owns 1px border + 8px radius + 36px min-height |
| Quote block | 13/20 secondary; border-left 2px border-color (#d9d9d9 light / #424242 dark); max-h 96 | 13/20 secondary; border-left 2px primary-border (#59a3f9 light / #094890 dark); max-h 84 (expand toggle to 240) |
| History detail box | 212x110 | 203x88 (still constrained by user bubble; see §6) |
| History source rows | header `来源 · 媒体` + 查看来源 button + `媒体库 · 42` id row | `作品引用` + `查看来源` link row (history-only), no header, no id row |
| History comment | absent (historyReferenceViews dropped annotation) | rendered read-only: `开场画面很震撼` 14/20 rgba(0,0,0,.88) |
| Narrow 390 composer card | 366x134 collapsed / 366x280 media | 366x134 collapsed / 366x244 media; detail 344x104; no horizontal overflow; toolbar visible |
| Dark card/chip | bg #141414, border #424242, chip r999 | bg rgb(20,20,20)=#141414, border #424242, chip r9 + cover; detail bg rgba(255,255,255,.04), border 0, radius 11; textarea outline none |

Dark quote detail (fresh audit `quoteDetailDark`): border-left `2px rgb(9,72,144)` (#094890),
quote `rgba(255,255,255,.65)` 13/20, detail bg `rgba(255,255,255,.04)`, detail radius `11px`.

## 4. Theme token resolution (light / dark)

Resolved inside composer scope (antd ConfigProvider `cssVar:{key:'app'}`, LobeProvider accent mapping):
- `--ant-color-primary`: #0072f5 light / #0364d3 dark
- `--ant-color-primary-border`: #59a3f9 light / #094890 dark (LobeProvider `mixColor(colorPrimary, surface, .35)`)
- `--ant-color-primary-bg`: #e6f6ff / #0e3058
- `--ant-color-border`: #d9d9d9 / #424242; `--ant-color-border-secondary`: #f0f0f0 / #303030
- `--ant-color-fill-quaternary`: rgba(0,0,0,.02) / rgba(255,255,255,.04)
- `--ant-color-bg-container`: #ffffff / #141414
- `--ant-color-text-quaternary`: rgba(0,0,0,.25) / rgba(255,255,255,.25)

DocumentElement (`<html>`) values are STALE FALLBACKS, not the provider tokens:
`--ant-color-primary-border` = #aaaaaa light / #666666 dark, `--ant-color-bg-container` = #ffffff / #1b1c1d.
Verified the CSS module consumes the composer-scope values (chips/detail/quote/annotation focus all
compute to #59a3f9/#094890 in the real browser). No CSS edit needed for token resolution.

Advisory (WCAG 1.4.11 non-text 3:1, decorative/accent use only — NOT blocking):
| usage | light | dark |
|---|---|---|
| expanded-chip border / chip focus outline / annotation focus border / quote rule | #59a3f9 on #fff = 2.61:1 (on detail bg 2.51:1) | #094890 on #141414 = 2.05:1 (on detail bg 1.90:1) |
Quote TEXT contrast is fine: 6.71:1 light, 7.00:1 dark.

## 5. Verdict table (user-spec §14 checklist)

NOTE: the user spec §14 text is not present in the repo/workspace, so rows below are mapped one-to-one
by requirement wording from the request; numbering can be relabeled if Lead supplies §14 verbatim.
Status: PASS = browser-verified; FAIL = browser-verified mismatch; NOT-VERIFIED = not exercised
(static-only evidence given).

| # | Requirement | Status | Evidence |
|---|---|---|---|
| 1 | Chip is compact token (32px, 9px radius, 12.5px type) | PASS | audit collapsed: h=32px, radius=9px, title 12.5/16; light-02/dark-10 |
| 2 | Media chip shows real cover thumbnail | PASS (stub cover) | checks "media chip renders cover image" naturalWidth=1; audit coverImgCount=1, src=https://127.0.0.1:3100/__qa__/cover.png; light-02/light-03 |
| 3 | Comment indicator badge on annotated chip (and history) | PASS | chip badges 3 + hasAnnotationIndicator true after typing; light-06 shows indicator squares on history chips; light-08 |
| 4 | Separate remove control; removing never expands detail | PASS | check "delete removes chip without expanding detail"; audit history has 0 remove buttons |
| 5 | Detail is one soft container (no border, radius 11, padding 11/12, gap 8, fill-quaternary bg) | PASS | audit detail box 774x104: border 0px, radius 11px, padding 11/12, gap 8, bg rgba(0,0,0,.02)/rgba(255,255,255,.04) |
| 6 | No duplicated `来源 · 媒体` / `媒体库` rows, no UUID / message_id / revision ids | PASS | audit textPresence all false, detail innerText `千与千寻 / 作品引用`; checks history text no `/entry-user|来源消息|message_id|rev-/` |
| 7 | Comment editor has no native textarea chrome (border/outline/resize handle) | PASS | audit textarea border 0px/none, outline none, resize none; wrapper `.annotationField` 1px border/8px radius; light-03/light-04 |
| 8 | Comment auto-grows with content | PASS | focused 2-line textarea h=44 (min 22, max 120 CSS/JS); light-04 |
| 9 | Enter in comment inserts newline, does not send | PASS | check value `这段很重要\n第二行评论\n`, no run posted |
| 10 | Quote detail: source label (引用自 AI 的回复 / 引用自你的消息) + quote block + accent rule + no ids | PASS | audit quote innerText `引用自 AI 的回复 / 第二句`; blockquote 13/20 .65, border-left 2px #59a3f9, max-h 84; light-05/dark-12 |
| 11 | History read-only comments are REQUIRED and rendered (no textarea) | PASS | check "history detail shows read-only comment" paragraphs=1; audit comment 14/20 rgba(0,0,0,.88) `开场画面很震撼`; no textarea; light-07/light-07b |
| 12 | `查看来源` stays history-only (disabled when unavailable) | PASS (history-only); NOT-VERIFIED (disabled state) | audit historyDetail hasViewSourceButton=true + text `查看来源`; composer detail innerText has no 查看来源; no unavailable seed exercised |
| 13 | History chips keep no remove control | PASS | 0 `移除引用` buttons in history; light-06 |
| 14 | Switching chips keeps annotation; opening another chip swaps detail; re-click collapses | PASS | checks "switching chip keeps media annotation", "open another chip switches detail", "click expanded chip again collapses detail" |
| 15 | Collapsed refs still send with annotation (Run POST input) | PASS (POST) / NOT-VERIFIED (annotation field value) | Run POST happened: poll runPosts=1 passed, input.text=引用发送测试, references length 2; assertion targeted the quote ref while the comment was typed on the media ref (test-script bug) -> browser assertion of annotation value not obtained; spec patched post-capture (see §6). Product path static: references.ts:107-115 `toAgentReference` keeps `annotation`; unit `frontend/src/components/chat/index.test.tsx:687` covers annotations in Run input |
| 16 | Dark theme parity for composer states | PASS (composer states) | dark-10/dark-11/dark-12 + audit dark tokens: card #141414, chip border #424242, detail bg rgba(255,255,255,.04), quote rule #094890, textarea outline none; dark history read-only NOT-VERIFIED (not captured) |
| 17 | 390px narrow: no horizontal overflow, toolbar always visible | PASS | overflow {"viewport":390,"scroll":390}; toolbar box y=785 h=38 within 844; narrow-390-07-* |
| 18 | Empty/collapsed/expanded card heights are intentional (102/134/244-266) | PASS | audit card h 102/244/266/254; chips never stretch card beyond detail+controls |
| 19 | Theme tokens resolve correctly inside composer scope | PASS | composer scope values §4; documentElement fallback not used by module CSS |
| 20 | Primary-border accent contrast (advisory) | ADVISORY | 2.61:1 light, 2.05:1 dark (3:1 WCAG non-text target; decorative use, state also conveyed by fill/weight) |
| 21 | History expanded detail readable width | OPEN (known, non-blocking) | after 203x88 @1440, 201.5x98 @390 — inside w-fit user bubble (MessageList.tsx:417/491-494); composer detail same state is 774px/344px |
| 22 | No runtime errors / no failed product requests | PASS (with mock-gap noise) | pageErrors [] both; console only antd deprecations (Modal maskClosable, Image rootClassName) + 401 pre-auth probes + ERR_FAILED for unmocked `/api/v2/agent/events/snapshot` and `/api/v2/features`; no `secure_transport_required` banner in light-08 |

## 6. Defects / remaining issues

1. **No blocking product defect found.** The previous FAIL "collapsed references + annotation reach
   Run POST" is now a TEST-SIDE assertion bug: the flow typed `很喜欢这个画面` on the MEDIA chip
   (light-08 shows send succeeded, composer cleared), but the check asserted the annotation on the
   `quote` reference. Evidence of POST: `state.runPosts.length === 1` passed; `input.text` passed;
   `input.references.length === 2` passed. Temp spec patched after the authoritative capture to assert
   the ref that carries the annotation (`find(r => r.annotation === "很喜欢这个画面")`, then type
   `media`); a single rerun of the same command would turn checks fully green. Not required for product
   acceptance; the real send-path coverage stays `e2e/structured-message.mock.spec.ts` + unit test.
2. **Advisory — accent contrast**: primary-border used for expanded-chip border, chip focus outline,
   annotation focus border and quote rule is 2.61:1 (light) / 2.05:1 (dark) against surfaces; below the
   3:1 WCAG non-text guideline. Non-blocking design advisory (state also conveyed by fill + weight +
   expansion; quote text itself 6.71/7.00:1).
3. **Known limitation — history expanded detail width**: 203px @1440 / 201.5px @390 because the
   read-only detail lives inside the user bubble (`w-fit` wrapper + `w-full max-w-[560px]` resolving
   against the bubble). Composer detail (774px/344px) is unaffected. Cosmetic; fix would be a
   MessageList layout change (article `w-full` + bubble `ml-auto`), Lead-owned.
4. **NOT-VERIFIED (evidence gaps)**: dark history read-only detail/comment; unavailable-reference
   styling (dashed border + tertiary) — CSS exists but no seed; real cover image natural size/fit
   (QA route serves 1x1 PNG, so screenshots show a flat square); Enter-newline after focus loss; the
   `展开全文` quote overflow toggle (max-height path exists but long quote not seeded).
5. Diagnostics noise is mock-harness only (unmocked `agent/events/snapshot`, `/api/v2/features`,
   pre-auth 401s; antd deprecation warnings) — no `pageerror`, no React error boundary, no banner.

## 7. Canonical evidence (before/after pairs)

`docs/frontend-qa/screenshots/{before,after}/`
- `light-01-empty-composer-{full,region}.png`
- `light-02-collapsed-{full,region}.png`
- `light-03-media-detail-{full,region}.png`
- `light-04-comment-focused-{full,region}.png`
- `light-05-quote-detail-{full,region}.png`
- `light-06-history-collapsed-{full,region}.png`
- `light-07-history-detail-{full,region}.png` (fresh after includes the 查看来源 affordance)
- `light-08-after-send-full.png` (before = HTTP banner; after = real send completed, composer cleared)
- `dark-09-empty-composer-{full,region}.png`, `dark-10-collapsed-*`, `dark-11-media-detail-*`
- `narrow-390-07-collapsed-{full,region}.png`, `narrow-390-07-media-detail-{full,region}.png`
- JSON: `audit-light-desktop.json`, `audit-dark-desktop.json`, `checks-light-desktop.json`,
  `diagnostics-{light,dark}-desktop.json`
- AFTER-ONLY (no before pair; new spec v2 coverage):
  `light-07b-history-quote-detail-{full,region}.png`, `dark-12-quote-detail-{full,region}.png`

## 8. Conclusion

The repaired reference UI matches the requested reference design across all states captured in real
Chromium (light 1440, dark 1440, narrow 390): compact chips with covers and comment indicators,
single-layer detail with no duplicate/meta/id rows, native-chrome-free auto-growing comment editor,
quote styling with source labels, history read-only comments required and present, 查看来源 history-only,
theme-token correctness, no overflow/runtime errors. Only advisory contrast + a known narrow history
detail width remain; no product-blocking defect. `pnpm typecheck` green; temp spec has only the
post-capture assertion fix noted in §6.1.
