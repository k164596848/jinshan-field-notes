"""把測試結果寫成一頁沿用網站視覺語言的 HTML 報告（山海慢讀：暖白紙底、細線、明體標題、柔和陰影、朱紅圓戳）。

只用標準函式庫；頁面完全自足（不載入外部字型或腳本，明體與黑體都用系統已安裝的字型），可以直接用瀏覽器開啟或列印。
圖表依循「先選形式、顏色最後」的原則：
  - 總覽是數字卡（不是圖表）；
  - 各組通過情形是「量表列」（每列一個名稱、一條霧藍色的量表、一個數字）；
  - 效能的改版前後對照是啞鈴圖（同一色相的淺深兩階 #8fb0bd → #34586a，已用調色盤驗證工具檢查過在卡片底色 #fbf9f3 上的對比與階差）。
朱紅只留給刊頭的圓戳、強調字與「未通過」；狀態一律是圖示加文字，不只靠顏色。
每個圖表都有表格檢視，數值不靠顏色或滑鼠提示才能讀到。
"""
import base64
import html
import json
from pathlib import Path

PASS, FAIL, ERROR, SKIP = '通過', '失敗', '錯誤', '略過'

ICONS = {
    PASS: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7.25"/><path d="M4.6 8.3l2.2 2.2 4.6-4.9"/></svg>',
    FAIL: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7.25"/><path d="M5.4 5.4l5.2 5.2M10.6 5.4l-5.2 5.2"/></svg>',
    ERROR: '<svg viewBox="0 0 16 16" aria-hidden="true"><path class="tri" d="M8 1.6l6.9 12.2H1.1z"/><path d="M8 6.2v3.6M8 11.9v.2"/></svg>',
    SKIP: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7.25"/><path d="M4.8 8h6.4"/></svg>',
}
STATUS_CLASS = {PASS: 'ok', FAIL: 'bad', ERROR: 'bad', SKIP: 'skip'}

CSS = r"""
:root {
  color-scheme: light;
  --bg: #f5f1e8; --bg-2: #ebe5d8; --paper: #fbf9f3; --ink: #2b2925; --muted: #5c554b; --hair: #d8d1c2; --on-ink: #cfc7b8;
  --seal: #b23a2a; --mist: #34586a; --mist-tint: #dde6e6;
  --good: #3f7a3a; --critical: #b23a2a; --neutral: #6f685c;
  --series-before: #8fb0bd; --series-after: #34586a;
  --head: "Noto Serif TC", "Noto Serif CJK TC", "Source Han Serif TC", "Songti TC", "PMingLiU", serif;
  --body: "Noto Sans TC", "Noto Sans CJK TC", "PingFang TC", "Microsoft JhengHei", system-ui, sans-serif;
  --mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --bd: 1px solid var(--ink); --bd-thin: 1px solid var(--hair);
  --shade-sm: 0 1px 2px rgba(43, 41, 37, .06), 0 4px 12px rgba(43, 41, 37, .05);
  --shade: 0 1px 2px rgba(43, 41, 37, .06), 0 14px 32px rgba(43, 41, 37, .09);
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; scroll-behavior: smooth; scroll-padding-top: 76px; }
body { margin: 0; background: var(--bg) GRAIN; color: var(--ink); font: 400 1rem/1.85 var(--body); -webkit-font-smoothing: antialiased; text-rendering: optimizeLegibility; }
a { color: var(--ink); font-weight: 500; text-underline-offset: 5px; text-decoration-thickness: 1px; }
a:hover { color: var(--seal); }
:focus-visible { outline: 2px solid var(--ink); outline-offset: 3px; border-radius: 2px; }
.kpi.hero :focus-visible, pre:focus-visible { outline-color: var(--bg); }
.wrap { max-width: 1120px; margin: 0 auto; padding: 0 32px; }
.mono { font-family: var(--mono); letter-spacing: .04em; }
h1, h2, h3 { font-family: var(--head); font-weight: 600; letter-spacing: .04em; text-wrap: balance; }
p { text-wrap: pretty; }

/* 頁內導覽：紙色刊頭列，下緣一條細線 */
.topbar { position: sticky; top: 0; z-index: 10; background: var(--bg) GRAIN; border-bottom: var(--bd); }
.topbar .wrap { display: flex; align-items: center; gap: 28px; height: 56px; }
.brand { display: flex; align-items: center; gap: 12px; font-family: var(--head); font-weight: 600; letter-spacing: .16em; white-space: nowrap; }
.brand i { width: 9px; height: 9px; border-radius: 50%; background: var(--seal); }
.topbar nav { display: flex; gap: 26px; margin-left: auto; overflow-x: auto; scrollbar-width: none; }
.topbar nav a { padding: 4px 0; border-bottom: 1px solid transparent; color: var(--muted); font-size: .84rem; font-weight: 500; letter-spacing: .12em; text-decoration: none; white-space: nowrap; transition: color .2s, border-color .2s; }
.topbar nav a:hover { color: var(--ink); border-bottom-color: var(--seal); }

/* 刊頭：直排的報告名稱、明體大字、右上角一枚圓戳 */
.mast { position: relative; display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 44px; margin: 0 0 52px; padding: 72px 0 0; }
.mast-side { grid-row: 1 / span 2; margin: 0; padding: 4px 22px 0 0; border-right: 1px solid rgba(178, 58, 42, .42); writing-mode: vertical-rl; color: var(--muted); font-size: .78rem; font-weight: 500; letter-spacing: .5em; white-space: nowrap; }
.eyebrow { display: flex; align-items: center; gap: 12px; margin: 0 0 22px; color: var(--muted); font-size: .74rem; font-weight: 500; letter-spacing: .26em; text-transform: uppercase; }
.eyebrow::before { content: ''; width: 34px; height: 1px; background: var(--ink); }
.mast h1 { margin: 0; padding-right: 180px; font-size: clamp(2.2rem, 5vw, 3.7rem); font-weight: 600; line-height: 1.36; letter-spacing: .06em; }
.mast h1 em { font-style: normal; color: var(--seal); white-space: nowrap; }
.lede { max-width: 38em; margin: 26px 0 0; padding-right: 180px; color: var(--muted); font-size: 1.02rem; line-height: 2; }
.stamp { position: absolute; top: 60px; right: 6px; display: grid; place-content: center; justify-items: center; gap: 2px; width: 136px; height: 136px; border: 1.5px solid var(--seal); border-radius: 50%; background: var(--paper); color: var(--seal); text-align: center; transform: rotate(-9deg); box-shadow: var(--shade-sm); }
.stamp::before { content: ''; position: absolute; inset: 6px; border: 1px solid var(--seal); border-radius: 50%; }
.stamp small { font-size: .56rem; font-weight: 700; letter-spacing: .2em; white-space: nowrap; }
.stamp b { font: 700 1.36rem/1.25 var(--head); letter-spacing: .12em; padding-left: .12em; }
.meta { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin: 56px 0 0; border-top: var(--bd); border-bottom: var(--bd-thin); }
.meta div { padding: 18px 22px 20px 0; }
.meta div + div { padding-left: 22px; border-left: var(--bd-thin); }
.meta dt { color: var(--muted); font-size: .72rem; font-weight: 500; letter-spacing: .22em; }
.meta dd { margin: 6px 0 0; font-size: .88rem; line-height: 1.7; overflow-wrap: anywhere; }

/* 區塊 */
section { padding: 40px 0 10px; }
.sec-head { display: flex; align-items: baseline; justify-content: space-between; gap: 24px; margin: 0 0 26px; padding-top: 20px; border-top: var(--bd); }
.sec-head h2 { margin: 0; font-size: 1.62rem; line-height: 1.45; letter-spacing: .08em; }
.sec-head p { margin: 0; color: var(--muted); font-size: .82rem; letter-spacing: .04em; text-align: right; }
.card { background: var(--paper); border: var(--bd-thin); border-radius: 3px; box-shadow: var(--shade-sm); }

/* 數字卡 */
.kpis { display: grid; grid-template-columns: 1.5fr repeat(4, minmax(0, 1fr)); gap: 18px; }
.kpi { padding: 22px 22px 20px; border-top: 1px solid var(--ink); }
.kpi .label { color: var(--muted); font-size: .76rem; font-weight: 500; letter-spacing: .2em; }
.kpi .value { margin-top: 6px; font: 600 2.1rem/1.25 var(--head); letter-spacing: .01em; font-variant-numeric: lining-nums tabular-nums; }
.kpi .value small { margin-left: 6px; color: var(--muted); font: 500 .84rem var(--body); letter-spacing: .06em; }
.kpi .note { margin-top: 8px; color: var(--muted); font-size: .78rem; line-height: 1.65; }
.kpi.hero { background: var(--ink) GRAINLIGHT; border-color: var(--ink); color: var(--paper); box-shadow: var(--shade); }
.kpi.hero .label, .kpi.hero .note, .kpi.hero .value small { color: var(--on-ink); }
.kpi.hero .value { font-size: 4.2rem; line-height: 1.1; color: var(--paper); }
.kpi.hero .value small { font-size: 1rem; }
.kpi.alert .value { display: flex; align-items: center; gap: 10px; }

/* 狀態標籤：圖示帶顏色、文字維持墨色，不只靠顏色辨識 */
.chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px 2px 7px; border: var(--bd-thin); border-radius: 2px; background: var(--paper); font-size: .76rem; font-weight: 500; letter-spacing: .08em; line-height: 1.7; white-space: nowrap; color: var(--ink); }
.chip svg, .state svg { width: 15px; height: 15px; flex: none; fill: none; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.ok svg { stroke: var(--good); } .bad svg { stroke: var(--critical); } .skip svg { stroke: var(--neutral); }
.chip.bad { border-color: var(--critical); background: #f6e4dc; }
.state { display: inline-flex; align-items: center; gap: 8px; }
.state svg { width: 24px; height: 24px; stroke-width: 1.8; }

/* 未通過清單 */
.callout { margin: 22px 0 0; padding: 20px 24px; border-left: 3px solid var(--critical); }
.callout h3 { margin: 0 0 8px; font-size: 1.1rem; }
.callout ul { margin: 0; padding-left: 1.2em; font-size: .9rem; }
.callout li + li { margin-top: 8px; }
.callout.fine { border-left-color: var(--good); }

/* 量表列：各組通過情形 */
.meters { padding: 8px 26px; }
.meter { display: grid; grid-template-columns: minmax(0, 15.5em) minmax(80px, 1fr) 6.5em 8.5em; align-items: center; gap: 18px; padding: 13px 0; border-top: var(--bd-thin); text-decoration: none; color: inherit; font-weight: 400; }
.meter:first-child { border-top: 0; }
.meter:hover .name { color: var(--seal); }
.meter .name { font-size: .92rem; font-weight: 500; line-height: 1.5; transition: color .2s; }
.meter .name b { display: inline-block; width: 1.5em; margin-right: .5em; font: 600 1rem/1 var(--head); color: var(--muted); }
.track { position: relative; height: 8px; border-radius: 2px; background: var(--bg-2); overflow: hidden; }
.track i { position: absolute; inset: 0 auto 0 0; border-radius: 2px; background: var(--mist); min-width: 8px; }
.meter .figure { font-size: .9rem; font-weight: 700; font-variant-numeric: tabular-nums; text-align: right; white-space: nowrap; }
.meter .figure small { color: var(--muted); font-weight: 500; }
.meter .verdict { justify-self: end; }

/* 啞鈴圖：效能改版前後 */
.viz { padding: 26px 28px 20px; margin: 0; }
.viz figcaption { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px 24px; margin-bottom: 16px; }
.viz h3 { margin: 0; font-size: 1.15rem; }
.viz .sub { color: var(--muted); font-size: .8rem; }
.legend { display: flex; gap: 18px; margin: 0 0 6px; padding: 0; list-style: none; font-size: .8rem; font-weight: 500; color: var(--ink); }
.legend li { display: flex; align-items: center; gap: 7px; }
.legend i { width: 12px; height: 12px; border-radius: 50%; }
.dumb { display: grid; grid-template-columns: minmax(0, 17em) minmax(0, 1fr); column-gap: 20px; }
.dumb .lab { padding: 10px 0; font-size: .86rem; font-weight: 500; line-height: 1.5; border-top: var(--bd-thin); }
.dumb .lab small { display: block; color: var(--muted); font-size: .74rem; font-weight: 400; }
.dumb .plot { position: relative; border-top: var(--bd-thin); min-height: 46px; }
.dumb .lab.first, .dumb .plot.first { border-top: 0; }
.dumb .grid { position: absolute; top: 0; bottom: 0; width: 1px; background: #e7e1d3; }
.dumb .link { position: absolute; top: 50%; height: 2px; margin-top: -1px; background: #c6bdab; border-radius: 2px; }
.dumb .dot { position: absolute; top: 50%; width: 24px; height: 24px; margin: -12px 0 0 -12px; border: 0; padding: 0; background: none; border-radius: 50%; cursor: default; }
.dumb .dot::after { content: ''; position: absolute; inset: 6px; border-radius: 50%; background: var(--c); box-shadow: 0 0 0 2px var(--paper); transition: transform .15s; }
.dumb .dot:hover::after, .dumb .dot:focus-visible::after { transform: scale(1.25); }
.dumb .val { position: absolute; top: 50%; transform: translateY(-50%); font-size: .78rem; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--ink); white-space: nowrap; }
.dumb .axis { grid-column: 2; position: relative; height: 26px; border-top: 1px solid var(--muted); }
.dumb .axis span { position: absolute; top: 5px; transform: translateX(-50%); color: var(--muted); font-size: .72rem; font-variant-numeric: tabular-nums; }
details.table-view { margin-top: 10px; font-size: .84rem; }
details.table-view table { min-width: 620px; }
details.table-view summary { cursor: pointer; color: var(--muted); font-weight: 500; letter-spacing: .08em; width: fit-content; padding: 4px 0; }
#tip { position: fixed; z-index: 50; pointer-events: none; max-width: 280px; padding: 9px 13px; border-radius: 3px; background: var(--ink); color: var(--bg); font-size: .8rem; line-height: 1.55; box-shadow: var(--shade); opacity: 0; transform: translateY(4px); transition: opacity .15s, transform .15s; }
#tip.on { opacity: 1; transform: none; }
#tip b { display: block; font: 600 1rem/1.5 var(--head); color: var(--paper); }
#tip span { color: var(--on-ink); }

/* 逐項結果 */
.group { margin: 0 0 20px; overflow: hidden; }
.group > summary { display: flex; align-items: center; gap: 16px; padding: 16px 24px; cursor: pointer; list-style: none; }
.group > summary::-webkit-details-marker { display: none; }
.group > summary::after { content: ''; flex: none; width: 8px; height: 8px; margin-left: 6px; border-right: 1px solid var(--ink); border-bottom: 1px solid var(--ink); transform: rotate(45deg) translateY(-3px); transition: transform .25s; }
.group[open] > summary::after { transform: rotate(-135deg) translateY(-2px); }
.group[open] > summary { background: var(--bg-2); border-bottom: var(--bd-thin); }
.group > summary .letter { display: grid; place-items: center; width: 36px; height: 36px; flex: none; border: var(--bd); border-radius: 50%; background: var(--paper); font: 600 1.08rem var(--head); }
.group > summary h3 { flex: 1 1 auto; min-width: 0; margin: 0; font-size: 1.12rem; line-height: 1.45; }
.group > summary .count { flex: none; color: var(--muted); font-size: .8rem; letter-spacing: .06em; white-space: nowrap; }
.group > summary .chip { flex: none; }
.group .note { margin: 0; padding: 14px 24px 14px 76px; color: var(--muted); font-size: .86rem; }
.scroller { overflow-x: auto; border-top: var(--bd-thin); }
table { width: 100%; border-collapse: collapse; font-size: .84rem; line-height: 1.7; }
th { padding: 10px 14px; text-align: left; font-weight: 500; color: var(--muted); font-size: .72rem; letter-spacing: .18em; white-space: nowrap; border-bottom: var(--bd); background: var(--paper); }
td { padding: 12px 14px; vertical-align: top; border-bottom: var(--bd-thin); }
tr:last-child td { border-bottom: 0; }
td.id { font-family: var(--mono); color: var(--muted); white-space: nowrap; }
td.title { font-weight: 700; min-width: 11em; }
td.expected { color: var(--muted); min-width: 16em; }
td.actual { min-width: 18em; overflow-wrap: anywhere; }
tr.bad td { background: #f6e4dc; }
tr.bad td.title { box-shadow: inset 3px 0 0 var(--critical); }
td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }

/* 佐證截圖：像貼在冊頁上的相紙 */
.shots { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 24px; padding: 24px 24px 28px; border-top: var(--bd-thin); background: var(--bg-2); }
.shots figure { margin: 0; }
.shots a { display: block; padding: 6px; border: var(--bd-thin); border-radius: 2px; background: #fff; box-shadow: var(--shade-sm); transition: box-shadow .25s, transform .25s; }
.shots a:hover { transform: translateY(-3px); box-shadow: var(--shade); }
.shots img { display: block; width: 100%; aspect-ratio: 16 / 10; object-fit: cover; object-position: top; }
.shots.tall img { aspect-ratio: 3 / 4; }
.shots figcaption { margin-top: 10px; color: var(--muted); font-size: .78rem; line-height: 1.65; }
.shots figcaption b { color: var(--ink); font-weight: 700; }

/* 結尾 */
.columns { display: grid; grid-template-columns: 1.3fr 1fr; gap: 22px; }
.textcard { min-width: 0; padding: 24px 28px; }
.textcard h3 { margin: 0 0 10px; font-size: 1.12rem; }
.textcard ul { margin: 0; padding-left: 1.2em; font-size: .9rem; }
.textcard li + li { margin-top: 8px; }
pre { margin: 10px 0; padding: 12px 16px; border-radius: 3px; background: var(--ink); color: var(--bg); font: .82rem/1.7 var(--mono); overflow-x: auto; }
code { font-family: var(--mono); font-size: .88em; }
footer { margin-top: 52px; padding: 24px 0 48px; border-top: var(--bd); color: var(--muted); font-size: .8rem; }

@media (max-width: 900px) {
  .wrap { padding: 0 20px; }
  .mast { display: block; margin: 0 0 36px; padding: 40px 0 0; }
  .mast-side { writing-mode: horizontal-tb; margin: 0 0 18px; padding: 0 0 12px; border-right: 0; border-bottom: 1px solid rgba(178, 58, 42, .42); letter-spacing: .3em; }
  .mast h1, .lede { padding-right: 0; }
  .stamp { position: relative; top: auto; right: auto; width: 112px; height: 112px; margin: 26px 0 0; }
  .stamp b { font-size: 1.12rem; }
  .meta { grid-template-columns: 1fr 1fr; margin-top: 32px; }
  .meta div:nth-child(3) { padding-left: 0; border-left: 0; }
  .meta div:nth-child(n+3) { border-top: var(--bd-thin); }
  .kpis { grid-template-columns: 1fr 1fr; }
  .kpi.hero { grid-column: 1 / -1; }
  .meter { grid-template-columns: minmax(0, 1fr) auto; row-gap: 6px; }
  .meter .track { grid-column: 1 / -1; grid-row: 2; }
  .meter .verdict { display: none; }
  .dumb { grid-template-columns: 1fr; }
  .dumb .lab { padding-bottom: 0; }
  .dumb .plot { border-top: 0; }
  .dumb .axis { grid-column: 1; }
  .columns { grid-template-columns: 1fr; }
  .sec-head { flex-direction: column; gap: 4px; }
  .sec-head p { text-align: left; }
  .topbar nav { display: none; }
  .group .note { padding-left: 18px; padding-right: 18px; }
  .group > summary { gap: 10px; padding: 14px 18px; }
  .group > summary .count { display: none; }
  .viz { padding: 20px 18px 14px; }
  .meters { padding: 6px 18px; }
}
@media (prefers-reduced-motion: reduce) { html { scroll-behavior: auto; } * { transition-duration: .01ms !important; } }
@media print {
  body, .topbar { background: #fff; }
  .topbar, #tip { display: none; }
  .card, .stamp, .shots a { box-shadow: none; }
  .card { break-inside: avoid; }
  .group { break-inside: auto; }
  details > * { display: block; }
}
"""

SCRIPT = r"""
(function () {
  var tip = document.getElementById('tip');
  function show(el, x, y) {
    var data = JSON.parse(el.getAttribute('data-tip'));
    tip.textContent = '';
    var value = document.createElement('b');
    value.textContent = data[0];
    var label = document.createElement('span');
    label.textContent = data[1];
    tip.append(value, label);
    var w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, x - w / 2)) + 'px';
    tip.style.top = (y - h - 14 < 8 ? y + 18 : y - h - 14) + 'px';
    tip.classList.add('on');
  }
  function hide() { tip.classList.remove('on'); }
  document.querySelectorAll('[data-tip]').forEach(function (el) {
    el.addEventListener('pointermove', function (e) { show(el, e.clientX, e.clientY); });
    el.addEventListener('pointerleave', hide);
    el.addEventListener('focus', function () { var r = el.getBoundingClientRect(); show(el, r.left + r.width / 2, r.top); });
    el.addEventListener('blur', hide);
  });
})();
"""


def esc(text):
    return html.escape(str(text), quote=True)


def chip(status):
    return f'<span class="chip {STATUS_CLASS[status]}">{ICONS[status]}{esc(status)}</span>'


def data_uri(path):
    path = Path(path)
    if not path.is_file():
        return None
    return 'data:image/webp;base64,' + base64.b64encode(path.read_bytes()).decode()


def tip(value, label):
    return esc(json.dumps([value, label], ensure_ascii=False))


def nice_max(value):
    for step in (.5, 1, 2, 2.5, 5, 10, 20, 25):
        if value <= step * 4:
            return step * 4, step
    return 100, 25


INSET = 44   # 繪圖區左右各留的像素，讓點旁邊的數值標籤不會超出卡片


def dumbbell(perf):
    """perf: [{label, note, before, after, unit}]，before 可為 None。"""
    top, step = nice_max(max([p['after'] for p in perf] + [p['before'] for p in perf if p['before'] is not None] + [1]))
    share = lambda v: min(v, top) / top
    pos = lambda v: f'calc({INSET}px + (100% - {INSET * 2}px) * {share(v):.4f})'
    ticks = [step * i for i in range(int(round(top / step)) + 1)]
    rows = []
    for index, p in enumerate(perf):
        first = ' first' if index == 0 else ''
        grid = ''.join(f'<i class="grid" style="left:{pos(t)}"></i>' for t in ticks)
        marks = ''
        if p['before'] is not None:
            low, high = sorted((p['before'], p['after']))
            marks += f'<i class="link" style="left:{pos(low)};width:calc((100% - {INSET * 2}px) * {share(high) - share(low):.4f})"></i>'
            marks += (f'<button type="button" class="dot" style="left:{pos(p["before"])};--c:var(--series-before)" '
                      f'aria-label="{esc(p["label"])}，改版前 {p["before"]}%" data-tip="{tip(str(p["before"]) + "%", "改版前｜" + p["label"])}"></button>')
        marks += (f'<button type="button" class="dot" style="left:{pos(p["after"])};--c:var(--series-after)" '
                  f'aria-label="{esc(p["label"])}，改版後 {p["after"]}%" data-tip="{tip(str(p["after"]) + "%", "改版後｜" + p["label"])}"></button>')
        # 只在「改版後」那一點旁邊標數字；改版前的數字在提示與表格檢視裡。
        right = p['before'] is None or p['after'] >= p['before']
        side = f'left:calc({pos(p["after"])[5:-1]} + 14px)' if right else f'right:calc(100% - ({pos(p["after"])[5:-1]}) + 14px)'
        marks += f'<span class="val" style="{side}">{p["after"]}%</span>'
        rows.append(f'<div class="lab{first}">{esc(p["label"])}<small>{esc(p["note"])}</small></div><div class="plot{first}">{grid}{marks}</div>')
    axis = ''.join(f'<span style="left:{pos(t)}">{t:g}%</span>' for t in ticks)
    table = ''.join(f'<tr><td>{esc(p["label"])}<br><small style="color:var(--muted)">{esc(p["note"])}</small></td>'
                    f'<td class="num">{"—" if p["before"] is None else str(p["before"]) + "%"}</td><td class="num">{p["after"]}%</td><td>{esc(p["detail"])}</td></tr>' for p in perf)
    return f'''<figure class="viz card">
  <figcaption><h3>慢影格比例：改版前後</h3><span class="sub">影格間隔超過 25 毫秒的比例（60 Hz 下至少掉一格）。愈低愈好；每個數字是多輪量測的中位數。</span></figcaption>
  <ul class="legend"><li><i style="background:var(--series-before)"></i>改版前</li><li><i style="background:var(--series-after)"></i>改版後</li></ul>
  <div class="dumb">{''.join(rows)}<div class="axis">{axis}</div></div>
  <details class="table-view"><summary>表格檢視</summary><div class="scroller" style="border:0"><table><thead><tr><th>情境</th><th>改版前</th><th>改版後</th><th>各輪量測</th></tr></thead><tbody>{table}</tbody></table></div></details>
</figure>'''


def write_html(path, *, results, groups, evidence, meta, limits, perf=None, gallery=None, grain=None, grain_light=None):
    counts = {status: sum(1 for r in results if r['status'] == status) for status in (PASS, FAIL, ERROR, SKIP)}
    bad = [r for r in results if r['status'] in (FAIL, ERROR)]
    total = len(results)
    failed = counts[FAIL] + counts[ERROR]
    css = CSS.replace('GRAINLIGHT', f'url("{grain_light}")' if grain_light else '').replace('GRAIN', f'url("{grain}")' if grain else '')

    if failed:
        lede = f'這次共執行 {total} 項自動化檢查，其中 {failed} 項沒有通過，詳見下方「未通過的項目」。其餘 {counts[PASS]} 項通過' + (f'、{counts[SKIP]} 項略過。' if counts[SKIP] else '。')
    else:
        lede = f'這次共執行 {total} 項自動化檢查，全部通過' + (f'（另有 {counts[SKIP]} 項因環境限制略過）。' if counts[SKIP] else '。') + '以下是各組結果、量測數字與佐證截圖。'

    stamp_word = '待修' if failed else '實測'
    stamp_label = f'{meta["date"]} 實測，{counts[PASS]} / {total} 項通過' + (f'，{failed} 項未通過' if failed else '')

    kpis = [f'<div class="kpi hero card"><div class="label">通過項數</div><div class="value">{counts[PASS]}<small>／ {total} 項</small></div><div class="note">{esc(meta["scope_note"])}</div></div>']
    if failed:
        kpis.append(f'<div class="kpi alert card"><div class="label">未通過</div><div class="value"><span class="state bad">{ICONS[FAIL]}{failed}</span></div><div class="note">失敗 {counts[FAIL]}、執行錯誤 {counts[ERROR]}</div></div>')
    else:
        kpis.append(f'<div class="kpi alert card"><div class="label">未通過</div><div class="value"><span class="state ok">{ICONS[PASS]}0</span></div><div class="note">沒有失敗或執行錯誤</div></div>')
    kpis.append(f'<div class="kpi card"><div class="label">略過</div><div class="value">{counts[SKIP]}</div><div class="note">環境不具備條件時不算失敗</div></div>')
    for label, value, unit, note in meta['facts']:
        kpis.append(f'<div class="kpi card"><div class="label">{esc(label)}</div><div class="value">{esc(value)}<small>{esc(unit)}</small></div><div class="note">{esc(note)}</div></div>')

    if bad:
        callout = '<div class="callout card"><h3>未通過的項目</h3><ul>' + ''.join(
            f'<li><a href="#g-{esc(r["group"])}"><b>{esc(r["id"])}　{esc(r["title"])}</b></a><br>預期：{esc(r["expected"])}<br>實測：{esc(r["actual"])}</li>' for r in bad) + '</ul></div>'
    else:
        callout = ''

    meters = []
    for key, title, _ in groups:
        rows = [r for r in results if r['group'] == key]
        passed = sum(r['status'] == PASS for r in rows)
        wrong = sum(r['status'] in (FAIL, ERROR) for r in rows)
        skipped = sum(r['status'] == SKIP for r in rows)
        share = passed / len(rows) * 100 if rows else 0
        verdict = chip(FAIL if wrong else (PASS if passed else SKIP)) if not wrong else f'<span class="chip bad">{ICONS[FAIL]}{wrong} 項未通過</span>'
        extra = f'，略過 {skipped}' if skipped else ''
        meters.append(f'<a class="meter" href="#g-{esc(key)}" data-tip="{tip(f"{passed} / {len(rows)} 通過", f"{key}. {title}" + (f"｜未通過 {wrong}" if wrong else "") + (f"｜略過 {skipped}" if skipped else ""))}">'
                      f'<span class="name"><b>{esc(key)}</b>{esc(title)}</span><span class="track" role="img" aria-label="{passed} / {len(rows)} 通過{extra}"><i style="width:{share:.1f}%"></i></span>'
                      f'<span class="figure">{passed} <small>／ {len(rows)}</small></span><span class="verdict">{verdict}</span></a>')

    details = []
    for key, title, note in groups:
        rows = [r for r in results if r['group'] == key]
        wrong = sum(r['status'] in (FAIL, ERROR) for r in rows)
        body = ''.join(
            f'<tr class="{STATUS_CLASS[r["status"]]}"><td class="id">{esc(r["id"])}</td><td class="title">{esc(r["title"])}</td><td class="expected">{esc(r["expected"])}</td><td class="actual">{esc(r["actual"])}</td><td>{chip(r["status"])}</td></tr>'
            for r in rows)
        shots = evidence.get(key, [])
        figures = ''.join(f'<figure><a href="shots/{esc(name)}" target="_blank" rel="noopener"><img src="shots/{esc(name)}" alt="{esc(caption)}" loading="lazy"></a><figcaption>{esc(caption)}</figcaption></figure>' for name, caption in shots)
        details.append(
            f'<details class="group card" id="g-{esc(key)}"{" open" if wrong else ""}><summary><span class="letter">{esc(key)}</span><h3>{esc(title)}</h3>'
            f'<span class="count">{len(rows)} 項' + (f'・{len(shots)} 張截圖' if shots else '') + f'</span>{chip(FAIL) if wrong else chip(PASS)}</summary>'
            f'<p class="note">{esc(note)}</p><div class="scroller"><table><thead><tr><th>編號</th><th>項目</th><th>預期</th><th>實測</th><th>結果</th></tr></thead><tbody>{body}</tbody></table></div>'
            + (f'<div class="shots">{figures}</div>' if figures else '') + '</details>')

    gallery_html = ''
    if gallery:
        figures = ''.join(f'<figure><a href="shots/{esc(name)}" target="_blank" rel="noopener"><img src="shots/{esc(name)}" alt="{esc(caption)}" loading="lazy"></a><figcaption><b>{esc(label)}</b>　{esc(caption)}</figcaption></figure>' for name, label, caption in gallery)
        gallery_html = f'''<section id="gallery"><div class="sec-head"><h2>各寬度的版面</h2><p>同一頁在四種寬度下的整頁截圖，點圖看原尺寸</p></div>
<div class="card" style="overflow:hidden"><div class="shots tall" style="border-top:0">{figures}</div></div></section>'''

    perf_html = ''
    if perf:
        perf_html = f'<section id="perf"><div class="sec-head"><h2>流暢度</h2><p>{esc(meta.get("perf_note", ""))}</p></div>{dumbbell(perf)}</section>'

    nav = '<a href="#summary">總覽</a><a href="#groups">各組結果</a>' + ('<a href="#perf">流暢度</a>' if perf else '') + ('<a href="#gallery">版面</a>' if gallery else '') + '<a href="#details">逐項明細</a><a href="#limits">限制</a>'
    limit_items = ''.join(f'<li>{item}</li>' for item in limits)
    meta_cells = ''.join(f'<div><dt>{esc(label)}</dt><dd>{value}</dd></div>' for label, value in meta['cells'])

    page = f'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>測試報告｜金山地瓜地方誌 2026 重製版</title>
<style>{css}</style>
</head>
<body>
<div class="topbar"><div class="wrap"><span class="brand"><i></i>金山地瓜地方誌・測試報告</span><nav aria-label="報告章節">{nav}</nav></div></div>
<main class="wrap">
<header class="mast">
  <p class="mast-side">金山地瓜地方誌・二〇二六重製版</p>
  <div class="mast-main">
    <p class="eyebrow">Test report · {esc(meta["date"])}</p>
    <h1>互動、質感與<em>視覺品質</em><br>測試報告</h1>
    <p class="lede">{esc(lede)}</p>
  </div>
  <div class="stamp" role="img" aria-label="{esc(stamp_label)}"><small>{esc(meta["date"])}</small><b>{esc(stamp_word)}</b><small>{counts[PASS]} / {total}</small></div>
  <dl class="meta">{meta_cells}</dl>
</header>

<section id="summary" style="padding-top:0">
  <div class="kpis">{''.join(kpis)}</div>
  {callout}
</section>

<section id="groups">
  <div class="sec-head"><h2>各組結果</h2><p>每列是一組檢查；量表長度是通過比例，點選可跳到明細</p></div>
  <div class="meters card">{''.join(meters)}</div>
</section>

{perf_html}
{gallery_html}

<section id="details">
  <div class="sec-head"><h2>逐項明細</h2><p>預期與實測並列；實測欄是當次執行讀回的數值</p></div>
  {''.join(details)}
</section>

<section id="limits">
  <div class="sec-head"><h2>這份報告不能證明的事</h2><p>自動化檢查的邊界</p></div>
  <div class="columns">
    <div class="textcard card"><h3>沒有涵蓋的部分</h3><ul>{limit_items}</ul></div>
    <div class="textcard card"><h3>重跑方式</h3><pre>python3 tests/interaction/run_tests.py</pre>
      <p style="font-size:.88rem;margin:0">程式會自行啟動本機伺服器與無頭 Chrome，結束後覆寫本頁、<code>REPORT.md</code> 與 <code>shots/</code>。任何一項未通過時結束代碼為 1。</p>
      <p style="font-size:.88rem;margin:10px 0 0">加上 <code>--headed</code> 會另外開一個看得見的 Chrome 視窗量測流暢度（使用顯示卡，並與改版前的網站對照）；量測期間請不要遮住或操作該視窗。</p></div>
  </div>
</section>
<footer>本頁由 <code>tests/interaction/run_tests.py</code> 產生，數值皆為當次實測結果。純文字版本見同資料夾的 <a href="REPORT.md">REPORT.md</a>。</footer>
</main>
<div id="tip" role="status" aria-live="polite"></div>
<script>{SCRIPT}</script>
</body>
</html>
'''
    Path(path).write_text(page, encoding='utf-8')
