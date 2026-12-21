# 새로고침 재고관리 → 플로우(실장님 재고방) 변동 알림 (재고관리 Ver 0.43, 2026-12-21)
# GitHub Actions 가 몇 분마다 돌립니다. 재고관리 기록(logs)과 야적장 기록(settings/palletYard)에서
# 지난번에 보낸 뒤 새로 생긴 변동만 모아 플로우에 글 하나로 올립니다. 보낸 자리는 flow/state.json 에 남깁니다.
# 필요한 비밀값(깃허브 Settings > Secrets and variables > Actions):
#   FLOW_API_KEY (플로우 OPEN API 키), FLOW_BOT_ID (알림봇 ID, 이메일 모양),
#   FLOW_PROJECT_ID (실장님 재고방 프로젝트 번호, 여러 곳이면 쉼표로: 123,456)
#   FLOW_NOTIFY_IDS (Ver 0.44, 대표님 등 사람에게 알림봇 메시지로 보낼 때 구성원 아이디, 쉼표로 여러 명)
#   FLOW_ROOM_ID + FLOW_REGISTER_ID (채팅방에 올릴 때, 쉼표로 여러 방)
import json, os, sys, urllib.request, datetime

FS = 'https://firestore.googleapis.com/v1/projects/serogochim-inventory/databases/(default)/documents'
KEY = 'AIzaSyCNpACKBrRc4e0aZcy4yindQPIHSMcOp50'  # 재고관리 화면에 이미 공개된 읽기용 주소 키
KST = datetime.timezone(datetime.timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, 'state.json')
SKIP = ('[야적장] 야적장 위로 올림', '[야적장] 야적장 아래로 내림', '[이름 변경]')

def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers=headers or {'Content-Type': 'application/json'},
                                 method='POST' if data is not None else 'GET')
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def kst(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, KST)

def hm(ms):
    t = kst(ms); h = t.hour
    return ('오전' if h < 12 else '오후') + ' %02d시 %02d분 %02d초' % (h % 12 or 12, t.minute, t.second)

def logs_since(ms):
    since = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    q = {'structuredQuery': {'from': [{'collectionId': 'logs'}],
         'where': {'fieldFilter': {'field': {'fieldPath': 'createdAt'}, 'op': 'GREATER_THAN', 'value': {'timestampValue': since}}},
         'orderBy': [{'field': {'fieldPath': 'createdAt'}, 'direction': 'ASCENDING'}], 'limit': 500}}
    out = []
    for r in http(FS + ':runQuery?key=' + KEY, q):
        d = r.get('document')
        if not d: continue
        f = d['fields']; ts = f.get('createdAt', {}).get('timestampValue')
        if not ts: continue
        t = datetime.datetime.fromisoformat(ts.replace('Z', '+00:00'))
        m = f.get('message', {}).get('stringValue', '')
        if m.startswith(SKIP): continue
        out.append({'t': int(t.timestamp() * 1000), 'by': f.get('author', {}).get('stringValue', ''), 'msg': m})
    return out

def cname(k):
    try:
        s, n, lv = k.split('-'); return '%s구역 %s번 %s' % (s, n, '위(2단)' if lv == 'U' else '아래(1단)')
    except Exception: return k

def vt(v):
    if not v: return '빈칸'
    d = str(v.get('d') or ''); d = d[2:] if len(d) >= 8 and d[:2] == '20' else d
    return (v.get('no') or '?') + (' ' + d if d else '')

def yard_since(ms):
    d = http(FS + '/settings/palletYard?key=' + KEY)
    D = json.loads(d['fields']['json']['stringValue'])
    out = []
    for l in D.get('log', []):
        if l.get('t', 0) <= ms or not l.get('c'): continue
        a = l.get('a'); c = cname(l['c'])
        if a == 'add': m = '[야적장 넣음] %s ← %s' % (c, vt(l.get('to')))
        elif a == 'edit': m = '[야적장 고침] %s: %s → %s' % (c, vt(l.get('from')), vt(l.get('to')))
        elif a == 'del':
            if l.get('dest'): continue  # 다른 창고로 보낸 것은 재고관리 기록([야적장 → ...])에 이미 나옴
            m = '[야적장 비움] %s: %s' % (c, vt(l.get('from')))
        elif a == 'move': m = '[야적장 칸 옮김] %s → %s' % (c, cname(l.get('to') or ''))
        elif a == 'undo': m = '[야적장 되돌리기] %s → %s' % (c, vt(l.get('v') or l.get('to')))
        else: continue
        out.append({'t': l['t'], 'by': l.get('by', ''), 'msg': m})
    return out

def main():
    env = os.environ
    st = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if not st.get('since'):  # 처음: 오늘(한국 시각 0시)부터
        st['since'] = int(datetime.datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    since = st['since']
    items = sorted(logs_since(since) + yard_since(since), key=lambda x: x['t'])
    if not items:
        print('새 변동 없음'); return
    if not env.get('FLOW_API_KEY') or not (env.get('FLOW_PROJECT_ID') or env.get('FLOW_NOTIFY_IDS') or env.get('FLOW_ROOM_ID')):
        print('플로우 비밀값이 아직 없어 보내지 않음 (%d건 대기)' % len(items)); return
    last = items[-1]['t']
    lines = ['%s · %s · %s' % (hm(x['t']), x['by'] or '이름없음', x['msg']) for x in items]
    day = kst(items[0]['t']); title = '재고 변동 %d건 · %d월 %d일 %s' % (len(items), day.month, day.day, hm(last))
    body = '\n'.join(lines) + '\n\n새로고침 재고관리: https://ds4eqm-lgtm.github.io/inventory/'
    chunks, cur = [], ''
    for ln in body.split('\n'):
        if len(cur) + len(ln) + 1 > 9000: chunks.append(cur); cur = ''
        cur += ln + '\n'
    chunks.append(cur)
    h = {'Content-Type': 'application/json', 'x-flow-api-key': env['FLOW_API_KEY']}
    ids = lambda k: [x.strip() for x in (env.get(k) or '').split(',') if x.strip()]
    bot = env.get('FLOW_BOT_ID', '')
    fails = 0
    for i, ch in enumerate(chunks):
        t = title + (' (%d/%d)' % (i + 1, len(chunks)) if len(chunks) > 1 else '')
        sends = [('프로젝트 ' + p, 'https://api.flow.team/v1/bots/%s/posts' % bot, {'projectId': p, 'title': t, 'contents': ch.strip()}) for p in ids('FLOW_PROJECT_ID')]
        sends += [('사람 ' + u, 'https://api.flow.team/v1/bots/%s/notifications' % bot, {'receiverId': u, 'title': t, 'contents': ch.strip(), 'url': 'https://ds4eqm-lgtm.github.io/inventory/'}) for u in ids('FLOW_NOTIFY_IDS')]
        sends += [('채팅방 ' + rm, 'https://api.flow.team/v1/chats/%s/messages' % rm, {'registerId': env.get('FLOW_REGISTER_ID') or bot, 'contents': t + '\n' + ch.strip()}) for rm in ids('FLOW_ROOM_ID')]
        for name, url, body in sends:
            try:
                r = http(url, body, h); ok = (r.get('response') or r).get('success')
            except Exception as e:
                r = {'error': str(e)}; ok = False
            print(name, '보냄' if ok else '실패', json.dumps(r, ensure_ascii=False)[:300])
            if not ok: fails += 1
    if fails and fails == len(chunks) * len(sends): sys.exit(1)  # 모두 실패하면 다음에 다시 보냄
    st['since'] = last; st['sent'] = st.get('sent', 0) + len(items)
    json.dump(st, open(STATE, 'w'), ensure_ascii=False)

if __name__ == '__main__':
    main()
