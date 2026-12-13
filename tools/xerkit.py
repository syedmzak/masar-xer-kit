"""Masar XER Kit (xerkit) - lossless editor, validator, CPM checker and Gantt printer for .xer
schedule files (the export format of Oracle Primavera P6).

Version 1.0.0
Copyright (c) 2026 Syed Mohammed Zakaria. Released under the MIT License (see LICENSE).
Not affiliated with or endorsed by Oracle. Primavera and P6 are trademarks of Oracle.

Python 3.8+ standard library only. Nothing to install. Runs on Windows (x64 and ARM64), macOS and Linux.

Principle: an XER is edited IN PLACE at field level. Every line that is not
touched is written back byte-for-byte as P6 exported it.

CLI:
  python xerkit.py summary    file.xer                 tables and row counts
  python xerkit.py validate   file.xer                 structure, broken references, loops, open ends, name lengths
  python xerkit.py cpm        file.xer                 recompute dates, compare with the dates stored in the file
  python xerkit.py reschedule in.xer out.xer           write recomputed dates and float into a copy (the F9 step)
  python xerkit.py diff       a.xer b.xer              compare by internal id (same export lineage)
  python xerkit.py diffcode   a.xer b.xer              compare by Activity ID (survives P6 re-exports)
  python xerkit.py roundtrip  file.xer                 read + write must be byte identical
  python xerkit.py gantt      file.xer out.html        interactive one-page Gantt (HTML)
  python xerkit.py ganttpdf   file.xer out.pdf ["title"] ["subtitle"]
                                                       paginated A3 landscape Gantt PDF (needs Edge or Chrome)
"""
import sys, re, collections, html, datetime as dt


# ----------------------------------------------------------------- read / write
class Xer:
    def __init__(self, path=None):
        self.entries = []      # ordered: ['raw', text] or ['R', table, values, original_text_or_None]
        self.tables = collections.OrderedDict()   # name -> {'fields': [...], 'rows': [entry, ...]}
        self.hdr = None
        self.enc = 'cp1252'
        self.eol = '\r\n'
        self.raw = b''
        self.log = []          # change log of edits: (table, id, field, old, new, note)
        if path:
            self.load(path)

    def load(self, path):
        self.path = path
        self.raw = open(path, 'rb').read()
        try:
            text = self.raw.decode('cp1252')
        except UnicodeDecodeError:
            self.enc = 'utf-8'
            text = self.raw.decode('utf-8')
        self.eol = '\r\n' if '\r\n' in text else '\n'
        cur = None
        for ln in text.split(self.eol):
            tag = ln[:2]
            if ln.startswith('ERMHDR'):
                self.hdr = ln.split('\t')
                self.entries.append(['raw', ln])
            elif tag == '%T':
                cur = ln.split('\t')[1]
                self.tables[cur] = {'fields': [], 'rows': []}
                self.entries.append(['raw', ln])
            elif tag == '%F':
                self.tables[cur]['fields'] = ln.split('\t')[1:]
                self.entries.append(['raw', ln])
            elif tag == '%R':
                e = ['R', cur, ln.split('\t')[1:], ln]
                self.tables[cur]['rows'].append(e)
                self.entries.append(e)
            elif tag == '%E' or ln == '':
                self.entries.append(['raw', ln])
            else:                                   # continuation of a multi-line value
                last = self.entries[-1]
                if last[0] == 'R':
                    last[2][-1] += self.eol + ln
                    last[3] += self.eol + ln
                else:
                    self.entries.append(['raw', ln])
        return self

    def dumps(self):
        out = []
        for e in self.entries:
            if e[0] == 'raw':
                out.append(e[1])
            else:
                out.append(e[3] if e[3] is not None else '%R\t' + '\t'.join(e[2]))
        return self.eol.join(out).encode(self.enc)

    def save(self, path):
        data = self.dumps()
        with open(path, 'wb') as f:
            f.write(data)
        return len(data)

    # ------------------------------------------------------------- access
    def fields(self, t):
        return self.tables[t]['fields']

    def rows(self, t):
        if t not in self.tables:
            return []
        f = self.tables[t]['fields']
        return [dict(zip(f, e[2])) for e in self.tables[t]['rows']]

    def find(self, t, **kw):
        f = self.tables[t]['fields']
        res = []
        for e in self.tables[t]['rows']:
            d = dict(zip(f, e[2]))
            if all(d.get(k) == v for k, v in kw.items()):
                res.append(e)
        return res

    def get(self, e, field):
        return e[2][self.tables[e[1]]['fields'].index(field)]

    # ------------------------------------------------------------- edits
    def set(self, e, field, value, note=''):
        i = self.tables[e[1]]['fields'].index(field)
        old = e[2][i]
        if old == value:
            return False
        value.encode(self.enc)                  # must be representable in the file encoding
        if '\t' in value or '\n' in value:
            raise ValueError('tab/newline in value')
        e[2][i] = value
        e[3] = None
        self.log.append((e[1], e[2][0], field, old, value, note))
        return True

    def next_id(self, t, field=None):
        f = self.tables[t]['fields']
        i = f.index(field) if field else 0
        return str(max([int(e[2][i]) for e in self.tables[t]['rows'] if e[2][i].isdigit()] or [0]) + 1)

    def add_row(self, t, values, after=None, note=''):
        f = self.tables[t]['fields']
        unknown = [k for k in values if k not in f]
        if unknown:
            raise KeyError('unknown fields for %s: %s' % (t, unknown))
        vals = [values.get(k, '') for k in f]
        e = ['R', t, vals, None]
        rows = self.tables[t]['rows']
        anchor = after if after is not None else rows[-1]
        self.entries.insert(self.entries.index(anchor) + 1, e)
        rows.insert(rows.index(anchor) + 1, e)
        self.log.append((t, vals[0], '(row added)', '', '', note))
        return e

    def delete_row(self, e, note=''):
        self.entries.remove(e)
        self.tables[e[1]]['rows'].remove(e)
        self.log.append((e[1], e[2][0], '(row deleted)', '', '', note))


# --------------------------------------------------------------------- validate
FK = [('TASK', 'proj_id', 'PROJECT', 'proj_id'), ('TASK', 'wbs_id', 'PROJWBS', 'wbs_id'),
      ('TASK', 'clndr_id', 'CALENDAR', 'clndr_id'), ('TASKPRED', 'task_id', 'TASK', 'task_id'),
      ('TASKPRED', 'pred_task_id', 'TASK', 'task_id'), ('TASKPRED', 'proj_id', 'PROJECT', 'proj_id'),
      ('PROJWBS', 'proj_id', 'PROJECT', 'proj_id'), ('TASKRSRC', 'task_id', 'TASK', 'task_id'),
      ('TASKRSRC', 'rsrc_id', 'RSRC', 'rsrc_id'), ('TASKACTV', 'task_id', 'TASK', 'task_id'),
      ('TASKACTV', 'actv_code_id', 'ACTVCODE', 'actv_code_id'), ('UDFVALUE', 'udf_type_id', 'UDFTYPE', 'udf_type_id'),
      ('SCHEDOPTIONS', 'proj_id', 'PROJECT', 'proj_id'), ('PROJECT', 'clndr_id', 'CALENDAR', 'clndr_id'),
      ('TASKMEMO', 'task_id', 'TASK', 'task_id'), ('PROJCOST', 'task_id', 'TASK', 'task_id')]
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$')


def validate(x):
    err, warn, info = [], [], []
    if not x.hdr:
        err.append('ERMHDR line missing')
    if not any(e[0] == 'raw' and e[1].startswith('%E') for e in x.entries):
        err.append('%E end marker missing')
    for n, t in x.tables.items():
        nf = len(t['fields'])
        bad = [e[2][0] for e in t['rows'] if len(e[2]) != nf]
        if bad:
            err.append('%s: %d rows with wrong field count (e.g. id %s)' % (n, len(bad), bad[0]))
        ids = [e[2][0] for e in t['rows']]
        if len(ids) != len(set(ids)) and t['fields'][0].endswith('_id') and n not in ('TASKACTV', 'UDFVALUE', 'SCHEDOPTIONS'):
            err.append('%s: duplicate primary keys' % n)
        for i, f in enumerate(t['fields']):
            if f.endswith('_date') or f in ('aref', 'arls'):
                b = [e[2][i] for e in t['rows'] if i < len(e[2]) and e[2][i] and not DATE_RE.match(e[2][i])]
                if b:
                    err.append('%s.%s: %d bad date values (e.g. %r)' % (n, f, len(b), b[0]))
    for ct, cf, pt, pf in FK:
        if ct in x.tables and cf in x.fields(ct):
            if pt not in x.tables:
                if any(r[cf] for r in x.rows(ct)):
                    warn.append('%s.%s refers to table %s which is not in the file' % (ct, cf, pt))
                continue
            keys = {r[pf] for r in x.rows(pt)}
            miss = [r[cf] for r in x.rows(ct) if r[cf] and r[cf] not in keys]
            if miss:
                err.append('%s.%s: %d values not found in %s (e.g. %s)' % (ct, cf, len(miss), pt, miss[0]))
    if 'PROJWBS' in x.tables:
        ids = {r['wbs_id'] for r in x.rows('PROJWBS')}
        orphans = [r['wbs_id'] for r in x.rows('PROJWBS') if r['proj_node_flag'] != 'Y' and r['parent_wbs_id'] not in ids]
        if orphans:
            err.append('PROJWBS: %d WBS nodes with missing parent' % len(orphans))
        roots = [r for r in x.rows('PROJWBS') if r['proj_node_flag'] == 'Y']
        if len(roots) != len(x.rows('PROJECT')):
            err.append('PROJWBS: %d project-level WBS nodes for %d projects' % (len(roots), len(x.rows('PROJECT'))))
    T = x.rows('TASK')
    P = x.rows('TASKPRED')
    codes = collections.Counter((t['proj_id'], t['task_code']) for t in T)
    dup = [c[1] for c, n in codes.items() if n > 1]
    if dup:
        err.append('TASK: duplicate Activity IDs: %s' % dup[:10])
    for t in T:
        if not t['task_name'].strip():
            err.append('TASK %s: empty name' % t['task_code'])
        if len(t['task_name']) > 120:
            err.append('TASK %s: name is %d chars (P6 limit 120)' % (t['task_code'], len(t['task_name'])))
        if len(t['task_code']) > 40:
            err.append('TASK %s: Activity ID longer than 40 chars' % t['task_code'])
        if t['task_type'] in ('TT_Mile', 'TT_FinMile') and float(t['target_drtn_hr_cnt'] or 0) != 0:
            err.append('TASK %s: milestone with non-zero duration' % t['task_code'])
    for w in x.rows('PROJWBS'):
        if len(w['wbs_name']) > 100:
            err.append('WBS %s: name longer than 100 chars' % w['wbs_short_name'])
    code = {t['task_id']: t['task_code'] for t in T}
    seen = collections.Counter((p['pred_task_id'], p['task_id'], p['pred_type']) for p in P)
    d2 = [k for k, n in seen.items() if n > 1]
    if d2:
        err.append('TASKPRED: %d duplicate relationships (e.g. %s -> %s)' % (len(d2), code.get(d2[0][0]), code.get(d2[0][1])))
    if any(p['task_id'] == p['pred_task_id'] for p in P):
        err.append('TASKPRED: self-referencing relationship')
    succ = collections.defaultdict(list)
    indeg = collections.Counter()
    for p in P:
        if p['task_id'] in code and p['pred_task_id'] in code:
            succ[p['pred_task_id']].append(p['task_id'])
            indeg[p['task_id']] += 1
    deg = dict(indeg)
    q = [t for t in code if indeg[t] == 0]
    n = 0
    while q:
        u = q.pop()
        n += 1
        for v in succ[u]:
            deg[v] -= 1
            if deg[v] == 0:
                q.append(v)
    if n != len(code):
        err.append('LOGIC LOOP: %d activities in a circular relationship: %s'
                   % (len(code) - n, sorted(code[t] for t in code if deg.get(t, 0) > 0)[:12]))
    nop = sorted(code[t] for t in code if indeg[t] == 0)
    nos = sorted(code[t] for t in code if not succ[t])
    info.append('activities: %d   relationships: %d (negative lag: %d)   WBS: %d'
                % (len(T), len(P), sum(1 for p in P if p['lag_hr_cnt'].startswith('-')), len(x.rows('PROJWBS'))))
    info.append('open start (no predecessor): %d %s' % (len(nop), nop[:8]))
    info.append('open finish (no successor): %d %s' % (len(nos), nos[:8]))
    cstr = [t['task_code'] for t in T if t.get('cstr_type')]
    info.append('constrained activities: %d %s' % (len(cstr), cstr[:8]))
    return err, warn, info


# -------------------------------------------------------------------------- CPM
EPOCH = dt.date(1899, 12, 30)


def pdt(s):
    return dt.datetime.strptime(s, '%Y-%m-%d %H:%M') if s else None


def fdt(d):
    return d.strftime('%Y-%m-%d %H:%M') if d else ''


def _parse_node(s, i):
    j = s.index('||', i)
    k = s.index('(', j)
    name = s[j + 2:k]
    e = s.index(')', k)
    attrs = s[k + 1:e]
    i = e + 2                       # skip ')' and '('
    kids = []
    while s[i] == '(':
        n, i = _parse_node(s, i)
        kids.append(n)
    return (name, attrs, kids), i + 2


class Calendar:
    def __init__(self, row):
        self.name = row['clndr_name']
        self.week = {}
        self.exc = {}
        self._cache = {}
        s = re.sub(r'[\x7f\s]+', '', row['clndr_data'])
        root, _ = _parse_node(s, 0)

        def hours(kids):
            out = []
            for _n, a, _k in kids:
                p = a.split('|')
                d = dict(zip(p[0::2], p[1::2]))
                if 's' in d and 'f' in d:
                    sh, sm = d['s'].split(':')[:2]
                    fh, fm = d['f'].split(':')[:2]
                    a1 = int(sh) * 60 + int(sm)
                    b1 = int(fh) * 60 + int(fm)
                    out.append((a1, b1 or 1440))
            return sorted(out)

        for name, _attrs, kids in root[2]:
            if name == 'DaysOfWeek':
                for dn, _a, k in kids:
                    self.week[int(dn)] = hours(k)      # 1 = Sunday ... 7 = Saturday
            elif name == 'Exceptions':
                for _n, a, k in kids:
                    p = a.split('|')
                    d = dict(zip(p[0::2], p[1::2]))
                    self.exc[EPOCH + dt.timedelta(days=int(d['d']))] = hours(k)

    def day(self, date):
        r = self._cache.get(date)
        if r is None:
            r = self.exc[date] if date in self.exc else self.week.get((date.isoweekday() % 7) + 1, [])
            self._cache[date] = r
        return r

    def _iv(self, date):
        base = dt.datetime.combine(date, dt.time())
        return [(base + dt.timedelta(minutes=a), base + dt.timedelta(minutes=b)) for a, b in self.day(date)]

    def next_work(self, t):          # earliest working moment >= t (start semantics)
        d = t.date()
        for _ in range(4000):
            for a, b in self._iv(d):
                if t < b:
                    return max(t, a)
            d += dt.timedelta(days=1)
        raise RuntimeError('calendar has no working time')

    def prev_work(self, t):          # latest working moment <= t (finish semantics)
        d = t.date()
        for _ in range(4000):
            for a, b in reversed(self._iv(d)):
                if t > a:
                    return min(t, b)
            d -= dt.timedelta(days=1)
        raise RuntimeError('calendar has no working time')

    def add(self, t, hours):
        rem = dt.timedelta(minutes=round(abs(hours) * 60))
        if not rem:
            return t
        d = t.date()
        for _ in range(40000):
            if hours > 0:
                for a, b in self._iv(d):
                    if b > t:
                        st = max(t, a)
                        if rem <= b - st:
                            return st + rem
                        rem -= b - st
                        t = b
                d += dt.timedelta(days=1)
            else:
                for a, b in reversed(self._iv(d)):
                    if a < t:
                        en = min(t, b)
                        if rem <= en - a:
                            return en - rem
                        rem -= en - a
                        t = a
                d -= dt.timedelta(days=1)
        raise RuntimeError('calendar arithmetic overflow')

    def between(self, a, b):         # working hours from a to b (signed)
        if b < a:
            return -self.between(b, a)
        tot = dt.timedelta(0)
        d = a.date()
        while d <= b.date():
            for s, e in self._iv(d):
                lo = max(s, a)
                hi = min(e, b)
                if hi > lo:
                    tot += hi - lo
            d += dt.timedelta(days=1)
        return tot.total_seconds() / 3600


def cpm(x, proj_id=None):
    """Forward/backward pass with P6 conventions for a not-started schedule: retained logic,
    lag on predecessor calendar, total float = late finish - early finish, open ends take the
    project's computed finish. Returns (results, notes, tasks_by_id, calendars)."""
    notes = []
    prj = [p for p in x.rows('PROJECT') if not proj_id or p['proj_id'] == proj_id][0]
    T = [t for t in x.rows('TASK') if t['proj_id'] == prj['proj_id']]
    tid = {t['task_id']: t for t in T}
    usedc = {t['clndr_id'] for t in T}
    cals = {c['clndr_id']: Calendar(c) for c in x.rows('CALENDAR') if c['clndr_id'] in usedc}
    R = [p for p in x.rows('TASKPRED') if p['task_id'] in tid and p['pred_task_id'] in tid]
    if any(t['status_code'] != 'TK_NotStart' for t in T):
        notes.append('progressed activities present: actual dates / remaining duration are NOT modelled')
    if any(t['cstr_type'] for t in T):
        notes.append('constraints present: only start-on-or-after and finish-on-or-before are modelled')
    nl = sum(1 for t in T if t['task_type'] in ('TT_LOE', 'TT_WBS'))
    if nl:
        notes.append('%d LOE / WBS-summary activities: not modelled and not compared' % nl)
    if any(t['task_type'] == 'TT_Rsrc' for t in T):
        notes.append('resource-dependent activities present: scheduled on activity calendar')
    if 'TASKRSRC' in x.tables and x.rows('TASKRSRC'):
        notes.append('resource assignments present: resource calendars and levelling are NOT modelled')
    so = (x.rows('SCHEDOPTIONS') or [{}])[0]
    if so.get('sched_calendar_on_relationship_lag', 'rcal_Predecessor') != 'rcal_Predecessor':
        notes.append('lag calendar option is %s: modelled as predecessor calendar' % so.get('sched_calendar_on_relationship_lag'))
    if so.get('sched_retained_logic', 'Y') != 'Y':
        notes.append('schedule option is not retained logic')
    dd = pdt(prj.get('last_recalc_date') or prj['plan_start_date'])
    preds = collections.defaultdict(list)
    succs = collections.defaultdict(list)
    for r in R:
        preds[r['task_id']].append(r)
        succs[r['pred_task_id']].append(r)
    indeg = {t: len(preds[t]) for t in tid}
    order = []
    q = [t for t in tid if indeg[t] == 0]
    while q:
        u = q.pop()
        order.append(u)
        for r in succs[u]:
            indeg[r['task_id']] -= 1
            if indeg[r['task_id']] == 0:
                q.append(r['task_id'])
    if len(order) != len(tid):
        raise RuntimeError('logic loop - cannot schedule')
    res = {}
    for u in order:
        t = tid[u]
        c = cals[t['clndr_id']]
        dur = float(t['remain_drtn_hr_cnt'] or 0)
        ty = t['task_type']
        sc = [dd]
        fc = []
        for r in preds[u]:
            p = res[r['pred_task_id']]
            pc = cals[tid[r['pred_task_id']]['clndr_id']]
            lag = float(r['lag_hr_cnt'] or 0)
            k = r['pred_type']
            if k == 'PR_FS':
                sc.append(pc.add(p['ef'], lag))
            elif k == 'PR_SS':
                sc.append(pc.add(p['es'], lag))
            elif k == 'PR_FF':
                fc.append(pc.add(p['ef'], lag))
            elif k == 'PR_SF':
                fc.append(pc.add(p['es'], lag))
        if t['cstr_type'] in ('CS_MSOA', 'CS_MSO') and t['cstr_date']:
            sc.append(pdt(t['cstr_date']))
        if ty in ('TT_LOE', 'TT_WBS'):
            es = c.next_work(max(sc))
            ef = es
        elif ty == 'TT_FinMile':
            m = max(sc + fc)
            ef = c.prev_work(m) if c.prev_work(m) >= dd else c.next_work(dd)
            es = ef
        elif ty == 'TT_Mile':
            es = c.next_work(max(sc + fc))
            ef = es
        else:
            es = c.next_work(max(sc))
            ef = c.add(es, dur)
            if fc:
                f2 = c.prev_work(max(fc))
                if f2 > ef:
                    ef = f2
                    es = c.add(ef, -dur)
        res[u] = {'es': es, 'ef': ef}
    skip = {u for u, t in tid.items() if t['task_type'] in ('TT_LOE', 'TT_WBS')}
    pf = max(v['ef'] for u, v in res.items() if u not in skip)
    mfb = pdt(prj.get('plan_end_date', ''))          # P6 "must finish by"
    pfl = mfb or pf
    for u in reversed(order):
        t = tid[u]
        c = cals[t['clndr_id']]
        dur = float(t['remain_drtn_hr_cnt'] or 0)
        ty = t['task_type']
        fc = []
        for r in succs[u]:
            if r['task_id'] in skip:
                continue
            s = res[r['task_id']]
            lag = float(r['lag_hr_cnt'] or 0)
            k = r['pred_type']
            if k == 'PR_FS':
                fc.append(c.prev_work(c.add(s['ls'], -lag)))
            elif k == 'PR_SS':
                fc.append(c.add(c.next_work(c.add(s['ls'], -lag)), dur) if dur else c.add(s['ls'], -lag))
            elif k == 'PR_FF':
                fc.append(c.prev_work(c.add(s['lf'], -lag)))
            elif k == 'PR_SF':
                fc.append(c.add(c.next_work(c.add(s['lf'], -lag)), dur) if dur else c.add(s['lf'], -lag))
        fc.append(c.prev_work(pfl))                    # nothing may finish after the project late finish (P6)
        if t['cstr_type'] in ('CS_MEOB', 'CS_MEO') and t['cstr_date']:
            fc.append(pdt(t['cstr_date']))
        lf = min(fc)
        if ty == 'TT_Mile':
            lf = c.next_work(lf)
            ls = lf
        elif ty == 'TT_FinMile':
            lf = c.prev_work(lf)
            ls = lf
        else:
            ls = c.add(lf, -dur)
        res[u].update(ls=ls, lf=lf)
        res[u]['tf'] = c.between(res[u]['es'], ls) if ty == 'TT_Mile' else c.between(res[u]['ef'], lf)
    return res, notes, tid, cals


def cpm_compare(x):
    res, notes, tid, cals = cpm(x)
    fld = [('es', 'early_start_date'), ('ef', 'early_end_date'), ('ls', 'late_start_date'), ('lf', 'late_end_date')]
    mism = collections.Counter()
    ex = []
    for u, v in res.items():
        t = tid[u]
        if t['task_type'] in ('TT_LOE', 'TT_WBS'):
            continue
        c = cals[t['clndr_id']]
        for k, f in fld:
            a = v[k]
            b = pdt(t[f])
            if b is None:
                mism[f + ' (blank in file)'] += 1
                continue
            if a != b and c.between(min(a, b), max(a, b)) != 0:    # 16:00 and next 08:00 are the same instant
                mism[f] += 1
                if len(ex) < 15:
                    ex.append('  %s %s: file %s  computed %s' % (t['task_code'], f, t[f], fdt(a)))
        if abs(float(t['total_float_hr_cnt'] or 0) - v['tf']) > 0.01:
            mism['total_float'] += 1
            if len(ex) < 15:
                ex.append('  %s total float: file %s  computed %s' % (t['task_code'], t['total_float_hr_cnt'], v['tf']))
    return res, notes, tid, mism, ex


def _num(v):
    return str(int(round(v))) if abs(v - round(v)) < 1e-6 else ('%.2f' % v).rstrip('0').rstrip('.')


def reschedule(x, force=False):
    """Write recomputed dates and float into the file (use after an edit that changes durations,
    logic or calendars). Only for schedules the CPM engine models fully; P6 remains the authority
    and will recalculate again on F9. Returns number of fields changed."""
    res, notes, tid, cals = cpm(x)
    blocking = [n for n in notes if 'progressed' in n or 'resource-dependent' in n]
    if blocking and not force:
        raise RuntimeError('not rescheduling: ' + '; '.join(blocking))
    succs = collections.defaultdict(list)
    for r in x.rows('TASKPRED'):
        if r['task_id'] in tid and r['pred_task_id'] in tid:
            succs[r['pred_task_id']].append(r)
    n = 0
    for e in x.tables['TASK']['rows']:
        u = e[2][0]
        if u not in res or tid[u]['task_type'] in ('TT_LOE', 'TT_WBS'):
            continue
        t = tid[u]
        c = cals[t['clndr_id']]
        v = res[u]
        g = []
        for r in succs[u]:
            if tid[r['task_id']]['task_type'] in ('TT_LOE', 'TT_WBS'):
                continue
            sv = res[r['task_id']]
            lag = float(r['lag_hr_cnt'] or 0)
            k = r['pred_type']
            a = c.add(v['ef'] if k in ('PR_FS', 'PR_FF') else v['es'], lag)
            g.append(c.between(a, sv['es'] if k in ('PR_FS', 'PR_SS') else sv['ef']))
        ff = min(g) if g else v['tf']
        if v['tf'] >= 0:
            ff = max(min(ff, v['tf']), 0)
        new = {'early_start_date': fdt(v['es']), 'early_end_date': fdt(v['ef']), 'late_start_date': fdt(v['ls']),
               'late_end_date': fdt(v['lf']), 'target_start_date': fdt(v['es']), 'target_end_date': fdt(v['ef']),
               'restart_date': fdt(v['es']), 'reend_date': fdt(v['ef']), 'rem_late_start_date': fdt(v['ls']),
               'rem_late_end_date': fdt(v['lf']), 'total_float_hr_cnt': _num(v['tf'])}
        if not t.get('cstr_type'):
            new['free_float_hr_cnt'] = _num(ff)
        for f, val in new.items():
            old = t.get(f, '')
            if f.endswith('_date') and old and pdt(old) != pdt(val) and c.between(min(pdt(old), pdt(val)), max(pdt(old), pdt(val))) == 0:
                continue                      # same instant (16:00 vs next 08:00): keep P6's own value
            if f.endswith('_cnt') and old and abs(float(old) - float(val)) < 0.01:
                continue
            if f in x.fields('TASK') and x.set(e, f, val, 'rescheduled'):
                n += 1
    fin = max(v['ef'] for u, v in res.items() if tid[u]['task_type'] not in ('TT_LOE', 'TT_WBS'))
    pe = x.find('PROJECT', proj_id=next(iter(tid.values()))['proj_id'])[0]
    if x.set(pe, 'scd_end_date', fdt(fin), 'rescheduled'):
        n += 1
    return n


# ------------------------------------------------------------------------- diff
def diff(a, b, maxshow=10):
    out = []
    for n in list(dict.fromkeys(list(a.tables) + list(b.tables))):
        if n not in a.tables or n not in b.tables:
            out.append('%s: only in %s' % (n, 'A' if n in a.tables else 'B'))
            continue
        fa, fb = a.fields(n), b.fields(n)
        if fa != fb:
            out.append('%s: field list differs' % n)
        ka = {r[fa[0]]: r for r in a.rows(n)}
        kb = {r[fb[0]]: r for r in b.rows(n)}
        add = [k for k in kb if k not in ka]
        rem = [k for k in ka if k not in kb]
        chg = collections.Counter()
        ex = []
        nchg = 0
        for k in ka:
            if k in kb:
                hit = False
                for f in fa:
                    if f in kb[k] and ka[k][f] != kb[k][f]:
                        chg[f] += 1
                        hit = True
                        if len(ex) < maxshow:
                            ex.append('   %s[%s].%s: %r -> %r' % (n, k, f, ka[k][f][:70], kb[k][f][:70]))
                nchg += hit
        if add or rem or nchg:
            out.append('%s: +%d -%d ~%d rows; fields changed: %s' % (n, len(add), len(rem), nchg, dict(chg.most_common(15))))
            out += ex
    return '\n'.join(out) or 'IDENTICAL'


def logic_set(x):
    code = {t['task_id']: t['task_code'] for t in x.rows('TASK')}
    return {(code[p['pred_task_id']], code[p['task_id']], p['pred_type'], float(p['lag_hr_cnt'] or 0)) for p in x.rows('TASKPRED')}


CMP_FIELDS = ['task_name', 'task_type', 'duration_type', 'target_drtn_hr_cnt', 'remain_drtn_hr_cnt', 'cstr_type', 'cstr_date',
              'clndr_id', 'status_code', 'early_start_date', 'early_end_date', 'late_start_date', 'late_end_date',
              'total_float_hr_cnt', 'free_float_hr_cnt']


def diffcode(a, b):
    """Compare two files by Activity ID. Survives P6 import/export, which renumbers internal ids."""
    out = []
    ta = {t['task_code']: t for t in a.rows('TASK')}
    tb = {t['task_code']: t for t in b.rows('TASK')}
    out.append('activities: A=%d B=%d  only-A=%d %s  only-B=%d %s' % (len(ta), len(tb), len(set(ta) - set(tb)),
               sorted(set(ta) - set(tb))[:8], len(set(tb) - set(ta)), sorted(set(tb) - set(ta))[:8]))
    wa = {w['wbs_id']: w for w in a.rows('PROJWBS')}
    wb = {w['wbs_id']: w for w in b.rows('PROJWBS')}
    ca = {c['clndr_id']: c['clndr_name'] for c in a.rows('CALENDAR')}
    cb = {c['clndr_id']: c['clndr_name'] for c in b.rows('CALENDAR')}
    for f in CMP_FIELDS:
        if f == 'clndr_id':
            d = [c for c in ta if c in tb and ca.get(ta[c][f]) != cb.get(tb[c][f])]
        else:
            d = [c for c in ta if c in tb and ta[c].get(f) != tb[c].get(f)]
        out.append('  %-20s differs on %3d common activities %s' % ('calendar' if f == 'clndr_id' else f, len(d),
                   [(c, ta[c][f][:28], tb[c][f][:28]) for c in d[:2]] if f != 'clndr_id' else ''))
    d = [c for c in ta if c in tb and wa[ta[c]['wbs_id']]['wbs_name'] != wb[tb[c]['wbs_id']]['wbs_name']]
    out.append('  %-20s differs on %3d common activities' % ('WBS name', len(d)))
    out.append('WBS nodes: A=%d B=%d' % (len(wa), len(wb)))
    la, lb = logic_set(a), logic_set(b)
    out.append('relationships: A=%d B=%d  only-A=%d only-B=%d %s' % (len(la), len(lb), len(la - lb), len(lb - la), sorted(la ^ lb)[:5]))
    return '\n'.join(out)


# ------------------------------------------------------------------------ gantt
def gantt_html(x, out, use_computed=True, title=None):
    """Self-contained HTML Gantt (WBS bands, early bars, critical in red, float shown as a thin line)."""
    res, notes, tid, cals = cpm(x)
    prj = x.rows('PROJECT')[0]
    W = {w['wbs_id']: w for w in x.rows('PROJWBS')}

    def path(wid):
        p = []
        while wid in W:
            p.append(W[wid])
            if W[wid]['proj_node_flag'] == 'Y':
                break
            wid = W[wid]['parent_wbs_id']
        return list(reversed(p))

    def wkey(wid):
        return tuple(int(w['seq_num'] or 0) for w in path(wid))

    tasks = sorted(tid.values(), key=lambda t: (wkey(t['wbs_id']), res[t['task_id']]['es'], t['task_code']))
    t0 = min(v['es'] for v in res.values()).date().replace(day=1)
    t1 = max(v['lf'] for v in res.values()).date()
    days = (t1 - t0).days + 20
    px = 2.2
    left = 560
    rowh = 20
    rows = []
    last = None
    for t in tasks:
        if t['wbs_id'] != last:
            last = t['wbs_id']
            rows.append(('w', ' / '.join(w['wbs_name'] for w in path(last)[1:]) or path(last)[0]['wbs_name']))
        rows.append(('t', t))
    H = 46 + rowh * len(rows)
    width = left + days * px + 20
    s = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" font-family="Segoe UI,Arial" font-size="11">' % (width, H)]
    d = t0
    while (d - t0).days < days:
        xx = left + (d - t0).days * px
        s.append('<line x1="%.1f" y1="22" x2="%.1f" y2="%d" stroke="%s"/>' % (xx, xx, H, '#999' if d.month == 1 else '#e3e3e3'))
        s.append('<text x="%.1f" y="36" fill="#555">%s</text>' % (xx + 2, d.strftime('%b')))
        if d.month == 1 or d == t0:
            s.append('<text x="%.1f" y="16" font-weight="600">%d</text>' % (xx + 2, d.year))
        d = (d.replace(day=28) + dt.timedelta(days=5)).replace(day=1)
    y = 46
    for kind, v in rows:
        if kind == 'w':
            s.append('<rect x="0" y="%d" width="%d" height="%d" fill="#dfe7f1"/>' % (y, width, rowh))
            s.append('<text x="6" y="%d" font-weight="600">%s</text>' % (y + 14, html.escape(v[:150])))
        else:
            r = res[v['task_id']]
            crit = r['tf'] <= 0
            xs = left + (r['es'] - dt.datetime.combine(t0, dt.time())).total_seconds() / 86400 * px
            xe = left + (r['ef'] - dt.datetime.combine(t0, dt.time())).total_seconds() / 86400 * px
            xl = left + (r['lf'] - dt.datetime.combine(t0, dt.time())).total_seconds() / 86400 * px
            s.append('<text x="6" y="%d" fill="#333">%s</text>' % (y + 14, html.escape(v['task_code'])))
            s.append('<text x="62" y="%d">%s</text>' % (y + 14, html.escape(v['task_name'][:62])))
            s.append('<text x="440" y="%d" fill="#555">%s</text>' % (y + 14, r['es'].strftime('%d-%b-%y')))
            s.append('<text x="500" y="%d" fill="#555">%s</text>' % (y + 14, r['ef'].strftime('%d-%b-%y')))
            col = '#d43f3a' if crit else '#3b7dd8'
            if v['task_type'] in ('TT_Mile', 'TT_FinMile'):
                s.append('<path d="M%.1f %d l6 6 l-6 6 l-6 -6 z" fill="%s"/>' % (xe, y + 4, '#111' if not crit else col))
            else:
                if xl > xe + 1:
                    s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#8a8a8a" stroke-width="1.5"/>' % (xe, y + 10, xl, y + 10))
                s.append('<rect x="%.1f" y="%d" width="%.1f" height="10" rx="2" fill="%s"><title>%s  %s to %s  TF %.0fd</title></rect>'
                         % (xs, y + 5, max(xe - xs, 1.5), col, html.escape(v['task_code']), fdt(r['es']), fdt(r['ef']), r['tf'] / 8))
        y += rowh
    s.append('</svg>')
    fin = max(v['ef'] for v in res.values())
    head = ('<h2 style="font:600 18px Segoe UI,Arial;margin:8px 0">%s</h2><p style="font:13px Segoe UI,Arial;margin:0 0 8px">'
            'Activities %d | Relationships %d | Start %s | Finish %s | Critical %d | '
            '<span style="color:#d43f3a">red = critical</span>, <span style="color:#3b7dd8">blue = float</span>, grey line = total float. '
            'Dates recomputed by xerkit CPM (independent of P6).%s</p>'
            % (html.escape(title or prj['proj_short_name']), len(tid), len(x.rows('TASKPRED')),
               min(v['es'] for v in res.values()).strftime('%d-%b-%Y'), fin.strftime('%d-%b-%Y'),
               sum(1 for v in res.values() if v['tf'] <= 0), ''.join(' NOTE: ' + html.escape(n) for n in notes)))
    with open(out, 'w', encoding='utf-8') as f:
        f.write('<!doctype html><meta charset="utf-8"><title>%s</title><body style="margin:12px">%s<div style="overflow:auto">%s</div>'
                % (html.escape(prj['proj_short_name']), head, ''.join(s)))
    return out


# --------------------------------------------------------------- gantt PDF (A3)
def gantt_pdf(x, out_pdf, title=None, subtitle=None, size='A3', browser=None):
    """Paginated print Gantt: A3 landscape, summary page + detail pages, full Activity IDs and names,
    M1..Mn timescale from the project start, critical path in red. Dates = xerkit CPM (matches P6).
    Writes <out>.html and prints it to PDF with Edge/Chrome headless."""
    import subprocess, os, calendar
    res, notes, tid, cals = cpm(x)
    prj = x.rows('PROJECT')[0]
    W = {w['wbs_id']: w for w in x.rows('PROJWBS')}
    CAL = {c['clndr_id']: c for c in x.rows('CALENDAR')}

    def hpd(t):
        try:
            return float(CAL.get(t['clndr_id'], {}).get('day_hr_cnt') or 8) or 8.0
        except ValueError:
            return 8.0

    def path(wid):
        p = []
        while wid in W:
            p.append(W[wid])
            if W[wid]['proj_node_flag'] == 'Y':
                break
            wid = W[wid]['parent_wbs_id']
        return list(reversed(p))

    def wkey(wid):
        return tuple(int(w['seq_num'] or 0) for w in path(wid))

    act = [t for t in tid.values() if t['task_type'] not in ('TT_LOE', 'TT_WBS')]
    act.sort(key=lambda t: (wkey(t['wbs_id']), res[t['task_id']]['es'], t['task_code']))
    T0 = min(res[t['task_id']]['es'] for t in act)
    TF = max(res[t['task_id']]['ef'] for t in act)

    def addm(d, k):
        m = d.month - 1 + k
        y = d.year + m // 12
        m = m % 12 + 1
        return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))

    nm = 1
    while addm(T0, nm) < TF:
        nm += 1
    T1 = addm(T0, nm)
    span = {}
    for t in act:
        r = res[t['task_id']]
        for w in path(t['wbs_id']):
            a, b = span.get(w['wbs_id'], (r['es'], r['ef']))
            span[w['wbs_id']] = (min(a, r['es']), max(b, r['ef']))

    PW, PH = (1616, 1124) if size == 'A3' else (1124, 776)   # 4 units per mm
    HDR, FTR, TL, RH = 70, 56, 52, 22
    CX0, CX1 = 820, PW - 10

    def X(d):
        return CX0 + (d - T0).total_seconds() / (T1 - T0).total_seconds() * (CX1 - CX0)

    esc = html.escape

    def fd(d):
        return d.strftime('%d-%b-%y')

    def text(xx, yy, s, **k):
        a = ' '.join('%s="%s"' % (kk.replace('_', '-'), v) for kk, v in k.items())
        return '<text x="%.1f" y="%.1f" %s>%s</text>' % (xx, yy, a, esc(s))

    def name_text(xx, yy, s, maxw, fs=11, bold=False):
        est = len(s) * fs * (0.52 if bold else 0.46)
        fit = ' textLength="%d" lengthAdjust="spacingAndGlyphs"' % maxw if est > maxw else ''
        return '<text x="%.1f" y="%.1f" font-size="%s"%s%s>%s</text>' % (xx, yy, fs, ' font-weight="700"' if bold else '', fit, esc(s))

    pname = title or prj['proj_short_name']

    def timeline(y):
        s = ['<rect x="0" y="%d" width="%d" height="%d" fill="#1f3a5f"/>' % (y, PW, TL)]
        for lbl, xx, an in (('Activity ID', 8, 'start'), ('Activity Name', 104, 'start'), ('Orig Dur', 600, 'middle'),
                            ('Start', 661, 'middle'), ('Finish', 730, 'middle'), ('Total Float', 793, 'middle')):
            s.append(text(xx, y + 32, lbl, fill='#fff', font_size=11, font_weight='700', text_anchor=an))
        d = T0.replace(day=1, hour=0, minute=0)
        while d < T1:
            nd = addm(d, 1)
            a, b = max(X(d), CX0), min(X(nd), CX1)
            if b - a > 18:
                s.append(text((a + b) / 2, y + 17, d.strftime('%b-%y'), fill='#cfe0f3', font_size=9.5, text_anchor='middle'))
            d = nd
        for k in range(nm):
            a, b = X(addm(T0, k)), X(addm(T0, k + 1))
            s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#8fa7c4"/>' % (a, y + 24, a, y + TL))
            s.append(text((a + b) / 2, y + 43, 'M%d' % (k + 1), fill='#fff', font_size=11, font_weight='700', text_anchor='middle'))
        s.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#8fa7c4"/>' % (CX0, y + 24, CX1, y + 24))
        return s

    def grid(y0, y1):
        s = []
        for k in range(nm + 1):
            a = X(addm(T0, k))
            s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#c9d3df" stroke-width="0.8"/>' % (a, y0, a, y1))
        for xx in (96, 572, 628, 694, 766, CX0):
            s.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#d5dbe3" stroke-width="0.8"/>' % (xx, y0, xx, y1))
        return s

    def act_row(t, y, idx):
        r = res[t['task_id']]
        crit = r['tf'] <= 0
        s = []
        if idx % 2:
            s.append('<rect x="0" y="%d" width="%d" height="%d" fill="#f6f8fb"/>' % (y, PW, RH))
        typ = t['task_type']
        dur = float(t['target_drtn_hr_cnt'] or 0) / hpd(t)
        s.append(text(8, y + 15, t['task_code'], font_size=11, fill='#c00000' if crit else '#222'))
        s.append(name_text(104, y + 15, t['task_name'], 462, 11))
        s.append(text(600, y + 15, '%g' % round(dur, 1), font_size=10.5, text_anchor='middle'))
        s.append(text(661, y + 15, '' if typ == 'TT_FinMile' else fd(r['es']), font_size=10.5, text_anchor='middle'))
        s.append(text(730, y + 15, '' if typ == 'TT_Mile' else fd(r['ef']), font_size=10.5, text_anchor='middle'))
        s.append(text(793, y + 15, '%g' % round(r['tf'] / hpd(t), 1), font_size=10.5, text_anchor='middle', fill='#c00000' if crit else '#333'))
        col = '#d43f3a' if crit else '#3b7dd8'
        xs, xe, xl = X(r['es']), X(r['ef']), X(r['lf'])
        if typ in ('TT_Mile', 'TT_FinMile'):
            xm = xs if typ == 'TT_Mile' else xe
            s.append('<path d="M%.1f %d l7 7 l-7 7 l-7 -7 z" fill="%s"/>' % (xm, y + 4, col if crit else '#111'))
            lab = fd(r['es'] if typ == 'TT_Mile' else r['ef'])
            if xm + 60 < CX1:
                s.append(text(xm + 10, y + 15, lab, font_size=9, fill='#333'))
            else:
                s.append(text(xm - 10, y + 15, lab, font_size=9, fill='#333', text_anchor='end'))
        else:
            if xl > xe + 1:
                s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#9b9b9b" stroke-width="1.2"/>' % (xe, y + 11, xl, y + 11))
            s.append('<rect x="%.1f" y="%d" width="%.1f" height="10" rx="1.5" fill="%s"/>' % (xs, y + 6, max(xe - xs, 2), col))
        return s

    def wbs_row(w, y, lvl):
        a, b = span[w['wbs_id']]
        s = ['<rect x="0" y="%d" width="%d" height="%d" fill="%s"/>' % (y, PW, RH, ('#c7d6ea', '#dbe5f2', '#e9eff7', '#f1f5fa')[min(lvl, 3)])]
        s.append(name_text(8 + 12 * lvl, y + 15, w['wbs_name'], 556 - 12 * lvl, 11, True))
        s.append(text(661, y + 15, fd(a), font_size=10.5, font_weight='700', text_anchor='middle'))
        s.append(text(730, y + 15, fd(b), font_size=10.5, font_weight='700', text_anchor='middle'))
        xa, xb = X(a), X(b)
        s.append('<rect x="%.1f" y="%d" width="%.1f" height="5" fill="#1f3a5f"/>' % (xa, y + 9, max(xb - xa, 2)))
        s.append('<path d="M%.1f %d l0 9 l5 -4 z M%.1f %d l0 9 l-5 -4 z" fill="#1f3a5f"/>' % (xa, y + 9, xb, y + 9))
        return s

    root = [w for w in W.values() if w['proj_node_flag'] == 'Y'][0]
    detail, last = [], None
    for t in act:
        p = path(t['wbs_id'])[1:]
        if t['wbs_id'] != last:
            lastp = path(last)[1:] if last else []
            same = True
            for i, w in enumerate(p):
                if not (same and i < len(lastp) and lastp[i]['wbs_id'] == w['wbs_id']):
                    same = False
                    detail.append(('w', w, i))
            last = t['wbs_id']
        detail.append(('t', t, 0))

    def kids(pid):
        return sorted([w for w in W.values() if w['parent_wbs_id'] == pid and w['wbs_id'] in span],
                      key=lambda w: int(w['seq_num'] or 0))

    summary = []
    for w1 in kids(root['wbs_id']):
        summary.append(('w', w1, 0))
        for w2 in kids(w1['wbs_id']):
            summary.append(('w', w2, 1))
    miles = [t for t in act if t['task_type'] in ('TT_Mile', 'TT_FinMile')]
    if miles:
        summary.append(('h', 'Key milestones', 0))
        summary += [('t', t, 0) for t in sorted(miles, key=lambda t: (res[t['task_id']]['ef'], t['task_code']))]

    per = (PH - HDR - FTR - TL - 10) // RH

    def chunks(rows):
        return [rows[i:i + per] for i in range(0, len(rows), per)] or [[]]

    pages = [('Summary', c) for c in chunks(summary)] + [('Detail', c) for c in chunks(detail)]
    N = len(pages)
    ncrit = sum(1 for t in act if res[t['task_id']]['tf'] <= 0)
    fname = os.path.basename(getattr(x, 'path', '') or prj['proj_short_name'])
    out_html = os.path.splitext(out_pdf)[0] + '.html'
    H = ['<!doctype html><meta charset="utf-8"><title>%s</title><style>@page{size:%s landscape;margin:0}'
         'html,body{margin:0;padding:0}.pg{width:%dmm;height:%dmm;page-break-after:always;overflow:hidden}'
         '.pg:last-child{page-break-after:auto}svg{display:block}</style><body>' % (esc(pname), size, PW // 4 + 16, PH // 4 + 16)]
    for pi, (kind, rows) in enumerate(pages, 1):
        s = ['<div class="pg"><svg xmlns="http://www.w3.org/2000/svg" width="%dmm" height="%dmm" viewBox="0 0 %d %d" '
             'font-family="Calibri,Segoe UI,Arial" font-size="11"><g transform="translate(32,32)">' % (PW // 4 + 16, PH // 4 + 16, PW + 64, PH + 64)]
        s.append('<rect x="0" y="0" width="%d" height="%d" fill="#fff"/>' % (PW, PH))
        s.append(text(10, 30, pname, font_size=20, font_weight='700', fill='#1f3a5f'))
        s.append(text(10, 55, (subtitle + '  |  ' if subtitle else '') +
                      ('Summary: WBS levels 1-2 and key milestones' if kind == 'Summary' else 'Detailed programme: all activities'),
                      font_size=12, fill='#444'))
        s.append(text(PW - 10, 30, 'Start %s   Finish %s   Duration %d months' % (fd(T0), fd(TF), nm),
                      font_size=12.5, font_weight='700', text_anchor='end', fill='#1f3a5f'))
        s.append(text(PW - 10, 55, 'Activities %d  |  Relationships %d  |  Critical %d' % (len(act), len(x.rows('TASKPRED')), ncrit),
                      font_size=11.5, text_anchor='end', fill='#444'))
        y0 = HDR
        s += timeline(y0)
        y = y0 + TL
        body = []
        for i, (k, v, lvl) in enumerate(rows):
            if k == 'w':
                body += wbs_row(v, y, lvl)
            elif k == 'h':
                body.append('<rect x="0" y="%d" width="%d" height="%d" fill="#1f3a5f"/>' % (y, PW, RH))
                body.append(text(8, y + 15, v, font_size=11.5, font_weight='700', fill='#fff'))
            else:
                body += act_row(v, y, i)
            y += RH
        s += body[:0]
        s += [b for b in body if b.startswith('<rect') and 'f6f8fb' in b]
        s += grid(y0 + TL, y)
        s += [b for b in body if not (b.startswith('<rect') and 'f6f8fb' in b)]
        s.append('<line x1="0" y1="%d" x2="%d" y2="%d" stroke="#1f3a5f" stroke-width="1"/>' % (y, PW, y))
        fy = PH - FTR + 8
        s.append('<rect x="0" y="%d" width="%d" height="1.5" fill="#1f3a5f"/>' % (fy, PW))
        lx = 10
        for c, kd, lb in (('#d43f3a', 'rect', 'Critical activity'), ('#3b7dd8', 'rect', 'Non-critical activity'),
                          ('#9b9b9b', 'line', 'Total float'), ('#1f3a5f', 'sum', 'WBS summary'), ('#111', 'mile', 'Milestone')):
            if kd == 'rect':
                s.append('<rect x="%d" y="%d" width="26" height="10" fill="%s"/>' % (lx, fy + 12, c))
            elif kd == 'line':
                s.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1.5"/>' % (lx, fy + 17, lx + 26, fy + 17, c))
            elif kd == 'sum':
                s.append('<rect x="%d" y="%d" width="26" height="5" fill="%s"/>' % (lx, fy + 14, c))
            else:
                s.append('<path d="M%d %d l7 7 l-7 7 l-7 -7 z" fill="%s"/>' % (lx + 13, fy + 10, c))
            s.append(text(lx + 32, fy + 21, lb, font_size=10.5))
            lx += 44 + int(len(lb) * 6)
        s.append(text(10, fy + 42, 'Programme file: %s  |  Dates: early start/finish of the submitted XER  |  '
                      'Durations and float in working days  |  M1 = month starting %s' % (fname, fd(T0)), font_size=9.5, fill='#555'))
        s.append(text(PW - 10, fy + 21, 'Page %d of %d' % (pi, N), font_size=11, font_weight='700', text_anchor='end'))
        s.append('</g></svg></div>')
        H.append(''.join(s))
    with open(out_html, 'w', encoding='utf-8') as f:
        f.write(''.join(H))
    import shutil
    cands = [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
             r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
             r'C:\Program Files\Google\Chrome\Application\chrome.exe',
             r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
             '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
             '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    cands += [shutil.which(n) for n in ('msedge', 'microsoft-edge', 'google-chrome', 'chromium', 'chromium-browser', 'chrome') if shutil.which(n)]
    exe = browser or next((p for p in cands if p and os.path.exists(p)), None)
    if not exe:
        print('No Edge/Chrome found: open %s in a browser and print it to PDF (A3 landscape, no margins).' % out_html)
    if exe:
        subprocess.run([exe, '--headless=new', '--disable-gpu', '--no-pdf-header-footer',
                        '--print-to-pdf=' + os.path.abspath(out_pdf),
                        'file:///' + os.path.abspath(out_html).replace('\\', '/')], timeout=180, capture_output=True)
    return out_pdf, N, notes


# -------------------------------------------------------------------------- CLI
if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    if len(sys.argv) < 3 or sys.argv[1] in ('-h', '--help', 'help'):
        print(__doc__)
        sys.exit(0)
    cmd = sys.argv[1]
    x = Xer(sys.argv[2])
    if cmd == 'summary':
        print(' | '.join(x.hdr))
        print('encoding=%s bytes=%d' % (x.enc, len(x.raw)))
        for n, t in x.tables.items():
            print('%-14s rows=%6d fields=%3d' % (n, len(t['rows']), len(t['fields'])))
    elif cmd == 'roundtrip':
        print('BYTE-IDENTICAL' if x.dumps() == x.raw else 'DIFFERENT (%d vs %d bytes)' % (len(x.dumps()), len(x.raw)))
    elif cmd == 'validate':
        e, w, i = validate(x)
        print('ERRORS: %d' % len(e))
        for s in e:
            print('  ' + s)
        print('WARNINGS: %d' % len(w))
        for s in w[:20]:
            print('  ' + s)
        for s in i:
            print('  info: ' + s)
    elif cmd == 'cpm':
        res, notes, tid, mism, ex = cpm_compare(x)
        for n in notes:
            print('NOTE: ' + n)
        print('activities scheduled: %d' % len(res))
        print('computed finish: %s' % fdt(max(v['ef'] for u, v in res.items() if tid[u]['task_type'] not in ('TT_LOE', 'TT_WBS'))))
        print('critical (TF<=0): %d' % sum(1 for v in res.values() if v['tf'] <= 0))
        print('differences vs dates stored in file: %s' % (dict(mism) or 'NONE - early/late dates and total float all match'))
        for s in ex:
            print(s)
    elif cmd == 'reschedule':
        n = reschedule(x)
        x.save(sys.argv[3])
        print('fields changed: %d -> %s' % (n, sys.argv[3]))
    elif cmd == 'diff':
        print(diff(x, Xer(sys.argv[3])))
    elif cmd == 'diffcode':
        print(diffcode(x, Xer(sys.argv[3])))
    elif cmd == 'gantt':
        print(gantt_html(x, sys.argv[3]))
    elif cmd == 'ganttpdf':
        print(gantt_pdf(x, sys.argv[3], *(sys.argv[4:6])))
    else:
        print('Unknown command %r. Run: python xerkit.py --help' % cmd)
        sys.exit(2)
