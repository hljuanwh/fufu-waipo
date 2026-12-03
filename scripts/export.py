#!/usr/bin/env python3
"""把 Obsidian 里的技能清单、本周要点和早教计划导出到外婆页。

内容没变就什么都不做；变了才写文件。加 --push 会顺手 commit 并推到 GitHub（推失败重试 3 次）。
每晚 23:30 的 jz-night 任务会跑：python3 ~/Documents/Claude/福福外婆页/scripts/export.py --push
解析规则跟工作台插件一致（parseList / parseTips / parseZjPlan / parseZjSched / parseZjLog），改了要一起改。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

VAULT = os.path.expanduser('~/Documents/Sherry')
SKILLS = os.path.join(VAULT, '12-工作台/育儿/技能清单.md')
TIPS = os.path.join(VAULT, '12-工作台/育儿/本周要点.md')
ZJ_PLAN = os.path.join(VAULT, '12-工作台/育儿/早教计划.md')
ZJ_SCHED = os.path.join(VAULT, '12-工作台/育儿/早教每日安排.md')
ZJ_LOG = os.path.join(VAULT, '12-工作台/育儿/早教记录.md')
ZJ_TOYS = os.path.join(VAULT, '12-工作台/育儿/早教玩具.md')
TOY_LIST = os.path.join(VAULT, '12-工作台/育儿/福福玩具管理/福福玩具清单.md')
ZJ_STAR = re.compile(r'儿保\s*(18|21|24)\s*月')   # 24 月龄儿保要测的
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, 'docs', 'data.json')
PAGE = Path(REPO) / 'docs' / 'index.html'
OFFLINE_DATA = re.compile(r'(<script id="offline-data" type="application/json">).*?(</script>)', re.S)
TOY_ASSETS = os.path.join(REPO, 'docs', 'zj-toys')
BABY = {'name': '福福', 'birth': '2024-11-10'}
LEVELS = ['不会', '会', '熟练']
FIELD = re.compile(r'\s*\[([^\[\]:]+?)::\s*([^\]]*)\]')


def split_fields(text):
    f = {}
    def take(m):
        f[m.group(1).strip()] = m.group(2).strip()
        return ''
    return FIELD.sub(take, text).strip(), f


def month_of(sec):
    m = re.match(r'\s*(\d+)', sec)
    return int(m.group(1)) if m else 0


def read_skills():
    out, sec = [], ''
    with open(SKILLS, encoding='utf-8') as fh:
        for line in fh.read().split('\n'):
            h = re.match(r'^##\s+(.+?)\s*$', line)
            if h:
                sec = h.group(1)
                continue
            m = re.match(r'^- (?!\[[ xX]\] )(.+)$', line)
            if not m:
                continue
            name, f = split_fields(m.group(1))
            if not name:
                continue
            month = month_of(sec)
            out.append({'k': f'{month}|{name}', 'month': month, 'name': name, 'dim': f.get('维度') or '其他',
                        'level': f.get('等级') if f.get('等级') in LEVELS else '不会'})
    return out


def read_tips():
    with open(TIPS, encoding='utf-8') as fh:
        text = fh.read()
    out = []
    for blk in re.split(r'^## ', text, flags=re.M)[1:]:
        title, *rest = blk.split('\n')
        body, f = split_fields('\n'.join(rest))
        lo, hi = (re.split(r'[–-]', f.get('月龄', '')) + ['', ''])[:2]
        out.append({'title': title.strip(), 'topic': f.get('主题') or '其他',
                    'lo': int(lo) if lo.strip().isdigit() else 0, 'hi': int(hi) if hi.strip().isdigit() else 999, 'body': body.strip()})
    return out


def read(path):
    try:
        with open(path, encoding='utf-8') as fh:
            return fh.read()
    except FileNotFoundError:
        return ''


def cells(line):
    return [x.strip() for x in re.sub(r'\|\s*$', '', re.sub(r'^\s*\|', '', line)).split('|')]

def toy_photo(link, thumbnail=False):
    source = next((p for p in (
        os.path.join(VAULT, link),
        os.path.join(os.path.dirname(TOY_LIST), 'images', link),
    ) if os.path.isfile(p) and os.path.commonpath((os.path.realpath(p), os.path.realpath(VAULT))) == os.path.realpath(VAULT)), None)
    if source is None or os.path.splitext(source)[1].lower() not in ('.jpg', '.jpeg', '.png', '.webp'):
        return None
    with open(source, 'rb') as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()[:20]
    os.makedirs(TOY_ASSETS, exist_ok=True)
    if thumbnail:
        digest += '-thumb'
    name = f'{digest}.jpg'
    target = os.path.join(TOY_ASSETS, name)
    if not os.path.isfile(target):
        sips = shutil.which('sips')
        if sips:
            subprocess.run([sips, '-Z', '144' if thumbnail else '1120', '-s', 'format', 'jpeg', '-s', 'formatOptions', '78',
                            source, '--out', target], capture_output=True, check=True)
        else:
            name = digest + os.path.splitext(source)[1].lower()
            shutil.copyfile(source, os.path.join(TOY_ASSETS, name))
    return f'zj-toys/{name}'


def read_toys(log):
    inventory = {}
    for line in read(TOY_LIST).splitlines():
        m = re.match(r'^\|\s*\d{3}\s*\|\s*([^|]+?)\s*\|[^|]+\|\s*(⭐+|🌟+)\s*\|', line)
        if m:
            inventory[m[1]] = (len(m[2]), re.findall(r'!\[\[([^|\]\\]+)(?:\\?\|[^\]]+)?\]\]', line))
    out, cat = [], ''
    for line in read(ZJ_TOYS).splitlines():
        if line.startswith('### '):
            cat = line[4:].strip()
            continue
        if not cat or not line.startswith('|') or len(cells(line)) != 3:
            continue
        name, play, ok = cells(line)
        stars, links = inventory.get(name, (0, []))
        if stars not in (2, 3) or not play:
            continue
        text = f'【玩具】{name}'
        key = f'{cat}|{text}'
        record = log.get(key, {})
        photos = [path for link in links if (path := toy_photo(link))]
        thumb = next((path for link in links if (path := toy_photo(link, thumbnail=True))), None)
        out.append({'key': key, 'cat': cat, 'n': '', 'text': text, 'ok': ok, 'play': play,
                    'toy': {'title': name, 'stars': stars, 'photos': photos, 'thumb': thumb},
                    'lv': record.get('lv', '不会'), 'date': record.get('date', '')})
    return out


def read_zj(skills):
    """早教：梯子（早教计划.md 的 ### 类别 · 教具 + 表格）、一周课表、桔子在工作台填的熟练度（早教记录.md 最后一次）"""
    names = sorted(skills, key=lambda x: -len(x['name']))
    log, skips = {}, {}
    for line in read(ZJ_LOG).split('\n'):
        m = re.match(r'^- (\d{4}-\d{2}-\d{2}) (.+?)：(.+?)\s*\[熟练度::\s*(不会|会|熟练)\]\s*$', line)
        if m:
            key = f'{m.group(2)}|{m.group(3).strip()}'
            if key not in log or m.group(1) >= log[key]['date']:
                log[key] = {'lv': m.group(4), 'date': m.group(1)}
        skip = re.match(r'^- (\d{4}-\d{2}-\d{2}) (.+?)：(.+?)\s*\[跳过::\s*(\d+)\]\s*$', line)
        if skip:
            key = f'{skip.group(2)}|{skip.group(3).strip()}'
            t = int(skip.group(4))
            if key not in skips or t >= skips[key]['t']:
                skips[key] = {'date': skip.group(1), 't': t}
    level = {x['k']: x['level'] for x in skills}
    cats, cur = [], None
    plan = read(ZJ_PLAN)
    for line in plan.split('\n'):
        h = re.match(r'^###\s+(.+?)\s*$', line)
        if h:
            name, *rest = h.group(1).split(' · ')
            cur = {'name': name.strip(), 'tools': ' · '.join(rest).strip(), 'rungs': []}
            cats.append(cur)
            continue
        if re.match(r'^##?\s', line):
            cur = None
            continue
        if not cur or not re.match(r'^\s*\|', line):
            continue
        c = cells(line)
        if len(c) < 4 or c[0] == '阶' or re.fullmatch(r'[-:\s]*', c[0]):
            continue
        ref, at = c[3], c[3].find('技能清单')
        sk = next((x for x in names if at >= 0 and ref.find(f'「{x["name"]}」', at) >= 0), None) if at >= 0 else None
        text = re.sub(r'^★\s*', '', c[1])
        key = f'{cur["name"]}|{text}'
        pre = c[0] == '✓'
        lv = level.get(sk['k']) if sk else (log[key]['lv'] if key in log else ('熟练' if pre else '不会'))
        cur['rungs'].append({'key': key, 'n': c[0], 'pre': pre, 'text': text, 'ok': '' if c[2] == '—' else c[2], 'ref': ref,
                             'star': c[1].startswith('★') or bool(ZJ_STAR.search(ref)), 'skill': sk['k'] if sk else '',
                             'lv': lv or '不会', 'date': log.get(key, {}).get('date', '')})
    sched = read(ZJ_SCHED)
    start = re.search(r'^开始:\s*(\d{4}-\d{2}-\d{2})', sched, re.M)
    days = {}
    for line in sched.split('\n'):
        if not re.match(r'^\s*\|', line):
            continue
        c = cells(line)
        w = re.search(r'周([一二三四五六])', c[0] if c else '')
        if w:
            days['日一二三四五六'.index(w.group(1))] = [x for x in c[1:] if x]
    section = re.split(r'^## 儿保会测什么[^\n]*\n', plan, maxsplit=1, flags=re.M)
    assessment = re.findall(r'^\|\s*((?:18|21|24|27)\s*·\s*[^|]+?)\s*\|',
                            re.split(r'^## ', section[1], maxsplit=1, flags=re.M)[0], re.M) if len(section) > 1 else []
    return {'start': start.group(1) if start else '', 'days': days, 'A': days.get(1, []), 'B': days.get(2, []),
            'cats': [x for x in cats if x['rungs']], 'toys': read_toys(log), 'assessment': assessment, 'skips': skips}


def git(*args):
    return subprocess.run(['git', '-C', REPO, *args], capture_output=True, text=True)


def push():
    """有没推上去的 commit 就推（上次网络失败的也会补推）"""
    git('fetch', '-q', 'origin', 'main')
    ahead = git('rev-list', '--count', 'origin/main..main').stdout.strip()
    if ahead in ('', '0'):
        return 0
    for _ in range(3):
        p = git('push', 'origin', 'main')
        if p.returncode == 0:
            print('已推到 GitHub，外婆页一两分钟后更新')
            return 0
        time.sleep(5)
    print('推送失败（网络？），已在本地 commit，下次再推：', p.stderr.strip()[-200:])
    return 1


def refresh_offline_data(data):
    page = PAGE.read_text(encoding='utf-8')
    snapshot = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    updated_page, count = OFFLINE_DATA.subn(lambda m: m[1] + snapshot + m[2], page)
    if count != 1:
        raise ValueError('外婆页需要一处本地清单')
    if updated_page == page:
        return False
    PAGE.write_text(updated_page, encoding='utf-8')
    return True


def main():
    pushing = '--push' in sys.argv
    skills = read_skills()
    if not skills:
        print('技能清单读出来是空的（iCloud 没下载？），不导出')
        return 1
    data = {**BABY, 'skills': skills, 'tips': read_tips(), 'zj': read_zj(skills)}
    data = json.loads(json.dumps(data, ensure_ascii=False))   # 课表的星期几变成字符串键，跟读回来的旧文件比得上
    old = None
    if os.path.exists(OUT):
        with open(OUT, encoding='utf-8') as fh:
            old = json.load(fh)
    unchanged = old and {k: v for k, v in old.items() if k != 'updated'} == data
    if unchanged:
        data = old
    else:
        data['updated'] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
        with open(OUT, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.write('\n')
    offline_changed = refresh_offline_data(data)
    if unchanged and not offline_changed:
        print(f'没有变化（{len(skills)} 项技能、{len(data["tips"])} 条要点）')
        return push() if pushing else 0
    print(f'已导出：{len(skills)} 项技能、{len(data["tips"])} 条要点、{len(data["zj"]["cats"])} 类早教')
    if not pushing:
        return 0
    git('add', 'docs/data.json')
    if offline_changed:
        git('add', 'docs/index.html')
    if os.path.isdir(TOY_ASSETS):
        git('add', 'docs/zj-toys')
    c = git('commit', '-m', f'更新清单 {data["updated"][:10]}\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>')
    if c.returncode != 0 and 'nothing to commit' not in c.stdout:
        print('commit 失败：', c.stderr.strip())
        return 1
    return push()


if __name__ == '__main__':
    sys.exit(main())
