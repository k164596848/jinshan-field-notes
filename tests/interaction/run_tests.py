#!/usr/bin/env python3
"""互動層、質感層與視覺品質的自動化測試。

以無頭 Chrome 載入 2026-remake/，用真實的滑鼠、滾輪、鍵盤與觸控事件操作頁面，逐項斷言，
最後把結果寫成 tests/interaction/report/index.html（設計過的報告頁）與 REPORT.md（純文字版），並附截圖。

    python3 tests/interaction/run_tests.py

需要：Python 3、Chrome 或 Chromium（可用環境變數 CHROME 指定）。裝有 Pillow 時截圖會轉成 JPEG。
建置驗證（A1）另外需要 lxml；沒有時該項標為「略過」。
"""
import datetime
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SITE = REPO / '2026-remake'
REPORT = HERE / 'report'
SHOTS = REPORT / 'shots'
sys.path.insert(0, str(HERE))
from cdp import Browser, chrome_version, free_port  # noqa: E402
import report_html  # noqa: E402

PASS, FAIL, ERROR, SKIP = '通過', '失敗', '錯誤', '略過'
results = []      # {group, id, title, expected, actual, status}
evidence = {}     # group -> [(file, caption)]
groups = []       # (key, title, note)
gallery = []      # 各寬度整頁截圖 (file, label, caption)
perf_rows = []    # 效能對照，供報告頁畫圖
facts = {}        # 報告頁數字卡用的量測值


def record(group, case_id, title, expected, actual, ok):
    status = ok if ok in (PASS, FAIL, ERROR, SKIP) else (PASS if ok else FAIL)
    results.append(dict(group=group, id=case_id, title=title, expected=expected, actual=str(actual), status=status))
    print(f'  [{status}] {case_id} {title} — {actual}')


def keep(group, browser, name, caption):
    evidence.setdefault(group, []).append((browser.shot(name), caption))


def run_group(key, title, note, func, *args):
    groups.append((key, title, note))
    print(f'\n{key}. {title}')
    try:
        func(key, *args)
    except Exception as error:  # 一組壞掉不影響其他組，並如實記錄
        import traceback
        here = [f for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__]
        where = f'（run_tests.py 第 {here[-1].lineno} 行）' if here else ''
        record(key, f'{key}-中斷', '本組測試未能跑完', '全部案例執行完畢', f'{type(error).__name__}: {error}{where}', ERROR)


def near(a, b, tolerance=.02):
    return abs(a - b) <= tolerance


# ---------- 共用的頁面內查詢 ----------
# 讀瀏覽器實際算出來的樣式（不管它是由 CSS 捲動時間軸還是由腳本驅動），所以兩條路徑都驗得到。
HERO = """(()=>{const cs=s=>getComputedStyle(document.querySelector(s));const ty=v=>{const p=(v||'').split(' ');return p.length>1?Math.round(parseFloat(p[1])*10)/10||0:0};return {
  opacity:+cs('.hero-text').opacity, lift:ty(cs('.hero-text').translate), sink:ty(cs('.hero-art').translate),
  scale:parseFloat(cs('.art-frame img').scale)||1, rotate:Math.round(parseFloat(cs('.harvest-stamp').rotate)||0),
  inline:document.querySelector('.hero').style.getPropertyValue('--hero-p')}})()"""
DRIFT = """(()=>{const v=getComputedStyle(document.querySelector(%s)).translate.split(' ');return v.length>1?(Math.round(parseFloat(v[1])*10)/10||0):0})()"""
SCRUB = """(()=>{const t=document.querySelector('.intro-section .section-title');const c=[...t.querySelectorAll('.scrub-char')];return {
  scrub:+t.style.getPropertyValue('--scrub'), first:+getComputedStyle(c[0]).opacity, last:+getComputedStyle(c[c.length-1]).opacity, chars:c.length}})()"""
ROUTE = """(()=>{const q=s=>[...document.querySelectorAll(s)];const pressed=document.querySelector('.route-choice[aria-pressed="true"]');
  const t=document.querySelector('.route-thumb').getBoundingClientRect();const p=pressed.getBoundingClientRect();
  const picker=document.querySelector('.mascot-picker');return {
  route:pressed.dataset.route, mascots:q('.mascot-pick').filter(b=>b.getAttribute('aria-pressed')==='true').map(b=>b.dataset.route).join(',')||'none',
  visible:q('.cards .card').filter(c=>!c.hidden).length, status:document.querySelector('.chapter-status').textContent,
  thumbOff:Math.round(Math.max(Math.abs(t.left-p.left),Math.abs(t.top-p.top),Math.abs(t.width-p.width),Math.abs(t.height-p.height))*10)/10,
  choice:!!picker&&picker.classList.contains('has-choice')}})()"""
LIGHTBOX = """(()=>{const box=document.querySelector('.lightbox');return {cls:box.className, vis:getComputedStyle(box).visibility,
  aria:box.getAttribute('aria-hidden'), transform:getComputedStyle(box.querySelector('img')).transform, focus:document.activeElement.className,
  overflow:document.body.style.overflow, hiddenThumbs:[...document.querySelectorAll('.prose a.zoom img')].filter(i=>i.style.visibility).length,
  count:box.querySelector('.lightbox-count').textContent}})()"""
# 每一格取樣燈箱照片的縮放比例、縮圖是否被藏起來、燈箱出現過哪些狀態類別。
ZOOM_PROBE = """window.__z={min:1,hid:false,cls:{}};if(!window.__zr){window.__zr=true;(function f(){
  const img=document.querySelector('.lightbox img');const t=getComputedStyle(img).transform;const m=t&&t.match(/^matrix\\(([^,]+)/);
  if(m)__z.min=Math.min(__z.min,parseFloat(m[1]));
  if([...document.querySelectorAll('.prose a.zoom img')].some(i=>i.style.visibility==='hidden'))__z.hid=true;
  document.querySelector('.lightbox').classList.forEach(c=>__z.cls[c]=1);requestAnimationFrame(f)})()}"""
ZOOM_READ = "({min:Math.round(__z.min*1000)/1000,hid:__z.hid,cls:Object.keys(__z.cls).join(' ')})"


def glide(browser, distance, speed=450):
    """像手指或滾輪那樣連續捲動（不是瞬間跳過去），用來觸發只在慢慢閱讀時才播放的進場動畫。

    合成手勢要靠瀏覽器持續出格才會前進；頁面閒置（沒有動畫在跑）時無頭 Chrome 偶爾不出格，手勢就永遠等不到結束。
    捲動期間在頁面裡跑一個空的 requestAnimationFrame 迴圈讓影格持續產生，不影響頁面行為。"""
    browser.js("window.__glide=true;(function tick(){if(window.__glide)requestAnimationFrame(tick)})()")
    try:
        browser.cmd('Input.synthesizeScrollGesture', x=700, y=450, yDistance=-distance, speed=speed)
    finally:
        browser.js('window.__glide=false')


RING = """(()=>{const half=n=>parseFloat(getComputedStyle(document.querySelector('.to-top-ring span:'+n),'::before').rotate)||0;
  return {first:Math.round(half('first-child')),second:Math.round(half('last-child')),show:document.querySelector('.to-top').classList.contains('show')}})()"""


def thumb_point(browser, index):
    return browser.js('(()=>{const r=document.querySelectorAll(".prose a.zoom")[%d].getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()' % index)


def closed_clean(state):
    return state['cls'] == 'lightbox' and state['vis'] == 'hidden' and state['overflow'] == '' and state['hiddenThumbs'] == 0 and state['aria'] == 'true'


# ---------- A. 建置與全站健檢 ----------
def group_build(g, base):
    env = dict(os.environ)
    run = subprocess.run([sys.executable, 'src/verify_build.py'], cwd=REPO, capture_output=True, text=True, env=env)
    output = (run.stdout + run.stderr).strip().splitlines()
    if run.returncode == 0:
        record(g, 'A1', '部署資料夾與乾淨重建一致（verify_build.py）', '5 項比對全部通過', f'{len(output)} 項通過：' + '；'.join(output), True)
    elif any("No module named 'lxml'" in line for line in output):
        record(g, 'A1', '部署資料夾與乾淨重建一致（verify_build.py）', '5 項比對全部通過', '此環境沒有 lxml，無法執行建置驗證', SKIP)
    else:
        record(g, 'A1', '部署資料夾與乾淨重建一致（verify_build.py）', '5 項比對全部通過', ' / '.join(output[-3:]), False)

    pages = ['index.html'] + sorted(str(p.relative_to(SITE)) for p in SITE.glob('*/[0-9].html'))
    for case_id, label, width, height, mobile in (('A2', '桌機 1440×900', 1440, 900, False), ('A3', '平板 768×1024（觸控）', 768, 1024, True), ('A4', '手機 390×844（觸控）', 390, 844, True)):
        browser = Browser(str(SHOTS), width=width, height=height, mobile=mobile)
        problems = []
        try:
            for page in pages:
                browser.goto(base + page, wait=.5)
                height_px = browser.js('document.documentElement.scrollHeight')
                browser.scroll(height_px * .45, wait=.25)
                browser.scroll(height_px, wait=.35)
                errors = browser.errors()
                overflow = browser.js('document.documentElement.scrollWidth - innerWidth')
                if errors:
                    problems.append(f'{page}: {errors[0][:90]}')
                if overflow > 1:
                    problems.append(f'{page}: 橫向溢出 {overflow}px')
        finally:
            browser.close()
        record(g, case_id, f'全部 {len(pages)} 頁載入並捲到底：{label}', '沒有腳本錯誤、資源載入失敗或橫向溢出',
               f'{len(pages)} 頁皆無錯誤、無橫向溢出' if not problems else f'{len(problems)} 個問題：' + '；'.join(problems[:4]), not problems)


# ---------- B. 首頁：捲動連動 ----------
def group_scroll(g, b, base):
    b.goto(base + 'index.html', wait=2.2)
    hidden_before = b.js("[...document.querySelectorAll('.reveal')].filter(e=>getComputedStyle(e).opacity==='0').length")
    mascot_before = b.js("(()=>{const e=document.querySelector('.mascot-section');return e.classList.contains('reveal')&&getComputedStyle(e).opacity==='0'})()")

    top = b.js(HERO)
    b.scroll(380, wait=.6)
    mid = b.js(HERO)
    keep(g, b, 'b1-hero-scrolled', 'B1　主視覺捲到一半：左側文字淡出上移，插畫放大，印章轉動')
    describe_hero = lambda h: f'文字不透明度 {h["opacity"]:.2f}／上移 {-h["lift"]:g}px、插畫下移 {h["sink"]:g}px／縮放 {h["scale"]:.3f}、印章 {h["rotate"]}°'
    record(g, 'B1', '主視覺隨捲動變化', '頁首時文字不透明、插畫原尺寸、印章 0°；捲 380px（約一半）後文字變淡並上移、插畫放大並下移、印章轉約 40°；不必每一格寫入樣式',
           f'頁首：{describe_hero(top)}；捲動後：{describe_hero(mid)}；行內 --hero-p=「{mid["inline"]}」',
           top['opacity'] == 1 and top['lift'] == 0 and top['sink'] == 0 and near(top['scale'], 1, .001) and top['rotate'] == 0
           and .2 < mid['opacity'] < .6 and -40 < mid['lift'] < -15 and 10 < mid['sink'] < 30 and 1.05 < mid['scale'] < 1.09 and 30 < mid['rotate'] < 50 and mid['inline'] == '')
    b.scroll(0, wait=.6)
    back = b.js(HERO)
    record(g, 'B2', '主視覺可逆', '捲回頁首後回到初始狀態', describe_hero(back),
           back['opacity'] == 1 and back['lift'] == 0 and back['sink'] == 0 and near(back['scale'], 1, .001) and back['rotate'] == 0)

    before = b.js(SCRUB)
    b.scroll_to('.intro-section .section-title', offset=600, wait=.9)
    half = b.js(SCRUB)
    keep(g, b, 'b3-scrub-mid', 'B3　標語逐字點亮到一半：前半已是實色，後半仍淡')
    b.scroll_to('.intro-section .section-title', offset=250, wait=.9)
    done = b.js(SCRUB)
    b.scroll(0, wait=.9)
    again = b.js(SCRUB)
    record(g, 'B3', '標語逐字點亮', f'未到時全部淡（0.18）；中途第一個字實、最後一個字淡；捲過後全部實；往回捲會退回',
           f'{before["chars"]} 個字｜未到：首 {before["first"]:.2f}／尾 {before["last"]:.2f}｜中途：首 {half["first"]:.2f}／尾 {half["last"]:.2f}｜捲過：首 {done["first"]:.2f}／尾 {done["last"]:.2f}｜退回：尾 {again["last"]:.2f}',
           near(before['first'], .18) and near(before['last'], .18) and half['first'] == 1 and half['last'] < .3
           and done['first'] == 1 and done['last'] == 1 and near(again['last'], .18))

    b.js("window.__rib={max:1,now:1};(function f(){const a=document.querySelector('.ribbon-track').getAnimations()[0];if(a){__rib.max=Math.max(__rib.max,a.playbackRate);__rib.now=a.playbackRate}requestAnimationFrame(f)})()")
    for _ in range(12):
        b.wheel(240)
        time.sleep(.03)
    time.sleep(.3)
    fastest = b.js('__rib.max')
    time.sleep(4.5)
    settled = b.js('__rib.now')
    record(g, 'B4', '標語帶隨捲動加速', '用滾輪連續捲動時播放速率大於 1.5 倍；停下後回到 1 倍', f'最高 {fastest:.2f} 倍；停下 4.5 秒後 {settled:.2f} 倍',
           fastest > 1.5 and near(settled, 1, .01))

    b.scroll(0, wait=.5)
    at_top = b.js(RING)
    height = b.js('document.documentElement.scrollHeight - innerHeight')
    b.scroll(height * .25, wait=.6)
    quarter = b.js(RING)
    b.scroll(height * .75, wait=.6)
    three = b.js(RING)
    b.scroll(height, wait=.7)
    at_end = b.js(RING)
    writes = b.js("document.querySelector('.to-top').getAttribute('style')||''")
    describe_ring = lambda r: f'{r["first"]}°＋{r["second"]}°'
    record(g, 'B5', '回到頁首按鈕的進度環', '兩個半圓依整頁進度旋轉：頁首 0°＋0°、四分之一 90°＋0°、四分之三 180°＋90°、頁尾 180°＋180°；頁首時按鈕隱藏、頁尾出現；不必每一格寫入樣式',
           f'頁首 {describe_ring(at_top)}（顯示={at_top["show"]}）；25% {describe_ring(quarter)}；75% {describe_ring(three)}；頁尾 {describe_ring(at_end)}（顯示={at_end["show"]}）；按鈕的行內樣式=「{writes}」',
           (at_top['first'], at_top['second']) == (0, 0) and not at_top['show'] and abs(quarter['first'] - 90) <= 2 and quarter['second'] == 0
           and three['first'] == 180 and abs(three['second'] - 90) <= 2 and (at_end['first'], at_end['second']) == (180, 180) and at_end['show'] and '--page-p' not in writes)

    b.goto(base + 'index.html', wait=1.5)
    b.js("window.__seen={};new MutationObserver(()=>{document.querySelectorAll('.reveal.is-visible').forEach(e=>{__seen[(e.className.split(' ')[0]||e.tagName)]=getComputedStyle(e).animationName})}).observe(document.body,{subtree:true,attributes:true,attributeFilter:['class']})")
    glide(b, 1400)    # 新版主視覺與導言較高，故事卡（上浮淡入）在 1934px 處，要捲到 1400px 才會進入畫面
    time.sleep(1.6)
    played = b.js('__seen')
    left = b.js("[...document.querySelectorAll('.intro-section > *, .stories-section .section-head')].filter(e=>e.classList.contains('reveal')).length")
    record(g, 'B6', '捲動顯示：慢慢閱讀時播放進場', '第一屏以外的區塊先隱藏；以閱讀速度捲到時，文字小區塊播放「由模糊對焦」（reveal-focus）、卡片類播放上浮淡入（reveal-in），播完後移除標記',
           f'載入時 {hidden_before} 個區塊待顯示，吉祥物區塊隱藏={mascot_before}；捲動 1400px 期間播放：{played}；播完後仍有標記的區塊 {left} 個',
           hidden_before > 5 and mascot_before and 'reveal-focus' in played.values() and 'reveal-in' in played.values() and left == 0)

    b.goto(base + 'index.html', wait=1.5)
    b.js("window.__ran=0;document.addEventListener('animationstart',e=>{if(/^reveal-/.test(e.animationName))__ran++})")
    b.scroll_to('.mascot-section', offset=520, wait=.9)
    jumped = b.js("(()=>{const e=document.querySelector('.mascot-section');return {cls:e.classList.contains('reveal'),opacity:getComputedStyle(e).opacity,ran:__ran,cards:[...document.querySelectorAll('.cards .card')].filter(c=>getComputedStyle(c).opacity!=='1').length}})()")
    record(g, 'B8', '捲動顯示：快速跳過去時直接顯示', '一次跳 3000px 以上（甩動、按 End、點頁內連結）時不播進場動畫，目的地與沿途的區塊都已經是顯示狀態',
           f'吉祥物區塊仍有標記={jumped["cls"]}、不透明度={jumped["opacity"]}；期間播放的進場動畫 {jumped["ran"]} 個；仍未顯示的章節卡 {jumped["cards"]} 張',
           not jumped['cls'] and jumped['opacity'] == '1' and jumped['ran'] == 0 and jumped['cards'] == 0)
    b.scroll_to('.mascot-section', offset=520, wait=.3)

    story_sel, mascot_sel = json.dumps('.story-image img'), json.dumps('.mascot-section img')
    b.scroll_to('.story-image', offset=640, wait=.5)
    story_low = b.js(DRIFT % story_sel)
    b.scroll_to('.story-image', offset=80, wait=.5)
    story_high = b.js(DRIFT % story_sel)
    b.scroll_to('.mascot-section img', offset=640, wait=.5)
    mascot_low = b.js(DRIFT % mascot_sel)
    b.scroll_to('.mascot-section img', offset=120, wait=.5)
    mascot_high = b.js(DRIFT % mascot_sel)
    record(g, 'B7', '視差位置', '故事圖在畫面下方時偏上、往上捲後偏下（±12px 以內）；吉祥物方向相反（±14px 以內），兩者移動幅度都很小',
           f'故事圖：在畫面下方 {story_low:g}px → 接近頂端 {story_high:g}px；吉祥物：在畫面下方 {mascot_low:g}px → 接近頂端 {mascot_high:g}px',
           -12 <= story_low < story_high <= 12 and story_high - story_low > 4 and -14 <= mascot_high < mascot_low <= 14 and mascot_low - mascot_high > 4)


# ---------- C. 首頁：滑鼠互動 ----------
def group_pointer(g, b, base):
    b.goto(base + 'index.html', wait=2.2)
    pill = """(()=>{const pill=document.querySelector('.nav-pill');const p=pill.getBoundingClientRect();const a=document.querySelector(%s).getBoundingClientRect();
      return {on:pill.classList.contains('is-on'),dx:Math.round(Math.abs(p.left-a.left)*10)/10,dw:Math.round(Math.abs(p.width-a.width)*10)/10,opacity:+getComputedStyle(pill).opacity}})()"""
    third, sixth = '.top-nav li:nth-child(3) a', '.top-nav li:nth-child(6) a'
    x, y, w, h = b.center(third)
    b.move(x, y, start=(x - 200, y + 120))
    time.sleep(1.0)
    first = b.js(pill % json.dumps(third))
    x2, y2, w2, h2 = b.center(sixth)
    b.move(x2, y2, start=(x, y))
    time.sleep(1.2)
    second = b.js(pill % json.dumps(sixth))
    keep(g, b, 'c1-nav-pill', 'C1　主選單：朱紅底線滑到滑鼠所在的項目')
    record(g, 'C1', '主選單滑動底線', '滑鼠移到項目上時底線出現並對齊該項目；移到另一項時滑過去對齊',
           f'第 3 項：顯示={first["on"]}、位置差 {first["dx"]}px、寬度差 {first["dw"]}px；第 6 項：顯示={second["on"]}、位置差 {second["dx"]}px、寬度差 {second["dw"]}px',
           first['on'] and first['dx'] < 1.5 and first['dw'] < 1.5 and first['opacity'] == 1 and second['on'] and second['dx'] < 1.5 and second['dw'] < 1.5)
    lx, ly, _, _ = b.center('.top-nav .legacy a')
    b.move(lx, ly, start=(x2, y2))
    time.sleep(.5)
    on_legacy = b.js("document.querySelector('.nav-pill').classList.contains('is-on')")
    b.move(700, 500, start=(lx, ly))
    time.sleep(.5)
    on_leave = b.js("document.querySelector('.nav-pill').classList.contains('is-on')")
    b.cmd('Emulation.setDeviceMetricsOverride', width=1200, height=900, deviceScaleFactor=1, mobile=False)
    time.sleep(.5)
    narrow = b.js("getComputedStyle(document.querySelector('.nav-pill')).display")
    b.cmd('Emulation.setDeviceMetricsOverride', width=1440, height=900, deviceScaleFactor=1, mobile=False)
    time.sleep(.5)
    record(g, 'C2', '底線的邊界情況', '移到「2015 原版」按鈕或離開選單時消失；選單收合的寬度（1200px）不顯示',
           f'在「2015 原版」上顯示={on_legacy}；離開後顯示={on_leave}；1200px 寬時 display={narrow}', not on_legacy and not on_leave and narrow == 'none')

    b.scroll(0, wait=.8)
    ax, ay, aw, ah = b.center('.art-frame')
    ax, ay = round(ax + aw * .3), round(ay - ah * .25)   # 圖框中心偏右上：傾斜量以圖框中心為零點，所以不能指在正中央
    b.move(ax, ay, start=(700, 520))
    time.sleep(.8)
    tilted = b.js("(()=>{const e=document.querySelector('.hero-art');return {tx:+e.style.getPropertyValue('--tx'),ty:+e.style.getPropertyValue('--ty'),t:getComputedStyle(document.querySelector('.art-frame')).transform.slice(0,8)}})()")
    b.move(700, 40, start=(ax, ay))
    time.sleep(1.4)
    rested = b.js("(()=>{const e=document.querySelector('.hero-art');return {tx:+e.style.getPropertyValue('--tx'),ty:+e.style.getPropertyValue('--ty')}})()")
    record(g, 'C3', '主視覺圖框跟著滑鼠傾斜', '滑鼠在主視覺區移動時海報圖框產生立體傾斜；離開後回正',
           f'移動時 tx={tilted["tx"]}、ty={tilted["ty"]}、transform={tilted["t"]}…；離開後 tx={rested["tx"]}、ty={rested["ty"]}',
           abs(tilted['tx']) > .05 and abs(tilted['ty']) > .05 and tilted['t'] == 'matrix3d' and rested['tx'] == 0 and rested['ty'] == 0)

    b.scroll_to('.cards', offset=140, wait=2.4)
    card = '.cards .card:nth-child(2)'
    cx, cy, cw, ch = b.center(card)
    b.move(cx + cw * .3, cy - ch * .3, start=(cx - 260, cy + 120), steps=12)
    time.sleep(.9)
    read = "(()=>{const e=document.querySelector(%s);const s=n=>+e.style.getPropertyValue(n);return {t:getComputedStyle(e).transform.slice(0,8),lift:s('--lift'),tx:s('--tx'),ty:s('--ty'),gx:e.style.getPropertyValue('--gx'),lit:e.classList.contains('is-lit'),glow:e.classList.contains('is-lit')?getComputedStyle(e,e.classList.contains('card')?'::after':'::before').opacity:'0'}})()"
    on_card = b.js(read % json.dumps(card))
    keep(g, b, 'c4-card-tilt', 'C4　章節卡（02）跟著游標傾斜並浮起，右上有高光')
    b.move(700, 40, start=(cx, cy))
    time.sleep(1.4)
    off_card = b.js(read % json.dumps(card))
    record(g, 'C4', '章節卡景深傾斜', '游標在卡片右上時卡片立體傾斜並浮起、高光跟到游標位置；離開後回正',
           f'游標在卡上：transform={on_card["t"]}…、浮起 {on_card["lift"]}、tx={on_card["tx"]}、ty={on_card["ty"]}、高光位置 x={on_card["gx"]}（卡寬 {cw:.0f}px）、高光不透明度 {on_card["glow"]}；離開後：浮起 {off_card["lift"]}、tx={off_card["tx"]}、高光不透明度 {off_card["glow"]}',
           on_card['t'] == 'matrix3d' and on_card['lift'] > .9 and on_card['tx'] > .3 and on_card['ty'] < -.3 and .6 * cw < float(on_card['gx'][:-2]) <= cw and float(on_card['glow']) > .9
           and off_card['lift'] == 0 and off_card['tx'] == 0 and float(off_card['glow']) == 0)

    b.scroll_to('.story-image', offset=220, wait=1.6)
    sx, sy, sw, sh = b.center('.story-image')
    b.move(sx - sw * .25, sy + sh * .2, start=(sx, sy + 320), steps=10)
    time.sleep(.9)
    story = b.js(read % json.dumps('.story-image'))
    record(g, 'C5', '故事圖景深傾斜', '游標在圖上時圖片傾斜並浮起', f'transform={story["t"]}…、浮起 {story["lift"]}、tx={story["tx"]}',
           story['t'] == 'matrix3d' and story['lift'] > .9 and story['tx'] < -.2)


# ---------- D. 首頁：選路線、搜尋與鍵盤 ----------
def group_route(g, b, base):
    b.goto(base + 'index.html', wait=2.0)
    b.scroll_to('.route-intro', offset=140, wait=1.8)
    start = b.js(ROUTE)
    image_hidden = b.js("document.querySelector('.route-intro img').hidden")
    record(g, 'D1', '初始狀態', '顯示全部 8 章；三位夥伴成為按鈕（原圖隱藏）；選中底色對齊「全部章節」',
           f'路線={start["route"]}、顯示 {start["visible"]} 章、夥伴選中={start["mascots"]}、原圖隱藏={image_hidden}、底色偏移 {start["thumbOff"]}px',
           start['route'] == 'all' and start['visible'] == 8 and start['mascots'] == 'none' and image_hidden and start['thumbOff'] < 1.5)

    lx, ly, lw, lh = b.center('.mascot-pick[data-route="land"]')
    b.move(lx, ly, start=(lx - 120, ly + 260))
    time.sleep(1.0)
    hover = b.js("(()=>{const b=document.querySelector('.mascot-pick[data-route=\"land\"]');return {t:getComputedStyle(b.querySelector('.mascot-art')).transform,tag:+getComputedStyle(b.querySelector('.mascot-tag')).opacity}})()")
    keep(g, b, 'd2-mascot-hover', 'D2　滑鼠移到紫藷：跳起並出現「跟紫藷走田野」標籤')
    lifted = hover['t'].startswith('matrix(') and float(hover['t'].rstrip(')').split(',')[-1]) < -5
    record(g, 'D2', '滑鼠移到夥伴上', '該夥伴向上跳起並顯示路線標籤', f'transform={hover["t"]}、標籤不透明度 {hover["tag"]}', lifted and hover['tag'] == 1)

    tx, ty, _, _ = b.center('.mascot-pick[data-route="table"]')
    b.click(tx, ty)
    b.move(700, 60)
    time.sleep(1.4)
    picked = b.js(ROUTE)
    keep(g, b, 'd3-mascot-picked', 'D3　點了橘藷：橘藷被選中、其餘變淡，墨色底滑到「跟橘藷上餐桌」，卡片篩成 2 張')
    record(g, 'D3', '點夥伴選路線', '點橘藷後路線變成「餐桌」；路線按鈕與夥伴同步；只剩 2 章；底色滑到新位置對齊',
           f'路線={picked["route"]}、夥伴選中={picked["mascots"]}、顯示 {picked["visible"]} 章、「{picked["status"]}」、底色偏移 {picked["thumbOff"]}px、其餘變淡={picked["choice"]}',
           picked['route'] == 'table' and picked['mascots'] == 'table' and picked['visible'] == 2 and picked['status'] == '顯示 2 / 8 個章節' and picked['thumbOff'] < 1.5 and picked['choice'])
    b.click(tx, ty)
    b.move(700, 60)
    time.sleep(1.2)
    toggled = b.js(ROUTE)
    record(g, 'D4', '再點一次取消', '回到全部 8 章，沒有夥伴被選中', f'路線={toggled["route"]}、顯示 {toggled["visible"]} 章、夥伴選中={toggled["mascots"]}、底色偏移 {toggled["thumbOff"]}px',
           toggled['route'] == 'all' and toggled['visible'] == 8 and toggled['mascots'] == 'none' and toggled['thumbOff'] < 1.5 and not toggled['choice'])

    px, py, _, _ = b.center('.route-choice[data-route="people"]')
    b.click(px, py)
    b.move(700, 60)
    time.sleep(1.2)
    by_button = b.js(ROUTE)
    record(g, 'D5', '原本的路線按鈕仍可用並反向同步', '點「跟黃藷做筆記」按鈕後，黃藷夥伴顯示為選中，剩 3 章', f'路線={by_button["route"]}、夥伴選中={by_button["mascots"]}、顯示 {by_button["visible"]} 章',
           by_button['route'] == 'people' and by_button['mascots'] == 'people' and by_button['visible'] == 3)

    b.js("document.querySelector('.mascot-pick[data-route=\"land\"]').focus()")
    b.key('Enter', text='\r')
    time.sleep(1.0)
    by_enter = b.js(ROUTE)
    b.key(' ', code='Space', text=' ')
    time.sleep(1.0)
    by_space = b.js(ROUTE)
    record(g, 'D6', '鍵盤操作夥伴按鈕', '焦點在紫藷時按 Enter 選「田野」（3 章）；再按空白鍵取消（8 章）',
           f'Enter 後：路線={by_enter["route"]}、{by_enter["visible"]} 章；空白鍵後：路線={by_space["route"]}、{by_space["visible"]} 章',
           by_enter['route'] == 'land' and by_enter['visible'] == 3 and by_space['route'] == 'all' and by_space['visible'] == 8)

    field = "(()=>{const a=document.activeElement;return {id:a.tagName==='BODY'?'BODY':(a.id||a.tagName),value:a.value===undefined?null:a.value}})()"
    b.js('document.activeElement.blur()')
    hint = b.js("(()=>{const k=document.querySelector('.search-key');return k?+getComputedStyle(k).opacity:-1})()")
    b.key('/', code='Slash', text='/')
    time.sleep(1.0)
    focused = b.js(field)
    b.type('料理')
    time.sleep(.5)
    searched = b.js(ROUTE)
    b.key('Escape')
    time.sleep(.4)
    cleared = b.js(field)
    cleared_cards = b.js(ROUTE)['visible']
    b.key('Escape')
    time.sleep(.3)
    blurred = b.js(field)
    record(g, 'D7', '按「/」跳到搜尋，Esc 清空再離開', '提示鍵可見；按「/」後焦點在搜尋欄且沒有打進「/」；輸入「料理」會篩選；Esc 先清空（回到 8 章）、再按一次離開欄位',
           f'提示鍵不透明度 {hint}；按「/」後焦點={focused["id"]}、內容=「{focused["value"]}」；搜尋「料理」剩 {searched["visible"]} 章（{searched["status"]}）；第一次 Esc 內容=「{cleared["value"]}」、{cleared_cards} 章、焦點={cleared["id"]}；第二次 Esc 焦點={blurred["id"]}',
           hint == 1 and focused['id'] == 'chapter-query' and focused['value'] == '' and 0 < searched['visible'] < 8 and f'顯示 {searched["visible"]} /' in searched['status']
           and cleared['value'] == '' and cleared['id'] == 'chapter-query' and cleared_cards == 8 and blurred['id'] == 'BODY')

    b.js("document.querySelector('#chapter-query').focus()")
    b.key('/', code='Slash', text='/')
    time.sleep(.3)
    typed = b.js(field)
    b.key('Escape')
    b.type('zzzz')
    time.sleep(.5)
    none = b.js("({visible:[...document.querySelectorAll('.cards .card')].filter(c=>!c.hidden).length,empty:!document.querySelector('.chapter-empty').hidden})")
    b.key('Escape')
    b.key('Escape')
    record(g, 'D8', '搜尋欄內打字不被攔截；查無結果的提示', '在搜尋欄裡按「/」會打出「/」；搜尋「zzzz」時 0 章並顯示提示文字',
           f'欄內按「/」後內容=「{typed["value"]}」；「zzzz」：{none["visible"]} 章、提示顯示={none["empty"]}', typed['value'] == '/' and none['visible'] == 0 and none['empty'])


# ---------- E. 照片燈箱 ----------
def group_lightbox(g, b, base):
    b.goto(base + 'yam/2.html', wait=2.5)
    b.scroll_to('.prose a.zoom', offset=300, wait=1.6)
    total = b.js("document.querySelectorAll('.prose a.zoom').length")
    b.js(ZOOM_PROBE)
    b.click(*thumb_point(b, 1))
    time.sleep(1.2)
    probe, state = b.js(ZOOM_READ), b.js(LIGHTBOX)
    record(g, 'E1', '開啟：照片從縮圖放大', '動畫期間照片由小於 1 的比例放大、原縮圖暫時隱藏；結束後照片定位、縮圖恢復、焦點在關閉鈕、頁面鎖定捲動',
           f'最小比例 {probe["min"]}、縮圖曾隱藏={probe["hid"]}；結束：類別「{state["cls"]}」、transform={state["transform"]}、aria-hidden={state["aria"]}、焦點={state["focus"]}、body overflow={state["overflow"]}、仍隱藏的縮圖 {state["hiddenThumbs"]}、「{state["count"]}」',
           probe['min'] < .95 and probe['hid'] and state['cls'] == 'lightbox is-zooming open' and state['transform'] == 'none' and state['aria'] == 'false'
           and state['focus'] == 'lightbox-close' and state['overflow'] == 'hidden' and state['hiddenThumbs'] == 0 and state['count'] == f'2 / {total}')

    counts = []
    for key in ('ArrowRight', 'ArrowLeft', 'ArrowLeft', 'ArrowLeft'):
        b.key(key)
        time.sleep(.55)
        counts.append(b.js(LIGHTBOX)['count'])
    record(g, 'E2', '方向鍵翻頁與循環', f'→ 到第 3 張，← 兩次到第 1 張，再 ← 循環到第 {total} 張', ' → '.join(counts),
           counts == [f'3 / {total}', f'2 / {total}', f'1 / {total}', f'{total} / {total}'])

    b.js(ZOOM_PROBE)
    b.key('Escape')
    time.sleep(1.1)
    probe, state = b.js(ZOOM_READ), b.js(LIGHTBOX)
    record(g, 'E3', '關閉時縮圖不在畫面上', f'第 {total} 張的縮圖在頁面很下方，應退回淡出、不做飛回動畫，並完整還原狀態',
           f'最小比例 {probe["min"]}；類別「{state["cls"]}」、visibility={state["vis"]}、body overflow=「{state["overflow"]}」、仍隱藏的縮圖 {state["hiddenThumbs"]}、焦點={state["focus"]}',
           probe['min'] == 1 and closed_clean(state) and state['focus'] == 'zoom')

    b.click(*thumb_point(b, 1))
    time.sleep(1.1)
    b.js(ZOOM_PROBE)
    b.key('Escape')
    time.sleep(1.1)
    probe, state = b.js(ZOOM_READ), b.js(LIGHTBOX)
    record(g, 'E4', '關閉：照片收回縮圖', '按 Esc 後照片縮小飛回縮圖位置、背景淡出；結束後燈箱隱藏、縮圖恢復、焦點回到原縮圖、頁面可捲動',
           f'出現過的類別「{probe["cls"]}」、最小比例 {probe["min"]}、縮圖曾隱藏={probe["hid"]}；結束：類別「{state["cls"]}」、visibility={state["vis"]}、仍隱藏的縮圖 {state["hiddenThumbs"]}、焦點={state["focus"]}、body overflow=「{state["overflow"]}」',
           'is-closing' in probe['cls'] and probe['min'] < .95 and probe['hid'] and closed_clean(state) and state['focus'] == 'zoom')

    b.click(*thumb_point(b, 1))
    time.sleep(1.0)
    b.click(40, 860)
    time.sleep(1.1)
    by_click = b.js(LIGHTBOX)
    record(g, 'E5', '點背景關閉', '點照片以外的區域關閉並還原', f'類別「{by_click["cls"]}」、visibility={by_click["vis"]}、仍隱藏的縮圖 {by_click["hiddenThumbs"]}', closed_clean(by_click))

    b.click(*thumb_point(b, 1))
    time.sleep(1.0)
    b.key('Escape')
    time.sleep(.1)
    b.key('Enter', text='\r')   # 焦點已回到縮圖連結：關閉動畫還沒跑完就再開一次
    time.sleep(1.4)
    reopened = b.js(LIGHTBOX)
    b.key('Escape')
    time.sleep(1.1)
    final = b.js(LIGHTBOX)
    record(g, 'E6', '關閉動畫途中立刻重開', '不會卡住：重開後正常顯示同一張照片；再關閉後狀態乾淨',
           f'重開：類別「{reopened["cls"]}」、aria-hidden={reopened["aria"]}、transform={reopened["transform"]}、「{reopened["count"]}」；再關閉：類別「{final["cls"]}」、仍隱藏的縮圖 {final["hiddenThumbs"]}',
           reopened['cls'] == 'lightbox is-zooming open' and reopened['aria'] == 'false' and reopened['transform'] == 'none' and reopened['count'] == f'2 / {total}' and closed_clean(final))

    b.click(*thumb_point(b, 1))
    time.sleep(1.0)
    order = [b.js('document.activeElement.className')]
    for _ in range(3):
        b.key('Tab')
        time.sleep(.15)
        order.append(b.js('document.activeElement.className'))
    b.key('Escape')
    time.sleep(1.1)
    record(g, 'E7', '焦點留在燈箱內', 'Tab 只在關閉、上一張、下一張三個按鈕之間循環', ' → '.join(order),
           set(order) == {'lightbox-close', 'lightbox-prev', 'lightbox-next'} and order[0] == order[3])

    # 佐證截圖：把動畫放慢到 6%，拍下飛行途中的畫面。
    slow = "document.querySelector('.lightbox img').getAnimations().forEach(a=>a.playbackRate=%s)"
    b.click(*thumb_point(b, 1))
    time.sleep(.12)
    b.js(slow % '.06')
    time.sleep(.25)
    keep(g, b, 'e1-zoom-mid', 'E1　開啟途中（動畫放慢拍攝）：照片正從第二張縮圖的位置放大，原縮圖位置留空')
    b.js(slow % '1')
    time.sleep(1.0)
    keep(g, b, 'e1-open', 'E1　開啟完成：墨色背景、白色相紙邊框與柔和陰影、圖說與張數')
    b.key('Escape')
    time.sleep(.1)
    b.js(slow % '.06')
    time.sleep(.3)
    keep(g, b, 'e4-close-mid', 'E4　關閉途中（動畫放慢拍攝）：背景已淡出，照片正收回縮圖')
    b.js(slow % '1')
    time.sleep(1.2)
    record(g, 'E8', '整組操作沒有腳本錯誤', '沒有例外或 console.error', b.errors() or '沒有錯誤', not b.errors())


# ---------- F. 章節卡到內頁的共享元素轉場 ----------
def group_transition(g, base):
    b = Browser(str(SHOTS))
    try:
        # 把轉場放慢到 2.4 秒以便拍到途中畫面；另外記下離開首頁時哪一張卡被命名、轉場是否真的發生。
        b.cmd('Page.addScriptToEvaluateOnNewDocument', source="""
          document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');
            s.textContent='::view-transition-group(*),::view-transition-old(*),::view-transition-new(*){animation-duration:2.4s !important;animation-timing-function:linear !important}';document.head.appendChild(s)});
          window.addEventListener('pagereveal',e=>{window.__vt=!!e.viewTransition});
          window.addEventListener('pageswap',e=>{try{sessionStorage.setItem('__swap',[...document.querySelectorAll('.cards .chapter-drawing')].filter(d=>d.style.viewTransitionName).map(d=>d.closest('.card').getAttribute('href')).join(',')+'|'+!!e.viewTransition)}catch(x){}});""")
        b.goto(base + 'index.html', wait=2.0)
        b.scroll_to('.cards', offset=160, wait=2.2)
        x, y, w, h = b.center('.cards .card:nth-child(3)')
        b.click(x, y + 60)
        b.wait_for("location.pathname.endsWith('/yam/1.html') && document.readyState==='complete'", timeout=8)
        time.sleep(.9)
        keep(g, b, 'f1-morph-mid', 'F1　轉場途中（放慢拍攝）：首頁與內頁交叉淡化，03 卡片上的橘藷正移向內頁封面的位置')
        arrive = b.js("({path:location.pathname,vt:window.__vt,cls:document.documentElement.className,swap:sessionStorage.getItem('__swap'),portrait:getComputedStyle(document.querySelector('.article-portrait .chapter-drawing')).animationName,cover:getComputedStyle(document.querySelector('.article-cover')).animationName,name:getComputedStyle(document.querySelector('.article-portrait .chapter-drawing')).viewTransitionName})")
        record(g, 'F1', '點章節卡進入內頁', '離開時只有被點的卡片（yam/1.html）上的夥伴被命名且轉場發生；抵達頁有 vt-arrive、轉場存在、封面與夥伴的進場動畫停用',
               f'抵達 {arrive["path"]}；離開時命名=「{arrive["swap"]}」；抵達時轉場={arrive["vt"]}；html 類別含 vt-arrive={"vt-arrive" in arrive["cls"]}；夥伴名稱={arrive["name"]}、夥伴動畫={arrive["portrait"]}、封面動畫={arrive["cover"]}',
               arrive['path'].endswith('/yam/1.html') and arrive['swap'] == 'yam/1.html|true' and arrive['vt'] is True and 'vt-arrive' in arrive['cls']
               and arrive['name'] == 'chapter-mascot' and arrive['portrait'] == 'none' and arrive['cover'] == 'none')
        time.sleep(2.2)
        keep(g, b, 'f1-arrived', 'F1　轉場結束：橘藷停在內頁封面')

        b.js('history.back()')
        b.wait_for("location.pathname.endsWith('/index.html') && document.readyState==='complete'", timeout=8)
        time.sleep(.9)
        keep(g, b, 'f2-back-mid', 'F2　按上一頁（放慢拍攝）：橘藷從內頁封面走回 03 卡片')
        back_vt = b.js('window.__vt')
        time.sleep(2.4)
        left = b.js("[...document.querySelectorAll('.cards .chapter-drawing')].filter(d=>d.style.viewTransitionName).length")
        record(g, 'F2', '按上一頁回首頁', '回程也有轉場；結束後卡片上不殘留命名', f'回到 {b.js("location.pathname")}；轉場={back_vt}；殘留命名 {left} 個',
               back_vt is True and left == 0)

        b.scroll(0, wait=.6)
        nx, ny, _, _ = b.center('.top-nav li:nth-child(2) a')
        b.click(nx, ny)
        b.wait_for("location.pathname.endsWith('/how/1.html') && document.readyState==='complete'", timeout=8)
        time.sleep(2.8)
        other = b.js("({swap:sessionStorage.getItem('__swap'),path:location.pathname})")
        record(g, 'F3', '之後從主選單換頁', '不會有夥伴從先前點過的卡片飛出來（離開時沒有任何卡片被命名）', f'抵達 {other["path"]}；離開時命名=「{other["swap"]}」',
               other['path'].endswith('/how/1.html') and other['swap'] == '|true')
        errors = b.errors()
    finally:
        b.close()

    b = Browser(str(SHOTS))
    try:
        b.goto(base + 'yam/1.html', wait=.25)
        direct = b.js("({cls:document.documentElement.className,portrait:getComputedStyle(document.querySelector('.article-portrait .chapter-drawing')).animationName,cover:getComputedStyle(document.querySelector('.article-cover')).animationName})")
        b.js('location.reload()')
        time.sleep(.3)
        b.wait_for("document.readyState==='complete'", timeout=8)
        reloaded = b.js('document.documentElement.className')
        record(g, 'F4', '直接開啟或重新整理內頁', '沒有 vt-arrive，封面與夥伴照常播放進場動畫',
               f'直接開啟：含 vt-arrive={"vt-arrive" in direct["cls"]}、夥伴動畫={direct["portrait"]}、封面動畫={direct["cover"]}；重新整理後含 vt-arrive={"vt-arrive" in reloaded}',
               'vt-arrive' not in direct['cls'] and direct['portrait'] == 'frame-in' and direct['cover'] == 'rise' and 'vt-arrive' not in reloaded)
        record(g, 'F5', '轉場流程沒有腳本錯誤', '沒有例外或 console.error', (errors + b.errors()) or '沒有錯誤', not (errors + b.errors()))
    finally:
        b.close()


# ---------- G. 手機（390×844，觸控） ----------
def group_mobile(g, base):
    b = Browser(str(SHOTS), width=390, height=844, mobile=True)
    try:
        b.goto(base + 'index.html', wait=2.2)
        init = b.js("({tilt:document.querySelectorAll('.has-tilt').length,pill:!!document.querySelector('.nav-pill'),key:!!document.querySelector('.search-key'),overflow:document.documentElement.scrollWidth-innerWidth})")
        record(g, 'G1', '觸控裝置不啟用滑鼠效果', '沒有傾斜、沒有選單底線、沒有「/」提示鍵；頁面沒有橫向溢出',
               f'傾斜元素 {init["tilt"]} 個、選單底線={init["pill"]}、提示鍵={init["key"]}、橫向溢出 {init["overflow"]}px',
               init['tilt'] == 0 and not init['pill'] and not init['key'] and init['overflow'] <= 1)

        b.scroll_to('.story-grid', offset=150, wait=1.5)
        carousel = "(()=>{const g=document.querySelector('.story-grid');return {scrollable:g.scrollWidth-g.clientWidth,snap:getComputedStyle(g).scrollSnapType,dot:[...document.querySelectorAll('.story-dots span')].findIndex(d=>d.classList.contains('is-on')),third:getComputedStyle(document.querySelectorAll('.story-card')[2]).opacity,dots:getComputedStyle(document.querySelector('.story-dots')).display}})()"
        first = b.js(carousel)
        keep(g, b, 'g2-carousel-1', 'G2　手機：精選故事可左右滑，右側露出下一則，圓點在第 1 則')
        b.js("document.querySelector('.story-grid').scrollTo({left:342,behavior:'instant'})")
        time.sleep(.8)
        second = b.js(carousel)
        keep(g, b, 'g2-carousel-2', 'G2　滑到第 2 則：圓點跟著移動')
        b.js("document.querySelector('.story-grid').scrollTo({left:9999,behavior:'instant'})")
        time.sleep(.8)
        third = b.js(carousel)
        record(g, 'G2', '精選故事橫向滑動', '故事列可橫向捲動並吸附；畫面外的故事不是隱藏狀態；圓點依序標示第 1、2、3 則',
               f'可捲動 {first["scrollable"]}px、吸附={first["snap"]}、第 3 則不透明度 {first["third"]}、圓點顯示={first["dots"]}；圓點位置 {first["dot"] + 1} → {second["dot"] + 1} → {third["dot"] + 1}',
               first['scrollable'] > 300 and first['snap'] == 'x mandatory' and first['third'] == '1' and first['dots'] == 'flex' and [first['dot'], second['dot'], third['dot']] == [0, 1, 2])

        b.scroll_to('.route-intro', offset=110, wait=1.5)
        px, py, _, _ = b.center('.mascot-pick[data-route="people"]')
        b.tap(px, py)
        time.sleep(1.4)
        tapped = b.js(ROUTE)
        keep(g, b, 'g3-mascot-tap', 'G3　手機：點黃藷選路線，選中底色移到 2×2 格的右下')
        record(g, 'G3', '觸控點選夥伴', '點黃藷後路線變成「筆記」、剩 3 章；選中底色在 2×2 排列中對齊',
               f'路線={tapped["route"]}、夥伴選中={tapped["mascots"]}、顯示 {tapped["visible"]} 章、底色偏移 {tapped["thumbOff"]}px',
               tapped['route'] == 'people' and tapped['mascots'] == 'people' and tapped['visible'] == 3 and tapped['thumbOff'] < 1.5)

        b.scroll(0, wait=.6)
        mx, my, _, _ = b.center('.menu-toggle')
        menu = "({open:document.querySelector('.top-nav').classList.contains('is-open'),expanded:document.querySelector('.menu-toggle').getAttribute('aria-expanded')})"
        b.tap(mx, my)
        time.sleep(.7)
        opened = b.js(menu)
        keep(g, b, 'g4-menu', 'G4　手機選單展開')
        b.tap(mx, my)
        time.sleep(.7)
        closed = b.js(menu)
        record(g, 'G4', '手機選單（既有功能）', '點按鈕展開、再點收起', f'展開：{opened["open"]}／aria-expanded={opened["expanded"]}；收起：{closed["open"]}／aria-expanded={closed["expanded"]}',
               opened['open'] and opened['expanded'] == 'true' and not closed['open'] and closed['expanded'] == 'false')
        record(g, 'G5', '手機流程沒有腳本錯誤', '沒有例外或 console.error', b.errors() or '沒有錯誤', not b.errors())
    finally:
        b.close()


# ---------- H. 無障礙與退化情境 ----------
def group_fallback(g, base):
    b = Browser(str(SHOTS), reduced=True)
    try:
        b.goto(base + 'index.html', wait=1.5)
        b.scroll(400, wait=.5)
        state = b.js("({chars:document.querySelectorAll('.scrub-char').length,tilt:document.querySelectorAll('.has-tilt').length,hero:[getComputedStyle(document.querySelector('.art-frame img')).scale,getComputedStyle(document.querySelector('.hero-text')).translate,getComputedStyle(document.querySelector('.harvest-stamp')).rotate].join('／'),title:document.querySelector('.intro-section .section-title').textContent,opacity:getComputedStyle(document.querySelector('.hero-text')).opacity,hidden:[...document.querySelectorAll('.reveal')].filter(e=>getComputedStyle(e).opacity==='0').length})")
        b.scroll_to('.route-intro', offset=140, wait=.6)
        x, y, _, _ = b.center('.mascot-pick[data-route="land"]')
        b.click(x, y)
        time.sleep(.5)
        route = b.js(ROUTE)
        record(g, 'H1', '系統設定「減少動態效果」：首頁', '不拆字、不傾斜、主視覺不隨捲動變化、沒有待顯示的隱藏區塊；選路線功能照常且底色直接到位',
               f'拆字 {state["chars"]} 個、傾斜元素 {state["tilt"]} 個、主視覺縮放／位移／印章=「{state["hero"]}」、文字不透明度 {state["opacity"]}、隱藏區塊 {state["hidden"]} 個、標語=「{state["title"]}」；點紫藷：路線={route["route"]}、{route["visible"]} 章、底色偏移 {route["thumbOff"]}px',
               state['chars'] == 0 and state['tilt'] == 0 and all(part in ('none', '1', '0px', '0px 0px', '0deg') for part in state['hero'].split('／')) and state['opacity'] == '1' and state['hidden'] == 0
               and state['title'] == '小小一顆地瓜，大大一片風景。' and route['route'] == 'land' and route['visible'] == 3 and route['thumbOff'] < 1.5)

        b.goto(base + 'yam/2.html', wait=1.5)
        b.scroll_to('.prose a.zoom', offset=300, wait=.8)
        b.click(*thumb_point(b, 1))
        time.sleep(.5)
        opened = b.js(LIGHTBOX)
        b.key('Escape')
        time.sleep(.5)
        closed = b.js(LIGHTBOX)
        record(g, 'H2', '系統設定「減少動態效果」：燈箱', '不做縮放動畫，直接開啟與關閉，狀態正確',
               f'開啟：類別「{opened["cls"]}」、aria-hidden={opened["aria"]}；關閉：類別「{closed["cls"]}」、visibility={closed["vis"]}、仍隱藏的縮圖 {closed["hiddenThumbs"]}',
               opened['cls'] == 'lightbox open' and opened['aria'] == 'false' and closed_clean(closed) and not b.errors())

        fade = b.js("(()=>{const c=getComputedStyle(document.querySelector('.lightbox'));return {prop:c.transitionProperty,time:c.transitionDuration,figure:getComputedStyle(document.querySelector('.lightbox-figure')).transform}})()")
        b.goto(base + 'index.html', wait=1.2)
        b.scroll_to('.cards', offset=140, wait=.6)
        cx, cy, _, _ = b.center('.cards .card:nth-child(2)')
        b.move(cx, cy, start=(cx - 200, cy + 100))
        time.sleep(.6)
        hover = b.js("(()=>{const e=document.querySelector('.cards .card:nth-child(2)');const c=getComputedStyle(e);return {transform:c.transform,prop:c.transitionProperty,time:c.transitionDuration.split(',')[0],shadow:c.boxShadow.length,drawing:getComputedStyle(e.querySelector('.chapter-drawing')).transform,hovered:e.matches(':hover')}})()")
        total = b.js('document.documentElement.scrollHeight - innerHeight')
        b.scroll(total * .5, wait=.6)
        ring = b.js(RING)
        record(g, 'H6', '系統設定「減少動態效果」：不移動、只淡化', '滑到章節卡上時位置不跳動（transform 為 none），但顏色與陰影有 0.2 秒左右的淡化；燈箱以淡入淡出開關、不縮放；進度環照常顯示進度',
               f'卡片滑過={hover["hovered"]}、transform={hover["transform"]}、夥伴 transform={hover["drawing"]}、淡化屬性含 box-shadow={"box-shadow" in hover["prop"]}、含 transform={"transform" in hover["prop"]}、時間 {hover["time"]}；燈箱淡化={fade["prop"]}／{fade["time"]}、圖框 transform={fade["figure"]}；捲到一半時進度環 {ring["first"]}°＋{ring["second"]}°',
               hover['hovered'] and hover['transform'] == 'none' and hover['drawing'] == 'none' and 'box-shadow' in hover['prop'] and 'transform' not in hover['prop'] and hover['time'] == '0.2s'
               and 'opacity' in fade['prop'] and '0.25s' in fade['time'] and fade['figure'] == 'none' and abs(ring['first'] - 180) <= 2 and ring['second'] <= 2 and not b.errors())
    finally:
        b.close()

    b = Browser(str(SHOTS))
    try:
        b.cmd('Emulation.setScriptExecutionDisabled', value=True)
        b.cmd('Page.navigate', url=base + 'index.html')
        time.sleep(2.5)
        root = b.cmd('DOM.getDocument', depth=0)['root']['nodeId']

        def count(selector):
            return len(b.cmd('DOM.querySelectorAll', nodeId=root, selector=selector)['nodeIds'])

        html_class = b.cmd('DOM.getAttributes', nodeId=b.cmd('DOM.querySelector', nodeId=root, selector='html')['nodeId'])['attributes']
        facts = dict(cards=count('.cards .card'), hidden_cards=count('.cards .card[hidden]'), picks=count('.mascot-pick'), image=count('.route-intro img:not([hidden])'),
                     explorer_hidden=count('.journal-explorer[hidden]'), reveal=count('.reveal'), scrub=count('.scrub-char'), pill=count('.nav-pill'))
        keep(g, b, 'h3-no-js', 'H3　停用 JavaScript：內容完整，三位夥伴是原本的插畫，沒有篩選列')
        record(g, 'H3', '停用 JavaScript', '8 張章節卡全部可見、夥伴插畫照常顯示、沒有按鈕化的夥伴、篩選列維持隱藏、沒有被隱藏等待顯示的區塊',
               f'html 類別={html_class}；章節卡 {facts["cards"]} 張（隱藏 {facts["hidden_cards"]}）、夥伴插畫 {facts["image"]} 張、夥伴按鈕 {facts["picks"]} 個、篩選列隱藏={facts["explorer_hidden"]}、待顯示區塊 {facts["reveal"]} 個、拆字 {facts["scrub"]} 個',
               facts['cards'] == 8 and facts['hidden_cards'] == 0 and facts['image'] == 1 and facts['picks'] == 0 and facts['explorer_hidden'] == 1
               and facts['reveal'] == 0 and facts['scrub'] == 0 and facts['pill'] == 0 and 'js' not in ' '.join(html_class))
    finally:
        b.close()

    b = Browser(str(SHOTS))
    try:
        b.goto(base + 'index.html', wait=1.5)
        screen = b.js("getComputedStyle(document.body).backgroundImage.slice(0,24)")
        b.cmd('Emulation.setEmulatedMedia', media='print')
        time.sleep(.4)
        printed = b.js("({bg:getComputedStyle(document.body).backgroundImage,footer:getComputedStyle(document.querySelector('.site-footer')).backgroundImage,hidden:[...document.querySelectorAll('.reveal')].filter(e=>getComputedStyle(e).opacity==='0').length,header:getComputedStyle(document.querySelector('.site-header')).backdropFilter})")
        b.cmd('Emulation.setEmulatedMedia', media='')
        record(g, 'H4', '列印樣式不受影響', '螢幕上有紙張顆粒；列印時底圖為 none、沒有隱藏的區塊',
               f'螢幕：body 底圖={screen}…；列印：body 底圖={printed["bg"]}、頁尾底圖={printed["footer"]}、隱藏區塊 {printed["hidden"]} 個',
               screen.startswith('url(') and printed['bg'] == 'none' and printed['footer'] == 'none' and printed['hidden'] == 0)

        heading = b.ax_name('#intro-title')
        names = [b.ax_name(f'.mascot-pick[data-route="{route}"]') for route in ('land', 'table', 'people')]
        decor = b.js("['.nav-pill','.route-thumb','.story-dots','.scrub','.mascot-tag','.search-key'].map(s=>document.querySelector(s).getAttribute('aria-hidden')).join(',')")
        pressed = b.js("[...document.querySelectorAll('.mascot-pick')].map(b=>b.tagName+':'+b.type+':'+b.getAttribute('aria-pressed')).join(' ')")
        record(g, 'H5', '報讀內容（無障礙樹）', '拆字後的標題仍唸成完整句子；三位夥伴是有名稱與按下狀態的按鈕；裝飾元素對報讀隱藏',
               f'標題名稱=「{heading}」；夥伴名稱={names}；按鈕={pressed}；裝飾元素 aria-hidden={decor}',
               heading == '小小一顆地瓜，大大一片風景。' and names == ['跟紫藷走田野', '跟橘藷上餐桌', '跟黃藷做筆記']
               and pressed == 'BUTTON:button:false BUTTON:button:false BUTTON:button:false' and decor == 'true,true,true,true,true,true')
    finally:
        b.close()


# ---------- I. 內頁既有功能回歸 ----------
def group_article(g, b, base):
    b.goto(base + 'yam/2.html', wait=1.2)
    pending = b.js("document.querySelectorAll('figure.reveal').length")
    b.scroll(0, wait=.4)
    b.js("window.__fig=[...document.querySelectorAll('figure.reveal')].find(f=>f.getBoundingClientRect().top>innerHeight);window.__name='';new MutationObserver(()=>{if(__fig.classList.contains('is-visible'))__name=getComputedStyle(__fig).animationName}).observe(__fig,{attributes:true,attributeFilter:['class']})")
    glide(b, max(60, b.js("Math.round(__fig.getBoundingClientRect().top - innerHeight * .55)")))
    b.wait_for("!__fig.classList.contains('reveal')", timeout=5)
    name = b.js('__name')
    shown = b.js("[__fig.classList.contains('reveal'),getComputedStyle(__fig).opacity]")
    record(g, 'I1', '內頁照片進入畫面時顯示', '第一屏以外的照片先隱藏；進入畫面播放 reveal-zoom，播完完全不透明',
           f'待顯示照片 {pending} 張；動畫={name}；播完後仍有標記={shown[0]}、不透明度={shown[1]}', pending > 0 and name == 'reveal-zoom' and not shown[0] and shown[1] == '1')

    b.goto(base + 'yam/1.html', wait=2.0)
    sx, sy, _, _ = b.center('.article-toc summary')
    b.click(sx, sy)
    time.sleep(.6)
    opened = b.js("document.querySelector('.article-toc').open")
    b.key('Escape')
    time.sleep(.5)
    closed = b.js("document.querySelector('.article-toc').open")
    record(g, 'I2', '本頁導覽（既有功能）', '點擊展開，Esc 收起', f'展開={opened}；Esc 後展開={closed}', opened and not closed)

    font = "({label:document.querySelectorAll('.reader-font button')[1].textContent,size:getComputedStyle(document.querySelector('.prose')).fontSize})"
    before = b.js(font)
    b.js("document.querySelectorAll('.reader-font button')[2].click()")
    time.sleep(.3)
    bigger = b.js(font)
    b.js("document.querySelectorAll('.reader-font button')[1].click()")
    time.sleep(.3)
    reset = b.js(font)
    record(g, 'I3', '內文字級（既有功能）', '按 A+ 放大，按中間按鈕恢復', f'{before["label"]}／{before["size"]} → {bigger["label"]}／{bigger["size"]} → {reset["label"]}／{reset["size"]}',
           float(bigger['size'][:-2]) > float(before['size'][:-2]) and reset == before)

    bar = "parseFloat(getComputedStyle(document.querySelector('.reading-progress span')).transform.slice(7))"
    b.scroll(0, wait=.6)
    bar_top = b.js(bar)
    b.scroll(700, wait=.6)
    bar_mid = b.js(bar)
    record(g, 'I4', '閱讀進度條（既有功能）', '頁首時長度 0；往下捲 700px 後變長', f'頁首 {bar_top:.2f}；捲動後 {bar_mid:.2f}', bar_top == 0 and 0 < bar_mid <= 1)

    loaded = 0
    for _ in range(24):
        b.scroll(b.js('document.documentElement.scrollHeight'), wait=.4)
        loaded = b.js("document.querySelectorAll('.reader-loaded').length")
        if loaded:
            break
    time.sleep(1.0)
    stuck = b.js("[...document.querySelectorAll('.reader-loaded figure, .reader-loaded .prose')].filter(e=>getComputedStyle(e).opacity==='0').length")
    record(g, 'I5', '連續閱讀（既有功能）', '捲到篇尾會自動接上下一小節，接上的內容沒有卡在隱藏狀態', f'已接上 {loaded} 個小節；其中隱藏的區塊 {stuck} 個', loaded >= 1 and stuck == 0)
    record(g, 'I6', '內頁操作沒有腳本錯誤', '沒有例外或 console.error', b.errors() or '沒有錯誤', not b.errors())


# ---------- J. 流暢度（看得見的視窗，使用顯示卡） ----------
BASELINE = 'c7df75c'   # 質感層與互動層加入之前的最後一個提交，作為「改版前」
SLOW_MS = 25           # 60 Hz 螢幕一格 16.7 ms；間隔超過 25 ms 代表至少掉了一格
TOLERANCE = 3.0        # 百分點。同一個網站重複量測，輪與輪之間本來就會差 2–3 個百分點
ROUNDS = 3
FRAMES_START = "window.__f=[];window.__rec=true;(function(){let p=performance.now();requestAnimationFrame(function f(){const n=performance.now();__f.push(n-p);p=n;if(__rec)requestAnimationFrame(f)})})()"
FRAMES_STOP = """(()=>{window.__rec=false;const f=__f.filter(x=>x<2000).sort((a,b)=>a-b);if(f.length<20)return null;const at=q=>f[Math.min(f.length-1,Math.floor(f.length*q))];
  return {n:f.length,p95:Math.round(at(.95)*10)/10,max:Math.round(f[f.length-1]),slow:Math.round(f.filter(x=>x>%d).length/f.length*1000)/10}})()""" % SLOW_MS


def window_alive(browser):
    """視窗被最小化或完全遮住時瀏覽器不會繪製，量到的數字沒有意義。"""
    browser.js("window.__n=0;(function f(){__n++;requestAnimationFrame(f)})()")
    time.sleep(.5)
    return browser.js('__n') >= 20 and browser.js('document.visibilityState') == 'visible'


def measure_scroll(browser, url, distance, speed):
    browser.goto(url, wait=2.0)
    if not window_alive(browser):
        return None
    browser.js(FRAMES_START)
    browser.cmd('Input.synthesizeScrollGesture', x=700, y=400, yDistance=-distance, speed=speed)
    time.sleep(.3)
    return browser.js(FRAMES_STOP)


def measure_sweep(browser, url):
    browser.goto(url, wait=2.0)
    browser.scroll_to('.cards', offset=140, wait=2.2)
    if not window_alive(browser):
        return None
    box = browser.js("(()=>{const r=document.querySelector('.cards').getBoundingClientRect();return [r.left,r.top,r.width,Math.min(r.height,innerHeight-r.top-20)]})()")
    browser.js(FRAMES_START)
    for step in range(170):
        t = step / 170
        browser.move(box[0] + box[2] * t, box[1] + box[3] * (.5 + .4 * (1 if step // 12 % 2 else -1) * ((step % 12) / 12)))
        time.sleep(.012)
    return browser.js(FRAMES_STOP)


def median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def compare(g, case_id, label, note, measure, new_url, old_url):
    """改版前後輪流量 ROUNDS 輪（每輪交換先後順序），取慢影格比例的中位數比較。"""
    runs = {'new': [], 'old': []}
    for turn in range(ROUNDS):
        for which in (('old', 'new') if turn % 2 == 0 else ('new', 'old')):
            if which == 'old' and not old_url:
                continue
            stats = measure(new_url if which == 'new' else old_url)
            if stats is None:
                record(g, case_id, label, '視窗看得見、持續繪製', '測試視窗被最小化或遮住，瀏覽器沒有持續繪製，無法量測', SKIP)
                return
            runs[which].append(stats)
    new = median([r['slow'] for r in runs['new']])
    detail = '改版後各輪 ' + '、'.join(f'{r["slow"]}%' for r in runs['new']) + f'（95% 影格間隔 {median([r["p95"] for r in runs["new"]])} ms、最慢 {max(r["max"] for r in runs["new"])} ms）'
    if runs['old']:
        old = median([r['slow'] for r in runs['old']])
        detail += '；改版前各輪 ' + '、'.join(f'{r["slow"]}%' for r in runs['old']) + f'（95% {median([r["p95"] for r in runs["old"]])} ms）'
        record(g, case_id, label, f'慢影格（間隔超過 {SLOW_MS} ms）比例的中位數，不比改版前高出 {TOLERANCE:g} 個百分點以上',
               f'改版後 {new}%｜改版前 {old}%｜{detail}', new <= old + TOLERANCE)
    else:
        old = None
        record(g, case_id, label, f'慢影格（間隔超過 {SLOW_MS} ms）比例的中位數低於 5%', f'{new}%｜{detail}', new < 5)
    perf_rows.append(dict(label=label, note=note, before=old, after=new, detail=detail))


def group_perf(g, base, baseline):
    b = Browser(str(SHOTS), headless=False)
    try:
        b.goto(base + 'index.html', wait=2.0)
        gpu = b.js("(()=>{try{const gl=document.createElement('canvas').getContext('webgl');const e=gl.getExtension('WEBGL_debug_renderer_info');return e?gl.getParameter(e.UNMASKED_RENDERER_WEBGL):'unknown'}catch(x){return 'unknown'}})()")
        view = b.js("innerWidth+'×'+innerHeight+'（像素比 '+devicePixelRatio+'）'")
        system_reduced = b.js("matchMedia('(prefers-reduced-motion: reduce)').matches")
        software = any(word in gpu.lower() for word in ('swiftshader', 'llvmpipe', 'software'))
        facts['system_reduced'] = system_reduced
        record(g, 'J1', '測試視窗的繪圖環境', '使用顯示卡（不是軟體繪圖）',
               f'繪圖裝置：{gpu}；視窗內容 {view}；這台電腦的系統設定{"要求" if system_reduced else "沒有要求"}減少動態效果' + ('（一般瀏覽器在這台電腦上顯示的是「不移動、只淡化」的版本）' if system_reduced else ''), not software)
    finally:
        b.close()

    home, article = 'index.html', 'yam/2.html'
    still = Browser(str(SHOTS), headless=False, flags=['--force-prefers-reduced-motion'])
    try:
        compare(g, 'J2', '首頁快速捲動・減少動態', '每秒 1400 px，約 3 秒捲完整頁', lambda site: measure_scroll(still, site + home, 4200, 1400), base, baseline)
    finally:
        still.close()
    moving = Browser(str(SHOTS), headless=False, flags=['--force-prefers-no-reduced-motion'])
    try:
        on = moving.js("matchMedia('(prefers-reduced-motion: reduce)').matches")
        compare(g, 'J3', '首頁快速捲動・完整動態', '每秒 1400 px；捲動連動與視差全開', lambda site: measure_scroll(moving, site + home, 4200, 1400), base, baseline)
        compare(g, 'J4', '首頁閱讀速度捲動・完整動態', '每秒 500 px；進場動畫會播放', lambda site: measure_scroll(moving, site + home, 3000, 500), base, baseline)
        compare(g, 'J5', '內頁快速捲動・完整動態', 'yam/2.html（22 張照片），每秒 1400 px', lambda site: measure_scroll(moving, site + article, 5200, 1400), base, baseline)
        compare(g, 'J6', '滑鼠掃過整排章節卡・完整動態', '傾斜、高光與陰影同時作用', lambda site: measure_sweep(moving, site + home), base, baseline)

        moving.goto(base + article, wait=2.5)
        moving.scroll_to('.prose a.zoom', offset=300, wait=1.5)
        if window_alive(moving):
            point = thumb_point(moving, 1)
            moving.js(FRAMES_START)
            for _ in range(3):
                moving.click(*point)
                time.sleep(.8)
                moving.key('Escape')
                time.sleep(.7)
            zoom = moving.js(FRAMES_STOP)
            record(g, 'J7', '燈箱連續開關三次・完整動態', f'慢影格（間隔超過 {SLOW_MS} ms）比例低於 5%', f'{zoom["slow"]}%（{zoom["n"]} 格、95% 影格間隔 {zoom["p95"]} ms、最慢 {zoom["max"]} ms）；強制完整動態時 reduce={on}', zoom['slow'] < 5 and not on)
            perf_rows.append(dict(label='燈箱連續開關三次・完整動態', note='照片從縮圖放大、再收回', before=None, after=zoom['slow'], detail=f'{zoom["n"]} 格、95% {zoom["p95"]} ms、最慢 {zoom["max"]} ms'))
        else:
            record(g, 'J7', '燈箱連續開關三次・完整動態', '視窗看得見、持續繪製', '測試視窗被最小化或遮住，無法量測', SKIP)
    finally:
        moving.close()


# ---------- K. 視覺品質 ----------
CHAPTERS = ('about', 'how', 'jinshan', 'yam', 'sweet', 'fun', 'people', 'money')
WIDTHS = (('桌機 1440', 1440, 900, False), ('小筆電 1024', 1024, 768, False), ('平板 768', 768, 1024, True), ('手機 390', 390, 844, True))
HOME_EDGES = [['.edition-bar', 'content'], ['.site-header .bar', 'content'], ['.hero-inner', 'content'], ['.intro-section', 'content'], ['.stories-section .section-head', 'outer'],
              ['.cards-section .section-head', 'outer'], ['.route-intro', 'outer'], ['.cards', 'outer'], ['.mascot-section', 'outer'], ['.foot-grid', 'content']]
ARTICLE_EDGES = [['.edition-bar', 'content'], ['.site-header .bar', 'content'], ['.page.with-side', 'content'], ['.foot-grid', 'content']]
HOME_TEXT = '.hero-sub, .hero-intro, .section-title, .section-aside, .intro-copy p, .story-body h3, .story-body p, .card-title, .card-note, .card-sub, .route-intro h3, .route-intro p, .mascot-text p, .closing-note p, .closing-note small, .foot-text'
ARTICLE_TEXT = '.page-title, .article-cover p, .prose h2, .prose h3, .prose figcaption, .chapter-continue h2, .chapter-continue p, .foot-text'

EDGES = """(()=>{const pick=%s;return pick.map(([s,mode])=>{const e=document.querySelector(s);if(!e||!e.getClientRects().length)return null;const r=e.getBoundingClientRect(),c=getComputedStyle(e);const pad=mode==='content';
  return [s,Math.round((r.left+(pad?parseFloat(c.paddingLeft)+parseFloat(c.borderLeftWidth):0))*2)/2,Math.round((innerWidth-r.right+(pad?parseFloat(c.paddingRight)+parseFloat(c.borderRightWidth):0))*2)/2]}).filter(Boolean)})()"""
SHOWN = "const shown=e=>e.getClientRects().length>0&&(!e.checkVisibility||e.checkVisibility({visibilityProperty:true}));"
COLOR_TOOLS = SHOWN + """const parse=c=>{const m=c&&c.match(/rgba?\\(([^)]+)\\)/);if(!m)return null;const p=m[1].split(/[,\\s\\/]+/).filter(Boolean).map(Number);return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}};
  const over=(top,bot)=>({r:top.r*top.a+bot.r*(1-top.a),g:top.g*top.a+bot.g*(1-top.a),b:top.b*top.a+bot.b*(1-top.a),a:1});
  const lum=c=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c.r)+.7152*f(c.g)+.0722*f(c.b)};
  const ratio=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
  const stops=e=>{const g=getComputedStyle(e).backgroundImage;if(!g||g.indexOf('gradient(')<0)return [];return (g.match(/rgba?\\([^)]+\\)/g)||[]).map(parse).filter(c=>c&&c.a>=.9)};
  const bgOf=el=>{const layers=[];let bases=[{r:255,g:255,b:255,a:1}];const box=el.getBoundingClientRect();const cx=box.left+box.width/2,cy=box.top+box.height/2;
    walk:for(let e=el;e;e=e.parentElement){const st=stops(e);if(st.length){bases=st;break}
      const c=parse(getComputedStyle(e).backgroundColor);if(c&&c.a>0){layers.push(c);if(c.a>=1)break}
      for(const s of (e.parentElement?e.parentElement.children:[])){if(s===e||!shown(s))continue;const sc=getComputedStyle(s);if(sc.position!=='absolute'||sc.visibility==='hidden'||+sc.opacity<.5)continue;
        const ss=stops(s);const k=parse(sc.backgroundColor);if(!ss.length&&(!k||k.a<=0))continue;const r=s.getBoundingClientRect();
        if(cx>r.left&&cx<r.right&&cy>r.top&&cy<r.bottom){if(ss.length){bases=ss;break walk}layers.push(k);if(k.a>=1)break walk}}}
    return bases.map(b=>{let base=b;for(const l of layers.slice().reverse())base=over(l,base);return base})};
  const worst=(fg,bgs)=>Math.min(...bgs.map(bg=>ratio(over(fg,bg),bg)));"""
CONTRAST = """(()=>{%s const out=[];const seen=new Set();const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  for(let n=walker.nextNode();n;n=walker.nextNode()){if(!n.textContent.trim())continue;const el=n.parentElement;if(seen.has(el))continue;seen.add(el);
    if(el.closest('.visually-hidden,.scrub,.lightbox,[hidden],script,style,noscript,.skip'))continue;const cs=getComputedStyle(el);if(!shown(el)||+cs.opacity===0)continue;
    const fg=parse(cs.color);if(!fg)continue;const bg=bgOf(el);const size=parseFloat(cs.fontSize);const text=n.textContent.trim();
    const icon=!/[\\p{L}\\p{N}]/u.test(text);const large=icon||size>=24||(parseInt(cs.fontWeight)>=700&&size>=18.66);
    out.push({t:text.slice(0,12),icon,cls:String(el.className&&el.className.baseVal!==undefined?el.className.baseVal:el.className||el.tagName).split(' ')[0]||el.tagName,size:Math.round(size*10)/10,large,cr:Math.round(worst(fg,bg)*100)/100})}
  return out})()""" % COLOR_TOOLS
ORPHANS = """(()=>{""" + SHOWN + """const sel=%s;const punct=/[\\s，。、；：！？「」『』（）()・,.!?…—－\\-–~～"'“”‘’]/g;const out=[];let n=0;
  document.querySelectorAll(sel).forEach(el=>{if(!shown(el)||el.closest('[hidden],.visually-hidden,.lightbox'))return;const range=document.createRange();const rows=[];const vert=getComputedStyle(el).writingMode.indexOf('vertical')===0;
    const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
    for(let t=walker.nextNode();t;t=walker.nextNode()){if(t.parentElement.closest('.visually-hidden'))continue;const text=t.textContent;
      for(let i=0;i<text.length;i++){if(!text[i].trim())continue;range.setStart(t,i);range.setEnd(t,i+1);const r=range.getClientRects()[0];if(!r||!r.width)continue;
        const at=vert?-r.left:r.top,span=vert?r.width:r.height;const row=rows.find(x=>Math.abs(x.top-at)<span*.6);if(row)row.text+=text[i];else rows.push({top:at,text:text[i]})}}
    if(!rows.length)return;n++;rows.sort((a,b)=>a.top-b.top);
    if(rows.length>1&&rows[rows.length-1].text.replace(punct,'').length<=1)out.push({cls:String(el.className||el.tagName).split(' ')[0],prev:rows[rows.length-2].text.slice(-6),last:rows[rows.length-1].text})});
  return {n,out}})()"""
CLIPPED = """(()=>{""" + SHOWN + """const out=[];let n=0;document.querySelectorAll('body *').forEach(e=>{if(![...e.childNodes].some(t=>t.nodeType===3&&t.textContent.trim()))return;const c=getComputedStyle(e);
    if(!shown(e)||e.closest('.visually-hidden,.lightbox,[hidden],.skip,.field-ribbon,[aria-hidden="true"]'))return;n++;
    if(c.textOverflow==='ellipsis'&&c.whiteSpace==='nowrap')return;
    const name=String(e.className&&e.className.baseVal!==undefined?e.className.baseVal:e.className||e.tagName).split(' ')[0]||e.tagName;const hides=v=>v==='hidden'||v==='clip';
    if((hides(c.overflowX)&&e.scrollWidth>e.clientWidth+1)||(hides(c.overflowY)&&e.scrollHeight>e.clientHeight+1)){out.push({cls:name,t:e.textContent.trim().slice(0,10),why:'自身裁切'});return}
    const r=e.getBoundingClientRect();if(r.right>innerWidth+1.5&&!e.closest('.story-grid, .table-wrap, .scroller')){out.push({cls:name,t:e.textContent.trim().slice(0,10),why:'超出畫面右緣'});return}
    for(let a=e.parentElement;a&&a!==document.body;a=a.parentElement){const ac=getComputedStyle(a);if(ac.overflowX==='auto'||ac.overflowX==='scroll')break;
      if(hides(ac.overflowX)){const ar=a.getBoundingClientRect();if(r.right>ar.right+1.5||r.left<ar.left-1.5)out.push({cls:name,t:e.textContent.trim().slice(0,10),why:'超出 '+String(a.className).split(' ')[0]});break}}});
  return {n,out}})()"""
IMAGES = """(()=>[...document.images].filter(i=>i.getClientRects().length&&i.naturalWidth&&!i.closest('.lightbox')).map(i=>{const r=i.getBoundingClientRect(),c=getComputedStyle(i);
  const box=i.offsetWidth?[i.clientWidth-parseFloat(c.paddingLeft)-parseFloat(c.paddingRight),i.clientHeight-parseFloat(c.paddingTop)-parseFloat(c.paddingBottom)]:[r.width,r.height];
  const kx=box[0]/i.naturalWidth,ky=box[1]/i.naturalHeight;const fit=c.objectFit;const fill=fit==='fill';
  const k=fit==='contain'?Math.min(kx,ky):fit==='cover'?Math.max(kx,ky):fit==='none'?1:fit==='scale-down'?Math.min(1,kx,ky):kx;
  return {src:i.currentSrc.split('/').slice(-1)[0],up:Math.round(k*100)/100,distort:fill?Math.round(Math.abs(kx/ky-1)*1000)/1000:0,w:Math.round(i.naturalWidth*k),nw:i.naturalWidth,vector:/\\.svg/.test(i.currentSrc)}}))()"""
TARGETS = """(()=>{""" + SHOWN + """const out=[];document.querySelectorAll('a[href],button,input,select,summary').forEach(e=>{const pic=e.querySelector('img');const r=(pic||e).getBoundingClientRect(),c=getComputedStyle(e);
    if(!shown(e)||r.width<1||e.disabled||c.pointerEvents==='none'||+c.opacity===0||e.closest('[hidden],.lightbox,[aria-hidden="true"]')||e.classList.contains('skip'))return;
    if(c.display==='inline'||c.display==='inline-block'&&e.closest('p,figcaption,small,td,dd'))return;
    out.push({name:((e.getAttribute('aria-label')||e.textContent||e.placeholder||'').trim().replace(/\\s+/g,' ').slice(0,10))||String(e.className).split(' ')[0],cls:String(e.className).split(' ')[0]||e.tagName,w:Math.round(r.width),h:Math.round(r.height),pic:!!pic})});return out})()"""
FOCUS = """(()=>{%s const e=document.querySelector(%%s);if(!e)return null;e.focus();const c=getComputedStyle(e);const ring=parse(c.outlineColor);const bg=bgOf(parseFloat(c.outlineOffset)<0?e:(e.parentElement||e));
  return {sel:%%s,visible:e.matches(':focus-visible'),style:c.outlineStyle,width:parseFloat(c.outlineWidth),offset:parseFloat(c.outlineOffset),color:c.outlineColor,halo:c.boxShadow!=='none',cr:ring?Math.round(worst(ring,bg)*100)/100:0}})()""" % COLOR_TOOLS
FONTS = """(async()=>{await document.fonts.ready;const loaded=[...new Set([...document.fonts].filter(f=>f.status==='loaded').map(f=>f.family.replace(/["']/g,'')))];
  const first=s=>{const e=document.querySelector(s);return e?getComputedStyle(e).fontFamily.split(',')[0].replace(/["']/g,'').trim():''};
  return {loaded,faces:document.fonts.size,head:first('.hero-title, .page-title'),body:first('body'),serif:first('.intro-section .section-title'),num:first('.card-num')}})()"""


def brief(items, render, limit=4):
    return '；'.join(render(item) for item in items[:limit]) + (f'……等 {len(items)} 處' if len(items) > limit else '')


def group_visual(g, base):
    pages = (('首頁', 'index.html', HOME_EDGES, HOME_TEXT), ('內頁', 'yam/2.html', ARTICLE_EDGES, ARTICLE_TEXT))
    misaligned, orphans, clipped, soft, squashed, low, small, checked = [], [], [], [], [], [], [], dict(edges=0, text=0, blocks=0, images=0, pairs=0, targets=0, contrast_pages=0)
    lowest = None
    fonts = None
    for label, width, height, mobile in WIDTHS:
        b = Browser(str(SHOTS), width=width, height=height, mobile=mobile, reduced=True)
        try:
            for page_label, page, edge_list, text_list in pages:
                where = f'{page_label}＠{width}'
                b.goto(base + page, wait=1.0)
                total = b.js('document.documentElement.scrollHeight')
                for y in range(0, total, height * 2):    # 把延遲載入的圖片都捲進來
                    b.scroll(y, wait=.12)
                b.scroll(0, wait=.5)
                if fonts is None:
                    fonts = b.js(FONTS)

                edges = b.js(EDGES % json.dumps(edge_list))
                checked['edges'] += len(edges)
                lefts, rights = [e[1] for e in edges], [e[2] for e in edges]
                common_left, common_right = max(set(lefts), key=lefts.count), max(set(rights), key=rights.count)
                misaligned += [f'{where} {e[0]} 左 {e[1]}／右 {e[2]}（多數為 {common_left}／{common_right}）' for e in edges if abs(e[1] - common_left) > 1 or abs(e[2] - common_right) > 1]

                found = b.js(ORPHANS % json.dumps(text_list))
                checked['blocks'] += found['n']
                orphans += [f'{where} .{o["cls"]}「…{o["prev"]}／{o["last"]}」' for o in found['out']]

                cut = b.js(CLIPPED)
                checked['text'] += cut['n']
                clipped += [f'{where} .{c["cls"]}「{c["t"]}」{c["why"]}' for c in cut['out']]

                pictures = b.js(IMAGES)
                checked['images'] += len(pictures)
                soft += [f'{where} {i["src"]} 以 {i["w"]}px 顯示、原圖 {i["nw"]}px（{i["up"]} 倍）' for i in pictures if not i['vector'] and i['up'] > 1.05]
                squashed += [f'{where} {i["src"]} 比例偏差 {i["distort"] * 100:.1f}%' for i in pictures if i['distort'] > .02]

                if width in (1440, 390):
                    contrast_pages = [(where, None)]
                    if width == 1440 and page != 'index.html':   # 八個章節各有自己的底色，桌機寬度下每章都驗一頁
                        contrast_pages += [(f'{chapter}/1＠{width}', f'{chapter}/1.html') for chapter in CHAPTERS]
                    for spot, extra in contrast_pages:
                        if extra:
                            b.goto(base + extra, wait=.8)
                        pairs = b.js(CONTRAST)
                        checked['pairs'] += len(pairs)
                        checked['contrast_pages'] += 1
                        for pair in pairs:
                            if lowest is None or pair['cr'] < lowest['cr']:
                                lowest = dict(pair, where=spot)
                        low += [f'{spot} .{c["cls"]}「{c["t"]}」{c["cr"]}:1（{c["size"]}px）' for c in pairs if c['cr'] < (3 if c['large'] else 4.5)]
                    if len(contrast_pages) > 1:
                        b.goto(base + page, wait=.8)
                if mobile and width == 390:
                    if page == 'index.html':
                        mx, my, _, _ = b.center('.menu-toggle')
                        b.tap(mx, my)
                        time.sleep(.5)
                    targets = b.js(TARGETS)
                    checked['targets'] += len(targets)
                    small += [f'{where}「{t["name"]}」{t["w"]}×{t["h"]}' for t in targets if min(t['h'], t['w']) < (24 if t['pic'] else 44)]
                    if page == 'index.html':
                        b.tap(mx, my)
                        time.sleep(.3)
                if page == 'index.html' or width in (1440, 390):
                    # 整頁截圖會把固定在視窗底部的閱讀列與回頂鈕拍在頁面中段，先收起來以免誤會成版面問題
                    b.js("document.querySelectorAll('.reader-dock, .to-top').forEach(e=>e.style.setProperty('display','none'))")
                    gallery.append((b.shot_full(f'k-{page.split("/")[0].split(".")[0]}-{width}'), f'{page_label}・{label}', f'{width}×{height}' + ('，觸控' if mobile else '')))
        finally:
            b.close()

    record(g, 'K1', '版心對齊', '同一頁裡頁首、主視覺、各區塊與頁尾的內容左右邊緣落在同一條線上（誤差 1px 以內），四種寬度皆然',
           f'檢查 {checked["edges"]} 個區塊邊緣，全部對齊' if not misaligned else f'{len(misaligned)} 處沒對齊：' + brief(misaligned, str), not misaligned)
    record(g, 'K2', '文字對比', '每一段文字與其底色的對比符合 WCAG AA：一般文字至少 4.5:1，大字、圖示與分隔符號至少 3:1（首頁、八個章節各一頁，以及手機寬度的首頁與內頁）',
           (f'{checked["contrast_pages"]} 個畫面共檢查 {checked["pairs"]} 段文字，最低 {lowest["cr"]}:1（{lowest["where"]} .{lowest["cls"]}「{lowest["t"]}」）' if not low else f'{len(low)} 段不足：' + brief(low, str)), not low)
    record(g, 'K3', '沒有孤字', '標題、卡片文字與說明的最後一行不會只剩一個字（四種寬度）',
           f'檢查 {checked["blocks"]} 個文字區塊，沒有孤字' if not orphans else f'{len(orphans)} 處孤字：' + brief(orphans, str, 5), not orphans)
    record(g, 'K4', '文字沒有被裁切或溢出', '沒有文字被容器切掉、超出所在區塊或畫面右緣（四種寬度；刻意以刪節號收尾的單行標籤不算）',
           f'檢查 {checked["text"]} 個含文字的元素，沒有裁切或溢出' if not clipped else f'{len(clipped)} 處：' + brief(clipped, str), not clipped)
    record(g, 'K5', '圖片不放大、不變形', '點陣圖片實際畫出來的大小不超過原圖像素的 1.05 倍（依 object-fit 換算；1 倍螢幕下不會糊），長寬比不被拉扁（四種寬度）',
           f'檢查 {checked["images"]} 張次，沒有放大或變形' if not (soft or squashed) else f'放大 {len(soft)} 張次、變形 {len(squashed)} 張次：' + brief(soft + squashed, str), not (soft or squashed))
    record(g, 'K6', '觸控目標夠大', '手機寬度下，看得到、點得到的獨立按鈕與連結至少 44×44 px（段落裡的行內文字連結、收合中的選單內容不在此限；可放大的照片以照片本身為可點範圍，短邊至少 24 px）',
           f'檢查 {checked["targets"]} 個可點元素，全部至少 44×44' if not small else f'{len(small)} 個偏小：' + brief(small, str, 6), not small)

    b = Browser(str(SHOTS))
    try:
        b.goto(base + 'index.html', wait=1.5)
        b.key('Tab')
        time.sleep(.2)
        rings = []
        for selector in ('.top-nav li:nth-child(2) a', '.btn-primary', '.route-choice', '.mascot-pick', '#chapter-query', '.cards .card', '.foot-links a', '.to-top'):
            ring = b.js(FOCUS % (json.dumps(selector), json.dumps(selector)))
            if ring:
                rings.append(ring)
        weak = [r for r in rings if not r['visible'] or r['style'] == 'none' or r['width'] < 2 or r['cr'] < 3]
        b.scroll_to('.cards', offset=220, wait=.5)
        b.js("document.querySelector('.cards .card:nth-child(2)').focus()")
        time.sleep(.4)
        keep(g, b, 'k7-focus-ring', 'K7　鍵盤焦點落在章節卡 02：紙色目錄上是 2px 墨色外框')
        b.scroll(b.js('document.documentElement.scrollHeight'), wait=.6)
        b.js("document.querySelector('.foot-links a').focus()")
        time.sleep(.4)
        keep(g, b, 'k1-footer', 'K1／K7　頁尾與上方版面對齊；墨色版權頁上的焦點環改用紙色')
        record(g, 'K7', '鍵盤焦點環', '以鍵盤移動焦點時，主選單、按鈕、路線、夥伴、搜尋欄、章節卡、頁尾連結與回頂鈕都有至少 2px 的實線外框，且外框與背景的對比至少 3:1',
               f'檢查 {len(rings)} 種元件：' + '；'.join(f'{r["sel"]} {r["width"]:g}px／{r["cr"]}:1' for r in rings) if not weak else f'{len(weak)} 種不合格：' + brief(weak, lambda r: f'{r["sel"]} 可見={r["visible"]}、{r["style"]} {r["width"]}px、對比 {r["cr"]}:1'), bool(rings) and not weak)
        b.scroll_to('.cards', offset=120, wait=.6)
        keep(g, b, 'k3-cards', 'K3　章節卡：副標在分隔點換行，最後一行不落單')
    finally:
        b.close()

    if not fonts or not fonts['faces']:
        record(g, 'K8', '網頁字型', '標題與直排導言使用 Noto Serif TC（明體）、內文介面使用 Noto Sans TC、章節數字使用 Cormorant Garamond，且確實載入', '這個環境連不到字型服務，無法確認', SKIP)
    else:
        record(g, 'K8', '網頁字型', '標題與直排導言使用 Noto Serif TC（明體）、內文介面使用 Noto Sans TC、章節數字使用 Cormorant Garamond，且確實載入（不是退回系統字型）',
               f'已載入：{"、".join(fonts["loaded"]) or "無"}；標題第一順位 {fonts["head"]}、內文 {fonts["body"]}、直排導言 {fonts["serif"]}、章節數字 {fonts["num"]}',
               all(name in fonts['loaded'] for name in ('Noto Sans TC', 'Noto Serif TC', 'Cormorant Garamond'))
               and (fonts['head'], fonts['body'], fonts['serif'], fonts['num']) == ('Noto Serif TC', 'Noto Sans TC', 'Noto Serif TC', 'Cormorant Garamond'))
    if lowest:
        facts['lowest'] = lowest
        facts['pairs'] = checked['pairs']


# ---------- 報告 ----------
def cell(text):
    return str(text).replace('|', '｜').replace('\n', ' ')


LIMITS = [
    '<b>手感與美感的最終判斷</b>：動畫的速度、彈性、傾斜角度是否舒服，版面是否好看，仍然要靠人實際操作與觀看。K 組只檢查能量化的部分（對齊、對比、孤字、裁切、尺寸、字型）。',
    '<b>其他瀏覽器</b>：只測了桌面版 Chrome。Safari、Firefox、Edge 與實體手機都沒有測。Firefox 不支援跨頁轉場與捲動時間軸，預期會退回一般換頁與由腳本更新的進度環（未實測）。',
    '<b>實體觸控</b>：手機與平板項目是以 Chrome 的裝置模擬執行，不是真機；手指滑動的慣性與吸附手感未測。',
    '<b>圖片在高解析螢幕上的銳利度</b>：K5 只確認 1 倍螢幕下不放大。2015 年的原始照片解析度有限，在 2 倍以上的螢幕會比較柔。',
    '<b>文字對比的量測方式</b>：以文字顏色對底色計算，漸層底取各色標中對比最差的一個。疊在照片或插畫上的文字（例如故事圖上的標籤）只算它自己的底色，不含圖片的影響；滑鼠移上去、按下等狀態的顏色沒有逐一量。',
    '<b>照片燈箱的觸控左右滑</b>（既有功能）沒有重新測試。',
    '<b>截圖</b>僅作為佐證；標示「放慢拍攝」的畫面是把動畫速度降到約 6%（或把轉場拉長到 2.4 秒）才拍得到途中狀態，實際速度下一閃即過。',
]
LIMIT_PERF_RUN = '<b>流暢度</b>：J 組只在這一台電腦、這一個視窗大小下量測，結果會隨硬體與當下負載變動；沒有量測耗電，也沒有在手機上量。慢影格比例是用頁面內的影格計時取得，反映的是主執行緒出格的節奏，不等於螢幕實際呈現的每一格。'
LIMIT_PERF_SKIPPED = '<b>流暢度</b>：這次沒有量測（需加上 <code>--headed</code> 才會開啟使用顯示卡的視窗量測；一般無頭模式不使用顯示卡，數字沒有參考價值）。'


def plain(text):
    import re
    return re.sub(r'<[^>]+>', '', text)


def write_report(started, seconds):
    counts = {status: sum(1 for r in results if r['status'] == status) for status in (PASS, FAIL, ERROR, SKIP)}
    git = lambda *args: subprocess.run(['git', *args], cwd=REPO, capture_output=True, text=True).stdout.strip()
    dirty = [line for line in git('status', '--short').splitlines() if line]
    bad = [r for r in results if r['status'] in (FAIL, ERROR)]
    has_perf = any(key == 'J' for key, _, _ in groups)
    limits = LIMITS[:3] + [LIMIT_PERF_RUN if has_perf else LIMIT_PERF_SKIPPED] + LIMITS[3:]
    head = git('rev-parse', '--short', 'HEAD')
    scope = '2026-12-15 的視覺改版「山海慢讀」（文青風：暖白紙底、明體標題與直排、細線、朱紅圓戳、八個低彩度章節色）、互動層（捲動連動、滑鼠景深、選路線、燈箱縮放、跨頁轉場）、「減少動態效果」的淡化版本，以及版面的視覺品質'
    lines = ['# 互動、質感與視覺品質測試報告', '',
             '> 設計過的版本請開同資料夾的 [index.html](index.html)。這份是純文字版，內容相同。', '',
             f'- **執行時間**：{started:%Y-%m-%d %H:%M}（歷時 {seconds:.0f} 秒）',
             f'- **受測對象**：`2026-remake/`（部署資料夾），目前提交 `{head}`' + (f'，另有 {len(dirty)} 個未提交的變更檔' if dirty else '') + f'；效能對照的「改版前」是提交 `{BASELINE}`',
             f'- **測試範圍**：{scope}，以及可能受影響的既有功能',
             f'- **環境**：{chrome_version()}（無頭模式' + ('；J 組另開看得見的視窗' if has_perf else '') + f'）／{platform.system()} {platform.release()}／Python {platform.python_version()}',
             '- **方法**：`tests/interaction/run_tests.py` 以 Chrome DevTools Protocol 送出真實的滑鼠、滾輪、鍵盤與觸控事件，讀回頁面狀態逐項比對；本報告由該程式產生，數值都是當次實測結果',
             '', '## 總結', '',
             f'共 **{len(results)}** 項：通過 **{counts[PASS]}**、失敗 **{counts[FAIL]}**、錯誤 **{counts[ERROR]}**、略過 **{counts[SKIP]}**。', '']
    if bad:
        lines += ['未通過的項目：', ''] + [f'- **{r["id"]} {r["title"]}**：{cell(r["actual"])}' for r in bad] + ['']
    else:
        lines += ['沒有失敗或錯誤的項目。' + ('略過的項目見下表。' if counts[SKIP] else ''), '']
    lines += ['| 組別 | 項數 | 通過 | 未通過 | 略過 |', '| --- | ---: | ---: | ---: | ---: |']
    for key, title, _ in groups:
        rows = [r for r in results if r['group'] == key]
        lines.append(f'| {key}. {title} | {len(rows)} | {sum(r["status"] == PASS for r in rows)} | {sum(r["status"] in (FAIL, ERROR) for r in rows)} | {sum(r["status"] == SKIP for r in rows)} |')
    lines += ['', '## 逐項結果', '']
    for key, title, note in groups:
        lines += [f'### {key}. {title}', '', note, '', '| 編號 | 項目 | 預期 | 實測 | 結果 |', '| --- | --- | --- | --- | --- |']
        for r in (r for r in results if r['group'] == key):
            mark = r['status'] if r['status'] == PASS else f'**{r["status"]}**'
            lines.append(f'| {r["id"]} | {cell(r["title"])} | {cell(r["expected"])} | {cell(r["actual"])} | {mark} |')
        lines.append('')
        for name, caption in evidence.get(key, []):
            lines += [f'**{caption}**', '', f'![{caption}](shots/{name})', '']
    if gallery:
        lines += ['## 各寬度的版面', ''] + [f'- [{label}（{caption}）](shots/{name})' for name, label, caption in gallery] + ['']
    lines += ['## 沒有涵蓋的部分', '', '這份報告只能證明「在這個環境下照設計運作，且通過列出的量化檢查」，下列事項沒有測到，需要人工確認：', ''] + [f'- {plain(item)}' for item in limits]
    lines += ['', '## 重跑方式', '', '```sh', 'python3 tests/interaction/run_tests.py', '```', '',
              '程式會自行啟動本機伺服器與無頭 Chrome，結束後覆寫 `index.html`、本檔、`results.json` 與 `shots/`。任何一項未通過時，結束代碼為 1。加上 `--render` 則不重跑測試，只用 `results.json` 重新產生報告。', '',
              f'加上 `--headed` 會另外在桌面開看得見的 Chrome 視窗（使用顯示卡）量測流暢度，並從 git 取出提交 `{BASELINE}` 的網站作為「改版前」對照；量測期間請不要遮住或操作該視窗。', '']
    (REPORT / 'REPORT.md').write_text('\n'.join(lines), encoding='utf-8')

    pages = len(['index.html'] + list(SITE.glob('*/[0-9].html')))
    tiles = [('逐頁健檢', str(pages * 3), ' 次載入', f'{pages} 頁 × 桌機、平板、手機三種寬度')]
    if facts.get('lowest'):
        tiles.append(('最低文字對比', f'{facts["lowest"]["cr"]:g}', ' : 1', f'{facts["pairs"]} 段文字中最低的一段；AA 門檻是 4.5 : 1'))
    else:
        tiles.append(('佐證截圖', str(sum(len(v) for v in evidence.values()) + len(gallery)), ' 張', '操作途中的畫面與各寬度整頁截圖'))
    environment = chrome_version().replace('Google Chrome ', 'Chrome ')
    report_html.write_html(
        REPORT / 'index.html', results=results, groups=groups, evidence=evidence, gallery=gallery, perf=perf_rows or None, limits=limits,
        grain=report_html.data_uri(SITE / 'assets/img/grain.webp'), grain_light=report_html.data_uri(SITE / 'assets/img/grain-light.webp'),
        meta=dict(date=f'{started:%Y-%m-%d}', scope_note='視覺改版後的互動、退化情境與視覺品質，含既有功能回歸', facts=tiles,
                  perf_note=f'看得見的視窗、使用顯示卡；「改版前」是提交 {BASELINE}，兩者輪流量 {ROUNDS} 輪取中位數',
                  cells=[('受測對象', f'<code>2026-remake/</code>，提交 <code>{head}</code>' + (f'＋{len(dirty)} 個未提交的變更檔' if dirty else '')),
                         ('執行時間', f'{started:%Y-%m-%d %H:%M}，歷時 {seconds // 60:.0f} 分 {seconds % 60:.0f} 秒'),
                         ('環境', f'{environment}（無頭' + ('；流暢度另開實際視窗' if has_perf else '') + f'）<br>{platform.system()}・Python {platform.python_version()}'),
                         ('方法', '以 DevTools Protocol 送出真實的滑鼠、鍵盤、滾輪與觸控事件，讀回頁面狀態比對')]))
    return counts


def baseline_site():
    """從 git 取出改版前（BASELINE）的 2026-remake/，另開一個伺服器供效能對照。"""
    import tempfile
    folder = tempfile.mkdtemp(prefix='yam-baseline-')
    archive = subprocess.run(['git', 'archive', BASELINE, '2026-remake'], cwd=REPO, capture_output=True)
    if archive.returncode != 0:
        return None, None, folder
    subprocess.run(['tar', '-x', '-C', folder], input=archive.stdout, check=True)
    port = free_port()
    server = subprocess.Popen([sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1'], cwd=os.path.join(folder, '2026-remake'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    return f'http://127.0.0.1:{port}/', server, folder


def render_only():
    """不重跑測試，只用上一次存下來的結果（report/results.json）重新產生報告；調整報告版面時使用。"""
    state = json.loads((REPORT / 'results.json').read_text(encoding='utf-8'))
    results[:] = state['results']
    groups[:] = [tuple(item) for item in state['groups']]
    evidence.clear()
    evidence.update({key: [tuple(item) for item in items] for key, items in state['evidence'].items()})
    gallery[:] = [tuple(item) for item in state['gallery']]
    perf_rows[:] = state['perf']
    facts.clear()
    facts.update(state['facts'])
    counts = write_report(datetime.datetime.fromisoformat(state['started']), state['seconds'])
    print(f'已用 {state["started"][:16]} 的結果重新產生報告：{REPORT / "index.html"}')
    return 1 if counts[FAIL] or counts[ERROR] else 0


def main():
    if '--render' in sys.argv:
        return render_only()
    started = datetime.datetime.now()
    clock = time.time()
    shutil.rmtree(SHOTS, ignore_errors=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    port = free_port()
    server = subprocess.Popen([sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1'], cwd=SITE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}/'
    time.sleep(1.0)
    try:
        run_group('A', '建置與全站健檢', '確認部署版本與來源一致，並把 32 頁在三種寬度下逐頁載入、捲到底。', group_build, base)
        desktop = Browser(str(SHOTS))
        try:
            run_group('B', '首頁：捲動連動', '桌機 1440×900。以程式捲動與滾輪事件驅動，讀回 CSS 變數與計算後的樣式。', group_scroll, desktop, base)
            run_group('C', '首頁：滑鼠互動', '桌機 1440×900，瀏覽器宣告具備滑鼠。以真實的滑鼠移動事件觸發。', group_pointer, desktop, base)
            run_group('D', '首頁：選路線、搜尋與鍵盤', '桌機 1440×900。滑鼠點擊與鍵盤事件。', group_route, desktop, base)
            run_group('E', '照片燈箱（共享元素縮放）', '內頁 yam/2.html（22 張照片）。動畫期間每一格取樣照片的縮放比例。', group_lightbox, desktop, base)
            run_group('I', '內頁既有功能回歸', '確認這次改動沒有弄壞原本的閱讀工具。', group_article, desktop, base)
        finally:
            desktop.close()
        run_group('F', '章節卡到內頁的共享元素轉場', '跨頁 View Transitions。用頁面事件記錄離開時的命名與抵達時轉場是否存在。', group_transition, base)
        run_group('G', '手機（390×844，觸控）', 'Chrome 裝置模擬，以觸控事件操作。', group_mobile, base)
        run_group('H', '無障礙與退化情境', '減少動態效果、停用 JavaScript、列印樣式與報讀內容。', group_fallback, base)
        run_group('K', '視覺品質', '把「好不好看」裡能量化的部分寫成檢查：首頁與內頁在 1440、1024、768、390 四種寬度下的對齊、對比、孤字、裁切、圖片與觸控尺寸，以及鍵盤焦點環與字型。以「減少動態效果」載入，版面與顏色和完整動態相同、量測較穩定。', group_visual, base)
        if '--headed' in sys.argv:
            old_site, old_server, old_folder = baseline_site()
            try:
                run_group('J', '流暢度（實際視窗）',
                          f'在桌面開啟一般的 Chrome 視窗，用 requestAnimationFrame 記錄每一格的間隔；60 Hz 螢幕的理想值是 16.7 ms，超過 {SLOW_MS} ms 算一個慢影格。'
                          f'每個情境與改版前（提交 {BASELINE}）輪流量 {ROUNDS} 輪、取中位數比較，並分別強制「減少動態」與「完整動態」兩種模式，不受這台電腦的系統設定影響。',
                          group_perf, base, old_site)
            finally:
                if old_server:
                    old_server.terminate()
                shutil.rmtree(old_folder, ignore_errors=True)
    finally:
        server.terminate()
    order = {key: i for i, (key, _, _) in enumerate(sorted(groups))}
    groups.sort()
    results.sort(key=lambda r: order[r['group']])
    seconds = time.time() - clock
    (REPORT / 'results.json').write_text(json.dumps(dict(started=started.isoformat(), seconds=seconds, results=results, groups=groups, evidence=evidence, gallery=gallery, perf=perf_rows, facts=facts),
                                                    ensure_ascii=False, indent=1), encoding='utf-8')
    counts = write_report(started, seconds)
    print(f'\n共 {len(results)} 項：通過 {counts[PASS]}、失敗 {counts[FAIL]}、錯誤 {counts[ERROR]}、略過 {counts[SKIP]}')
    print(f'報告：{REPORT / "index.html"}（純文字版 {REPORT / "REPORT.md"}）')
    return 1 if counts[FAIL] or counts[ERROR] else 0


if __name__ == '__main__':
    sys.exit(main())
