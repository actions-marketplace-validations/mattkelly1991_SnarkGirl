"""The Delve — fixing what the player kept on their own PR.

Finish offers it in the training grounds: SnarkGirl fixes the findings they
ticked, on their branch, in the chat she plays from. This file only knows where
that may happen, and what is to be done. She does the work, and the player looks
at it, commits it and pushes it.

`st['fix']` is where it stands: asked, maybe stuck, then at (she has started) and
path, then done and what she says about it.
"""
import json, os, time

import board as B
import delve
import visits


def todo(st):
    """The findings to fix. What was cleared can be ticked too, but needs nothing."""
    return visits.told(st)


def ask(sid):
    """The player's click."""
    with B.transaction(delve.board_path(sid)) as st:
        if st['status'] != 'finished' or not st['pr'].get('own'):
            raise B.Refused('Only what you kept on your own PR can be fixed from here.')
        if not todo(st):
            raise B.Refused('Nothing you kept needs fixing.')
        if st.get('fix') and not st['fix'].get('done'):
            raise B.Refused('SnarkGirl has that already.')
        st['fix'] = {'asked': time.time()}


def pending(st):
    """Asked for, and she has not started."""
    return bool(st.get('fix')) and not st['fix'].get('at') and not st['fix'].get('stuck')


def places(clone):
    """{branch: the folder it is checked out in}"""
    out, tree = {}, None
    for line in delve.run('git', 'worktree', 'list', '--porcelain', cwd=clone).split('\n'):
        if line.startswith('worktree '):
            tree = os.path.abspath(line[9:])       # git and Windows do not write a path the same way
        elif line.startswith('branch refs/heads/'):
            out[line[18:]] = tree
    return out


def ancestor(a, b, tree):
    try:
        delve.run('git', 'merge-base', '--is-ancestor', a, b, cwd=tree)
        return True
    except B.Refused:
        return False


def place(st):
    """A folder with the PR's branch in it that is safe to work in. Returns (folder, branch, its head on GitHub)."""
    pr = st['pr']
    clone, no = pr['clone'], pr['number']
    now = json.loads(delve.run('gh', 'pr', 'view', str(no), '--repo', pr['repo'], '--json', 'headRefName,headRefOid,isCrossRepository,state'))
    branch, head = now['headRefName'], now['headRefOid']
    if now['state'] != 'OPEN':
        raise B.Refused('#%s is %s now.' % (no, now['state'].lower()))
    if now['isCrossRepository']:
        raise B.Refused('#%s comes from a fork, so its branch is not in %s. Ask the player where they want it fixed.' % (no, clone))
    delve.run('git', 'fetch', 'origin', '+refs/heads/%s:refs/remotes/origin/%s' % (branch, branch), cwd=clone)
    tree = places(clone).get(branch)
    if tree:                               # they are on it already, so that is where they will look
        if (st.get('fix') or {}).get('path') == tree:
            return tree, branch, head      # and she had started: the changes in there are hers
        if delve.run('git', 'status', '--porcelain', cwd=tree):
            raise B.Refused('%s is checked out in %s, with changes that are not committed. Leave those alone: ask the player to commit or stash them, or whether to go on top of them.' % (branch, tree))
        if not ancestor(head, 'HEAD', tree):
            raise B.Refused('%s in %s does not have everything that is on the PR. Ask the player to pull first.' % (branch, tree))
        return tree, branch, head
    tree = '%s-fix-%s' % (clone, no)
    if os.path.exists(tree):
        raise B.Refused('%s exists, and is not on %s. Ask the player what it is.' % (tree, branch))
    have = delve.run('git', 'branch', '--list', branch, cwd=clone)
    if have and not ancestor(branch, head, clone) and not ancestor(head, branch, clone):
        raise B.Refused('Their own %s and the one on the PR have gone different ways. Ask the player to sort that out first.' % branch)
    delve.run('git', 'worktree', 'add', *([tree, branch] if have else ['--track', '-b', branch, tree, 'origin/' + branch]), cwd=clone)
    if not ancestor(head, 'HEAD', tree):
        delve.run('git', 'merge', '--ff-only', head, cwd=tree)
    return tree, branch, head


def start(sid):
    """What `delve.py fix` prints: where to work, and what there is to do."""
    path = delve.board_path(sid)
    st = B.load(path)
    if not st.get('fix'):
        raise B.Refused('The player has not asked for that. They click Fix now when they finish, on their own PR.')
    if st['fix'].get('done'):
        raise B.Refused('That is done already: %s' % st['fix']['what'])
    try:
        tree, branch, head = place(st)
    except B.Refused as e:
        with B.transaction(path) as st:
            st['fix']['stuck'] = str(e)        # she has to ask the player something, so nobody needs to fetch her
        raise
    with B.transaction(path) as st:
        st['fix'].pop('stuck', None)
        st['fix'].update(at=st['fix'].get('at') or time.time(), path=tree, branch=branch)
    L = ['FIX PR #%s, on the branch %s, in %s' % (st['pr']['number'], branch, tree), 'Do not commit or push. The player does that.']
    if head != st['pr']['head']:
        L.append('NOTE: they have pushed since this delve (%s, now %s), so check that each one is still there.' % (st['pr']['sha'], head[:9]))
    if (st['ending'] or {}).get('note'):
        L.append('THE PLAYER SAYS: ' + st['ending']['note'])
    for m in todo(st):
        L += ['', '%s:%s  %s, %s' % (m['file'], m.get('no') or '?', {'high': 'critical', 'med': 'major', 'low': 'minor'}[m['sev']],
                                     'confirmed' if m['st'] == 'slain' else 'NOT CONFIRMED: find out first whether it is real'), '  ' + m['ttl'], '  ' + m['why'], '  shown by: ' + str(m['ev'])]
        L += ['  tested (%s): %s' % (t['verdict'], t['how']) for t in m.get('tests', [])]
        L += ['  the docs (%s): %s %s' % (d['verdict'], d['what'], d.get('src') or '') for d in m.get('looks', [])]
        L += ['  how to check: ' + m['settle']] if m.get('settle') else []
    return '\n'.join(L + ['', 'Then: delve.py fix %s --done "what you changed, what you left, and what you ran"' % st['pr']['number']])


def done(sid, what):
    with B.transaction(delve.board_path(sid)) as st:
        if not (st.get('fix') or {}).get('at'):
            raise B.Refused('Nothing was started. Run `delve.py fix` first.')
        if not str(what or '').strip():
            raise B.Refused('Say what you changed.')
        st['fix'].update(done=time.time(), what=what)
