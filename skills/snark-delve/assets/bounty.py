"""The Delve — the bounty board: which PR to delve next, and what became of the last ones.

GitHub can hide what you have reviewed, but not say that it has changed since.
This sorts every open PR of a repo by what it needs from the player:

  open      a delve of it is underway
  moved     it was reviewed, and there are new commits, or they were asked again
  new       never reviewed
  waiting   reviewed, and nothing has happened since

GitHub's side takes seconds to fetch, so it is kept in <home>/bounty/<repo>.json:
the page shows that at once, and a thread brings it up to date. Ours is read from
the boards every time. Nothing here writes to GitHub.
"""
import calendar, concurrent.futures, glob, json, os, re, threading, time

import board as B
import campaign
import cave
import delve
import heroes
import keeper
import visits

FRESH = 2 * 60                   # seconds before the page asks GitHub again by itself
PAGES = 20                       # of answers from GitHub: 2000 open PRs, 1000 with their checks
BUSY, TRIED, WRONG = set(), {}, {}      # repos being fetched; when we last tried; what went wrong
LOCK, DIGGING = threading.Lock(), threading.Lock()
VERDICT = {'APPROVE': 'APPROVED', 'REQUEST_CHANGES': 'CHANGES_REQUESTED', 'COMMENT': 'COMMENTED'}

OPEN = '''query($o:String!,$n:String!,$me:String!,$after:String){repository(owner:$o,name:$n){defaultBranchRef{name}
pullRequests(states:OPEN,first:100,after:$after,orderBy:{field:UPDATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor} nodes{
id number title url isDraft updatedAt additions deletions headRefOid headRefName baseRefName isCrossRepository author{login}
labels(first:20){nodes{name color}} reviewRequests(first:20){nodes{requestedReviewer{... on User{login}}}}
reviews(author:$me,last:20){nodes{databaseId state submittedAt body commit{oid}}}}}}}'''
CHECKS = '''query($o:String!,$n:String!,$after:String){repository(owner:$o,name:$n){
pullRequests(states:OPEN,first:50,after:$after,orderBy:{field:UPDATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor} nodes{
number commits(last:1){nodes{commit{statusCheckRollup{state}}}}}}}}'''
THREADS = 'p%d:node(id:"%s"){... on PullRequest{number reviewThreads(first:100){nodes{isResolved comments(first:1){nodes{author{login}}} last:comments(last:1){nodes{author{login}}}}}}}'
PAST = 'p%d:pullRequest(number:%d){number state reviews(author:"%s",last:50){nodes{databaseId state}}}'


# ---------------------------------------------------------------- ours: the boards
def boards():
    """{session id: board}, without the ones that go while we look."""
    out = {}
    for sid in delve.ids():
        try:
            out[sid] = B.load(delve.board_path(sid))
        except (OSError, ValueError):
            pass
    return out


def own(st):
    """Did the player write it? Boards from before the training grounds do not say, but the list of open PRs knows who they are."""
    pr = st['pr']
    return pr['own'] if 'own' in pr else bool(pr.get('author')) and pr['author'] == (read(pr.get('repo') or '') or {}).get('me')


def repos(every):
    """{repo: a clone of it}, the one played last first. A repo is known once it has been delved."""
    out = {}
    for st in sorted(every.values(), key=lambda st: -st.get('at', 0)):
        pr = st['pr']
        if pr.get('repo') and pr['repo'] not in out and os.path.isdir(pr.get('clone') or ''):
            out[pr['repo']] = pr['clone']
    return out


# ---------------------------------------------------------------- GitHub's side
def path(repo):
    return os.path.join(delve.home(), 'bounty', repo.replace('/', '-').lower() + '.json')


def read(repo):
    def go():
        with open(path(repo), encoding='utf-8') as fh:
            return json.load(fh)
    try:
        return B._retry(go)
    except (OSError, ValueError):
        return None


def write(repo, got):
    os.makedirs(os.path.dirname(path(repo)), exist_ok=True)
    tmp = '%s.%d.tmp' % (path(repo), os.getpid())
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(got, fh)
    B._retry(lambda: os.replace(tmp, path(repo)))


def ask(query, **what):
    args = [x for k, v in what.items() if v for x in ('-f', '%s=%s' % (k, v))]
    return json.loads(delve.run('gh', 'api', 'graphql', '-f', 'query=' + query, *args))['data']


def pages(query, repo, **what):
    """Every open PR, and the repo they are in."""
    owner, name = repo.split('/')
    out, after = [], None
    for _ in range(PAGES):
        r = ask(query, o=owner, n=name, after=after, **what)['repository']
        out += r['pullRequests']['nodes']
        info = r['pullRequests']['pageInfo']
        if not info['hasNextPage']:
            break
        after = info['endCursor']
    return out, r


def when(iso):
    return calendar.timegm(time.strptime(iso, '%Y-%m-%dT%H:%M:%SZ')) if iso else 0


def login(x):
    return ((x or {}).get('author') or {}).get('login')


def fetch(repo, every):
    """GitHub's side of the page, in as few questions as it takes."""
    old = read(repo) or {}
    me = ask('query{viewer{login}}')['viewer']['login']
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        checks = pool.submit(pages, CHECKS, repo)
        prs, r = pages(OPEN, repo, me=me)
        mine = [p for p in prs if p['reviews']['nodes'] and login(p) != me]
        threads = {}
        for i in range(0, len(mine), 50):
            got = ask('query{%s}' % ' '.join(THREADS % (k, p['id']) for k, p in enumerate(mine[i:i + 50])))
            for p in filter(None, got.values()):
                ts = [t for t in p['reviewThreads']['nodes'] if t['comments']['nodes'] and login(t['comments']['nodes'][0]) == me]
                threads[p['number']] = {'all': len(ts), 'resolved': sum(t['isResolved'] for t in ts), 'answered': sum(
                    not t['isResolved'] and login(t['last']['nodes'][0]) != me for t in ts)}
        ci = {p['number']: ((p['commits']['nodes'] or [{'commit': {}}])[0]['commit'].get('statusCheckRollup') or {}).get('state') for p in checks.result()[0]}
        out = {'me': me, 'at': time.time(), 'main': (r.get('defaultBranchRef') or {}).get('name'), 'since': old.get('since', {}),
               'past': past(repo, me, every, {p['number'] for p in prs}, old.get('past', {})), 'prs': [{
                   'number': p['number'], 'title': p['title'], 'url': p['url'], 'author': login(p) or 'ghost', 'draft': p['isDraft'], 'at': when(p['updatedAt']),
                   'adds': p['additions'], 'dels': p['deletions'], 'head': p['headRefOid'], 'branch': None if p['isCrossRepository'] else p['headRefName'],
                   'base': p['baseRefName'], 'labels': [[x['name'], x['color']] for x in p['labels']['nodes']], 'ci': ci.get(p['number']),
                   'asked': any((x['requestedReviewer'] or {}).get('login') == me for x in p['reviewRequests']['nodes']),
                   'threads': threads.get(p['number']),
                   'reviews': [{'id': x['databaseId'], 'v': x['state'], 'at': when(x['submittedAt']), 'head': (x['commit'] or {}).get('oid'), 'body': bool(x['body'].strip())}
                               for x in p['reviews']['nodes'] if x['state'] != 'PENDING' and login(p) != me]}      # on their own PR, those are only replies
                    for p in prs]}
        write(repo, out)
        # only the diff can tell a fix from a rebase, and that is one more question for each
        todo = {}
        for p in out['prs']:
            sid, st = board_of(repo, p['number'], every)
            s = saw(p, st)
            if s and s['head'] != p['head'] and st and st['pr'].get('head') == s['head']:
                key = span(p, s)
                todo[key] = pool.submit(since, repo, p['number'], st) if out['since'].get(key) is None else None
        out['since'] = {k: f.result() if f else out['since'][k] for k, f in todo.items()}
        write(repo, out)


def span(p, s):
    return '%d %s..%s' % (p['number'], s['head'], p['head'])


def since(repo, number, st):
    """How many files the PR itself changed since that delve. 0: only the branch under it moved. None: cannot tell."""
    now, _ = cave.parse_diff(cave.sh(['gh', 'pr', 'diff', str(number), '--repo', repo]))
    if not now:
        return None
    files, dropped = visits.changed(st['files'], now)
    return len(files) + len(dropped)


def past(repo, me, every, still_open, old):
    """What became of the PRs we delved that are no longer in the list, and what we said about them."""
    want = {st['pr']['number'] for st in every.values() if st['pr'].get('repo') == repo and st['ending']}
    want = sorted(n for n in want - still_open if old.get(str(n), {}).get('state') != 'MERGED')
    owner, name = repo.split('/')
    out = dict(old)
    for i in range(0, len(want), 50):
        got = ask('query($o:String!,$n:String!){repository(owner:$o,name:$n){%s}}' % ' '.join(
            PAST % (n, n, me) for n in want[i:i + 50]), o=owner, n=name)['repository']
        for p in filter(None, got.values()):
            out[str(p['number'])] = {'state': p['state'], 'reviews': {str(x['databaseId']): x['state'] for x in p['reviews']['nodes']}}
    return out


def refresh(repo, every, now=False):
    """Bring it up to date in the background, unless that was done just now."""
    with LOCK:
        if repo in BUSY or (not now and time.time() - TRIED.get(repo, 0) < FRESH):
            return
        BUSY.add(repo)
        TRIED[repo] = time.time()

    def go():
        try:
            fetch(repo, every)
            WRONG.pop(repo, None)
        except B.Refused as e:
            WRONG[repo] = str(e)
        except Exception as e:             # whatever it is, the page has to hear that this list is old
            WRONG[repo] = 'Could not make sense of what GitHub said (%s: %s).' % (type(e).__name__, e)
        finally:
            BUSY.discard(repo)
    threading.Thread(target=go, daemon=True).start()


# ---------------------------------------------------------------- putting the two together
def board_of(repo, number, every):
    sid = campaign.session(repo, number)
    return (sid, every[sid]) if sid in every else (None, None)


def saw(p, st):
    """What the player last looked at: their last review, or a delve that ended after it. None if they never did.

    Answering a comment makes a review too, on whatever commit is there by then.
    That is not looking at the PR again, so it only counts when there is nothing else.
    """
    real = [r for r in p['reviews'] if r['v'] != 'COMMENTED' or r['body']] or p['reviews']
    out = None
    if real:
        out = {'head': real[-1]['head'], 'at': real[-1]['at'], 'v': next((r['v'] for r in reversed(real) if r['v'] != 'COMMENTED'), 'COMMENTED')}
    end = (st or {}).get('ending')
    if end and end.get('at', 0) > (out or {'at': 0})['at']:
        out = {'head': end.get('head') or st['pr'].get('head'), 'at': end['at'], 'v': (out or {}).get('v')}
    return out


def stacks(prs, main):
    """{number: [the PRs it stands on, bottom first]}"""
    by = {p['branch']: p for p in prs if p['branch'] and p['branch'] != main}
    out = {}
    for p in prs:
        chain, at = [], p
        while at['base'] in by and by[at['base']]['number'] not in [p['number'], *chain]:
            at = by[at['base']]
            chain.insert(0, at['number'])
        out[p['number']] = chain
    return out


def page(repo=None, now=False):
    """Everything the bounty board shows."""
    every = boards()
    known = list(repos(every))
    if not known:
        return {'repos': [], 'prs': []}
    repo = repo if repo in known else known[0]
    refresh(repo, every, now)
    got = read(repo) or {'at': None, 'me': None, 'main': None, 'prs': [], 'since': {}}
    under, taken = stacks(got['prs'], got['main']), {}
    for c in map(campaign.load, campaign.ids()):
        if c['repo'] == repo:
            taken.update((p['number'], c['id']) for p in c['chapters'])
    out = []
    for p in got['prs']:
        sid, st = board_of(repo, p['number'], every)
        s = saw(p, st)
        kind = 'open' if st and st['status'] != 'finished' else 'new' if not s else 'moved' if s['head'] != p['head'] or p['asked'] else 'waiting'
        out.append(dict({k: v for k, v in p.items() if k not in ('reviews', 'branch', 'base')}, kind=kind, saw=s, sid=sid, under=under[p['number']],
                        mine=p['author'] == got['me'], kept=len(visits.told(st)) if st and st['status'] == 'finished' else None,
                        fix=(st.get('fix') or None) and ('done' if st['fix'].get('done') else 'on') if st else None, campaign=taken.get(p['number']), pushed=bool(s) and s['head'] != p['head'],
                        files=got['since'].get(span(p, s)) if s else None))
    return {'repos': known, 'repo': repo, 'at': got['at'], 'prs': out, 'busy': repo in BUSY, 'wrong': WRONG.get(repo)}


def trophies():
    """Every finished delve, earlier visits included, newest first."""
    ledger, known, out = heroes.ledger(), {}, []
    for sid, st in boards().items():
        olds = []
        for f in glob.glob(os.path.join(glob.escape(delve.folder(sid)), 'visits', '*', 'board.json')):
            try:
                olds.append(B.load(f))
            except (OSError, ValueError):
                pass
        for b in [st] + olds:
            end = b['ending']
            if not end or (b is st and st['status'] != 'finished'):
                continue
            repo, no = b['pr'].get('repo'), b['pr']['number']
            if repo not in known:
                known[repo] = read(repo) or {'prs': [], 'past': {}}
            p = next((p for p in known[repo]['prs'] if p['number'] == no), None)
            before = known[repo].get('past', {}).get(str(no), {})
            said = dict(before.get('reviews', {}), **{str(r['id']): r['v'] for r in (p or {}).get('reviews', [])})
            posted = re.search(r'pullrequestreview-(\d+)', end.get('url') or '')
            count = lambda s: sum(m['st'] == s for m in b['monsters'])
            key = heroes._key(sid, b)
            out.append({
                'id': sid, 'now': b is st, 'visit': (b.get('visit') or {}).get('n', 1), 'number': no, 'title': b['pr'].get('title'), 'repo': repo,
                'place': b['place'], 'round': b['round'], 'at': end.get('at', b.get('at', 0)), 'url': end.get('url'),
                'v': VERDICT.get(end.get('event')) or (said.get(posted.group(1)) if posted else None),
                'own': own(b), 'state': 'OPEN' if p else before.get('state'), 'finale': bool(b['pr'].get('finale')),
                'slain': count('slain'), 'fled': count('fled'), 'banished': sum(B.banished(b, m) for m in b['monsters']),
                'party': [{k: x.get(k) for k in ('id', 'n', 'ic', 'col', 'model')} for x in b['party'] if x['id'] != 'hand' and not x.get('home')],
                'xp': {who: mine[key] for who, mine in ledger.items() if key in mine}})
    return sorted(out, key=lambda t: -t['at'])


# ---------------------------------------------------------------- taking one
def last_chat():
    """The Copilot chat that made a move most recently, and can be prompted. None when there is no such chat."""
    best = (0, None)
    for f in glob.glob(os.path.join(glob.escape(delve.home()), '*', '.window.json')) + glob.glob(
            os.path.join(glob.escape(delve.home()), '*', 'visits', '*', '.window.json')):
        try:
            with open(f, encoding='utf-8') as fh:
                chat = json.load(fh)
            at = max(os.path.getmtime(f), B.load(os.path.join(os.path.dirname(f), 'board.json')).get('hands', {}).get('terminal', 0))
        except (OSError, ValueError):
            continue
        if chat.get('bridge') and at > best[0]:
            best = (at, chat)
    return best[1]


def seat(sid, chat):
    """Say which chat a new delve belongs to. The table wakes her there by itself; see keeper.tick."""
    if chat and not keeper.home(sid).get('bridge'):
        with open(os.path.join(delve.folder(sid), '.window.json'), 'w', encoding='utf-8') as fh:
            json.dump(chat, fh)


def take(repo, number, lo=None, hi=None):
    """The player's click: set a delve up, or a campaign from lo to hi, and get SnarkGirl to it."""
    every = boards()
    clone = repos(every).get(repo)
    if not clone or type(number) is not int or not all(x is None or type(x) is int for x in (lo, hi)):
        raise B.Refused('That is not a PR of a repo you have delved in.')
    sid, st = board_of(repo, number, every)
    if st and st['status'] != 'finished' and lo is None:
        return {'link': '/d/%s/' % sid, 'said': None}
    if not DIGGING.acquire(blocking=False):
        raise B.Refused('One is being dug out already. Give it a minute.')
    try:
        chat = last_chat()                 # going back in moves the old note of it away
        if lo is None:
            sid, brief = delve.new(number, clone)
        else:
            c = campaign.start(lo, clone, lo, hi)
            try:
                sid, brief = campaign.go_on(c)
            except BaseException:
                campaign.forget(c)
                raise
        if not brief:
            return {'link': '/d/%s/' % sid, 'said': None}
        seat(sid, chat)
        said = keeper.wake_her(sid) if chat else 'SnarkGirl has not played from a chat I can reach.'
        return {'link': '/d/%s/' % sid, 'said': None if said == 'busy' else said,
                'line': 'SnarkGirl, resume the delve for #%s' % B.load(delve.board_path(sid))['pr']['number']}
    finally:
        DIGGING.release()
