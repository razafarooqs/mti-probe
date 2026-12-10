#!/usr/bin/env python3
import json, os, socket, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor


def tcp(host, port, timeout_ms):
    t0 = time.time()
    try:
        with socket.create_connection((host, int(port)), timeout=max(1.0, timeout_ms / 1000.0)):
            pass
        ms = int((time.time() - t0) * 1000)
        return ms <= timeout_ms, ms, '' if ms <= timeout_ms else 'too slow'
    except Exception as e:
        return False, int((time.time() - t0) * 1000), (type(e).__name__ + ' ' + str(e))[:70]


def http(url):
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'MTI-MDC-Probe/1.0'})
        with urllib.request.urlopen(req, timeout=8) as r:
            return 200 <= r.status < 400, int((time.time() - t0) * 1000), ''
    except Exception as e:
        return False, int((time.time() - t0) * 1000), (type(e).__name__ + ' ' + str(e))[:70]


def one_round(cfg):
    jobs = []
    for s in cfg.get('systems', []):
        for p in s.get('ports', []):
            jobs.append((s['id'], s['host'], int(p['port']), int(p.get('timeout') or 3000)))

    def run(j):
        sid, host, port, to = j
        ok, ms, err = tcp(host, port, to)
        if not ok:
            time.sleep(1)
            ok, ms, err = tcp(host, port, to)
        row = {'sys': sid, 'port': port, 'ok': ok, 'ms': ms}
        if not ok:
            row['err'] = err or 'no answer'
        return row

    with ThreadPoolExecutor(max_workers=32) as ex:
        out = list(ex.map(run, jobs))
    for s in cfg.get('systems', []):
        if s.get('http'):
            ok, ms, err = http(s['http'])
            row = {'sys': s['id'], 'port': 0, 'ok': ok, 'ms': ms}
            if not ok:
                row['err'] = err or 'no answer'
            out.append(row)
    return out


def upload(payload):
    body = json.dumps({'files': {'mdc-results.json': {'content': payload}}}).encode('utf-8')
    req = urllib.request.Request(
        'https://api.github.com/gists/' + os.environ['GIST_ID'], data=body, method='PATCH',
        headers={'Authorization': 'Bearer ' + os.environ['GIST_TOKEN'], 'Accept': 'application/vnd.github+json',
                 'User-Agent': 'MTI-MDC-Probe', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def main():
    cfg = json.loads(os.environ['MDC_TARGETS'])
    interval = max(30, int(cfg.get('interval') or 60))
    loop_s = max(0, int(float(os.environ.get('LOOP_MINUTES') or 0) * 60))
    end = time.time() + loop_s
    dry = bool(os.environ.get('DRY_RUN'))
    n = 0
    while True:
        t0 = time.time()
        out = one_round(cfg)
        n += 1
        payload = json.dumps({'ts': int(time.time()), 'agent': 'GitHub Actions', 'results': out}, separators=(',', ':'))
        down = [r for r in out if not r['ok']]
        stamp = time.strftime('%H:%M:%S', time.gmtime())
        print('[%s UTC] round %d: %d checks, %d failed' % (stamp, n, len(out), len(down)), flush=True)
        for r in down:
            print('  FAILED  system %s port %s  %s' % (r['sys'], r['port'], r.get('err', '')), flush=True)
        if dry:
            print(payload)
        else:
            try:
                print('  Gist updated (HTTP %d)' % upload(payload), flush=True)
            except Exception as e:
                print('  Gist update FAILED: %s' % e, flush=True)
                if loop_s == 0:
                    return 1
        wait = interval - (time.time() - t0)
        if time.time() + max(wait, 0) >= end:
            break
        time.sleep(max(1, wait))
    return 0


if __name__ == '__main__':
    sys.exit(main())
