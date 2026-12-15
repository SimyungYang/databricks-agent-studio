"""목업 index.html 에서 onClick 이 토스트(say · toast)만 부르는 단추 · 링크를 뽑는다.

쓰는 법: python3 scripts/ui_toast_inventory.py docs/ui-v2-mockups/index.html [결과.json]
판정: 핸들러 문장이 토스트 호출 + (stopPropagation · close() · setX(null|false)) 뿐이면 토스트 단독.
      ask({ done }) / form({ done }) 처럼 onOk 없이 토스트만 남기는 창도 포함.
결과: 줄 · 컴포넌트 · 화면(라우트) · 단추 글자 · 토스트 문구 · 동작 종류. 문서: docs/ui-toast-inventory.md
"""
import re, json, sys
SRC = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else '/tmp/ui_toast_inventory.json'
src = open(SRC, encoding='utf-8').read()
lines = src.split('\n')
# line offsets
offs = [0]
for l in lines: offs.append(offs[-1] + len(l) + 1)
import bisect
def lineno(pos): return bisect.bisect_right(offs, pos)

def match_brace(s, i):
    """s[i] == '{' ; return index of matching '}' handling strings/template literals."""
    depth = 0; j = i; n = len(s)
    while j < n:
        c = s[j]
        if c in '\'"':
            q = c; j += 1
            while j < n and s[j] != q:
                if s[j] == '\\': j += 1
                if s[j] == '\n': break
                j += 1
        elif c == '`':
            j += 1
            while j < n and s[j] != '`':
                if s[j] == '\\': j += 1
                elif s[j] == '$' and j+1 < n and s[j+1] == '{':
                    j = match_brace(s, j+1)
                j += 1
        elif c == '{': depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0: return j
        j += 1
    return -1

def split_top(s, sep=';'):
    out = []; depth = 0; cur = ''; j = 0; n = len(s)
    while j < n:
        c = s[j]
        if c in '\'"`':
            q = c; k = j + 1
            while k < n and s[k] != q:
                if s[k] == '\\': k += 1
                k += 1
            cur += s[j:k+1]; j = k + 1; continue
        if c in '({[': depth += 1
        elif c in ')}]': depth -= 1
        if c == sep and depth == 0:
            out.append(cur); cur = ''
        else: cur += c
        j += 1
    out.append(cur)
    return [x.strip() for x in out if x.strip()]

# top-level definitions (component / const)
defs = []
for i, l in enumerate(lines, 1):
    m = re.match(r'^(?:function\s+([A-Za-z_$][\w$]*)|const\s+([A-Za-z_$][\w$]*)\s*=)', l)
    if m: defs.append((i, m.group(1) or m.group(2)))
def enclosing(ln):
    k = bisect.bisect_right([d[0] for d in defs], ln) - 1
    return defs[k][1] if k >= 0 else '?'

TOAST_RE = re.compile(r'^(?:return\s+)?(?:toast\s*&&\s*)?(?:say|toast|window\.__toast)\s*\(')
NOOP_RE = re.compile(r'^(?:e|ev)\.(?:stopPropagation|preventDefault)\(\)$')
CLOSE_RE = re.compile(r'^(?:close|onClose|done)\(\)$|^set[A-Z]\w*\((?:null|false|\'\'|""|0)\)$')

def strip_arrow(h):
    h = h.strip()
    m = re.match(r'^(?:async\s*)?(?:\(\s*[\w,\s]*\)|[\w$]+)\s*=>\s*', h)
    if not m: return None
    body = h[m.end():].strip()
    if body.startswith('{') and match_brace(body, 0) == len(body) - 1:
        body = body[1:-1]
    return body

def lit_text(arg):
    # join string literal pieces, replace expressions by …
    parts = re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"|`((?:[^`\\]|\\.)*)`", arg)
    t = ''
    pieces = re.split(r"('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`\\]|\\.)*`)", arg)
    for p in pieces:
        if p and p[0] in '\'"`': t += re.sub(r'\$\{[^}]*\}', '…', p[1:-1])
        elif p.strip(' +()'): t += '…'
    t = re.sub(r'(…\s*)+', '…', t)
    return t.strip()

def toast_msgs(body):
    out = []
    for m in re.finditer(r'(?:say|toast|__toast)\s*\(', body):
        i = m.end() - 1; depth = 0; j = i
        while j < len(body):
            c = body[j]
            if c in '\'"`':
                q = c; j += 1
                while j < len(body) and body[j] != q:
                    if body[j] == '\\': j += 1
                    j += 1
            elif c == '(': depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0: break
            j += 1
        out.append(lit_text(body[i+1:j]))
    return out

def classify(body):
    if body is None: return None
    sts = split_top(body)
    if not sts: return None
    # handle single conditional expression a ? b : c -> skip
    kinds = []
    for s in sts:
        if TOAST_RE.match(s) and s.count('(') >= 1:
            # ensure the toast call is the whole statement
            kinds.append('T')
        elif NOOP_RE.match(s): kinds.append('N')
        elif CLOSE_RE.match(s): kinds.append('C')
        else: kinds.append('X')
    if 'X' in kinds or 'T' not in kinds: 
        # ask({ ... done }) without onOk
        if len(sts) - kinds.count('N') - kinds.count('C') == 1:
            s = [x for x, k in zip(sts, kinds) if k == 'X']
            if len(s) == 1 and re.match(r'^(?:ask|form)\(\{', s[0]) and 'done:' in s[0] and not re.search(r'\bon(?:Ok|Save|Submit|Done)\s*:', s[0]):
                return 'ask'
        return None
    return 'close+toast' if 'C' in kinds else 'toast'

def tag_info(pos):
    # find '<tag' start before pos
    k = src.rfind('<', 0, pos)
    while k > 0 and not re.match(r'<[A-Za-z]', src[k:k+2]): k = src.rfind('<', 0, k)
    tm = re.match(r'<([A-Za-z][\w.]*)', src[k:])
    tag = tm.group(1) if tm else '?'
    return k, tag

def tag_end(k):
    # scan from k to the end of opening tag '>' skipping {...}
    j = k
    while j < len(src):
        c = src[j]
        if c == '{': j = match_brace(src, j)
        elif c in '\'"':
            q = c; j += 1
            while src[j] != q: j += 1
        elif c == '>': return j
        j += 1
    return -1

def inner_text(k, tag):
    e = tag_end(k)
    if e < 0 or src[e-1] == '/':
        return ''
    # take content until matching close tag for simple cases
    close = src.find('</' + tag + '>', e)
    if close < 0 or close - e > 1500: close = e + 300
    txt = src[e+1:close]
    # remove nested JSX expr that are icons / keep string literals in braces
    txt = re.sub(r'<I [^>]*/>', '', txt)
    def br(m):
        inner = m.group(0)[1:-1]
        lits = re.findall(r"'([^']*)'", inner)
        return ('[' + '|'.join(lits)[:40] + ']') if lits and len(inner) < 200 else '…'
    # simple expression replacement (non-nested)
    for _ in range(3): txt = re.sub(r'\{[^{}]*\}', br, txt)
    txt = re.sub(r'<[^>]*>', ' ', txt)
    txt = re.sub(r'\s+', ' ', txt).strip()
    return txt[:60]

def attr(k, name):
    e = tag_end(k)
    seg = src[k:e]
    m = re.search(name + r'="([^"]*)"', seg)
    if m: return m.group(1)
    m = re.search(name + r"=\{'([^']*)'\}", seg)
    return m.group(1) if m else ''

rows = []
for m in re.finditer(r'\bonClick=\{', src):
    b = m.end() - 1
    e = match_brace(src, b)
    h = src[b+1:e]
    body = strip_arrow(h)
    kind = classify(body)
    if not kind: continue
    k, tag = tag_info(m.start())
    ln = lineno(m.start())
    label = inner_text(k, tag) or attr(k, 'title') or attr(k, 'aria-label')
    msgs = toast_msgs(body)
    if kind == 'ask':
        mm = re.search(r"done:\s*('(?:[^'\\]|\\.)*'|\"[^\"]*\")", body)
        msgs = [lit_text(mm.group(1))] if mm else ['(동적)']
    rows.append(dict(line=ln, comp=enclosing(ln), tag=tag, cls=attr(k, 'className'), label=label, kind=kind, msg=' / '.join(msgs)))

# --- component parent graph for routes
comp_names = set(d[1] for d in defs)
parents = {}
for i, l in enumerate(lines, 1):
    for mm in re.finditer(r'<([A-Z][\w]*)\b', l):
        c = mm.group(1)
        if c in comp_names:
            p = enclosing(i)
            if p != c: parents.setdefault(c, set()).add(p)
    for mm in re.finditer(r'\bK=\{(K_\w+)\}', l):
        pass
json.dump(dict(rows=rows, parents={k: sorted(v) for k, v in parents.items()}), open(OUT, 'w'), ensure_ascii=False, indent=1)
from collections import Counter
print(len(rows), Counter(r['kind'] for r in rows))


# ---- 화면(라우트) 붙이기
d = json.load(open(OUT))
par = d['parents']
# add K_ const references: K={K_X}
lines = src.split('\n')
import bisect
defs=[]
for i,l in enumerate(lines,1):
    m=re.match(r'^(?:function\s+([A-Za-z_$][\w$]*)|const\s+([A-Za-z_$][\w$]*)\s*=)', l)
    if m: defs.append((i,m.group(1) or m.group(2)))
ds=[x[0] for x in defs]
enc=lambda ln: defs[bisect.bisect_right(ds,ln)-1][1]
for i,l in enumerate(lines,1):
    for m in re.finditer(r'\b(K_[A-Z0-9_]+)\b', l):
        p=enc(i)
        if p!=m.group(1): par.setdefault(m.group(1),[]); 
        if p!=m.group(1) and p not in par[m.group(1)]: par[m.group(1)].append(p)
ROOT = {
 'HubDetail':'#/hub/:id','HubList':'#/hub','AgentsList':'#/agents','NewAgentStart':'#/new','NewTemplate':'#/new/template',
 'TemplateDetail':'#/new/templates/:id','TemplatesGallery':'#/new/templates','NewSkill':'#/new/skill','NewCode':'#/new/code',
 'TeamStart':'#/new/team','GraphBuilder':'#/new/graph','ComposeBuilder':'#/new/compose','NewBuild':'#/new/build',
 'OpsDash':'#/dashboard','MenuEdit':'#/menu-edit','SkillNew':'#/skills/new','SkillDetail':'#/skills/:id','SkillsList':'#/skills',
 'KnowledgeNew':'#/knowledge/new','PreparedDetail':'#/knowledge/:id (준비 데이터)','KnowledgeDetail':'#/knowledge/:id','KnowledgeList':'#/knowledge',
 'Playground':'#/playground','ExtNew':'#/connections/external/new','ExtDetail':'#/connections/external/:id','ExtList':'#/connections/external',
 'CredentialNew':'#/connections/new?kind=cred','ConnectionNew':'#/connections/new','CredentialDetail':'#/connections/cred-:id','ConnectionDetail':'#/connections/:id',
 'ConnectionsList':'#/connections','ProjectNew':'#/projects/new','ProjectDetail':'#/projects/:id','ProjectsList':'#/projects',
 'CallSummary':'#/me/calls/:id','CallsList':'#/me/calls','MyConnDetail':'#/me/…/:id','MyConns':'#/me','Home':'#/home',
 'Topbar':'공용 · 위 막대','Sidebar':'공용 · 왼쪽 메뉴','Inbox':'공용 · 작업함 서랍','AiPanel':'공용 · AI 도우미 창',
 'CompMap':'#/agents/:id/map','Build':'#/agents/:id/build','LongRunWork':'#/agents/:id/work','Flow':'#/agents/:id/flow','Quality':'#/agents/:id/quality',
 'Activity':'#/agents/:id/activity','Access':'#/agents/:id/access','AgentCode':'#/agents/:id/code','Settings':'#/agents/:id/settings','Publish':'#/agents/:id/publish',
 'AgentDetail':'#/agents/:id',
}
for l in src.split('\n'):
    for m in re.finditer(r"sec === '([a-z]+)' && <([A-Za-z]+)(?: K=\{(K_[A-Z]+)\})?", l):
        ROOT[m.group(3) or m.group(2)] = '#/admin/' + m.group(1)
def roots(c, seen=None):
    seen = seen or set(); out=[]; q=[(c,[c])]
    while q:
        x,path=q.pop(0)
        if x in ROOT: out.append((ROOT[x],path)); continue
        for p in par.get(x,[]):
            if p not in seen: seen.add(p); q.append((p,path+[p]))
    return out
for r in d['rows']:
    rs = roots(r['comp'])
    uniq=[]
    for a,_ in rs:
        if a not in uniq: uniq.append(a)
    r['route'] = ' · '.join(uniq[:3]) + (' 외 %d' % (len(uniq)-3) if len(uniq)>3 else '') if uniq else '(미사용/공용)'
json.dump(d, open(OUT, 'w'), ensure_ascii=False, indent=1)
print('저장:', OUT)
