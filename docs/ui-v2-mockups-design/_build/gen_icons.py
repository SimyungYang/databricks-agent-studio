import sys, re, json, xml.etree.ElementTree as ET
SRC = sys.argv[1]; OUT = sys.argv[2]
MAP = {
 'activity':'ChartLine','admin':'UserShield','agent':'Robot','alert':'Warning','approval':'Checklist','archive':'Backup',
 'arrow-right':'ArrowRight','auto-find':'SearchData','bell':'Notification','book':'Book','calc':'Numbers','calendar':'Calendar',
 'chart':'BarChart','chat':'SpeechBubble','check':'Check','chevron-down':'ChevronDown','chevron-left':'ChevronLeft',
 'chevron-right':'ChevronRight','chevron-up':'ChevronUp','clock':'Clock','close':'Close','cloud':'Cloud','code':'Code',
 'command':'Command','connector':'Connect','copy':'Copy','cost':'Dollar','dataset':'Data','doc':'FileDocument',
 'download':'Download','edit':'Pencil','error':'XCircle','external':'NewWindow','eye':'Visible','eye-off':'VisibleOff',
 'feedback':'SpeechBubbleStar','file-search':'SearchData','filter':'Filter','flow':'Workflows','folder':'Folder','git':'Branch',
 'globe':'Globe','grid':'Grid','guard':'ShieldCheck','hand':'UserCircle','help':'QuestionMark','history':'History','home':'Home',
 'hub':'Storefront','inbox':'Clipboard','info':'Info','instructions':'RichText','key':'Key','knowledge':'Books','layers':'Layer',
 'link':'Link','list':'List','loading':'Loading','lock':'Lock','logout':'ArrowOver','mail':'Mail','memory':'Lightbulb','menu':'Menu',
 'minus':'Dash','model':'Models','moon':'Moon','more':'OverflowHorizontal','pause':'Pause','pending':'CircleOutline','pin':'Pin',
 'play':'Play','plug':'Plug','plus':'Plus','project':'Briefcase','publish':'Rocket','quality':'Speedometer','refresh':'Refresh',
 'route':'Fork','search':'Search','send':'Send','server':'Chip','settings':'Gear','shield':'Shield','shield-off':'ShieldOff',
 'skill':'Sparkle','sort':'SortUnsorted','sparkles':'SparkleDouble','star':'Star','stop':'Stop','subagent':'DAG','success':'CheckCircle',
 'sun':'Sun','table':'Table','tag':'Tag','target':'Target','template':'FileNew','term':'Tag','test':'Beaker','thumbs-down':'ThumbsDown',
 'thumbs-up':'ThumbsUp','tool':'Wrench','trace':'Tree','trash':'Trash','unlock':'LockUnlocked','upload':'Upload','user':'User',
 'users':'UserGroup','wand':'PencilSparkle','megaphone':'Megaphone','sidebar':'SidebarCollapse','genie':'GenieCode','workspace':'Workspaces',
}
NS = '{http://www.w3.org/2000/svg}'
CAMEL = {'fill-rule':'fillRule','clip-rule':'clipRule','stroke-width':'strokeWidth','stroke-linecap':'strokeLinecap','stroke-linejoin':'strokeLinejoin'}
SHAPES = {'path','rect','circle','line','ellipse','polygon','polyline'}
out = {}; skipped = []
for k, name in MAP.items():
    f = f'{SRC}/{name}Icon.svg'
    root = ET.parse(f).getroot()
    vx, vy, vw, vh = [float(x) for x in root.get('viewBox').split()]
    sc = 24 / max(vw, vh); tx = (24 - vw * sc) / 2 - vx * sc; ty = (24 - vh * sc) / 2 - vy * sc
    TR = (f'translate({tx:g} {ty:g}) ' if (tx or ty) else '') + f'scale({sc:g})' if sc != 1 or tx or ty else None
    nodes = []; bad = False
    def walk(el):
        global bad
        for c in el:
            t = c.tag.replace(NS, '')
            if t in ('defs', 'clipPath', 'mask'): continue
            if t == 'g':
                if c.get('transform') or c.get('mask'): bad = True
                walk(c); continue
            if t not in SHAPES: bad = True; continue
            a = {}
            for ak, av in c.attrib.items():
                ak = CAMEL.get(ak, ak)
                if ak in ('clip-path', 'mask'): continue
                if ak == 'fill' and av != 'none': av = 'currentColor'
                if ak == 'stroke' and av != 'none': av = 'currentColor'
                a[ak] = av
            if 'fill' not in a: a['fill'] = 'currentColor'
            if 'stroke' not in a: a['stroke'] = 'none'
            elif a['stroke'] == 'currentColor': a.setdefault('strokeWidth', '1.5'); a['vectorEffect'] = 'non-scaling-stroke'
            if TR: a['transform'] = TR
            nodes.append([t, a])
    walk(root)
    if bad or not nodes: skipped.append((k, name)); continue
    out[k] = nodes
src = {k: v + 'Icon' for k, v in MAP.items() if k in out}
js = ('// Agent Studio 아이콘 — Databricks 콘솔 아이콘 (@databricks/design-system 2.0.19 dist/assets/icons, ISC). 16 격자 채움 도형을 24 격자로 1.5배\n'
      '// 재생성: python3 gen.py <package>/dist/assets/icons icons.js  (T54, 2026-12-11) · 이전 lucide 세트 대응: apps/shell/frontend/src/shared/theme/icons.tsx\n'
      'window.AS_ICONS = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n'
      'window.AS_ICON_SRC = ' + json.dumps(src, separators=(',', ':')) + ';\n')
open(OUT, 'w').write(js)
print(len(out), 'icons; skipped', skipped)
