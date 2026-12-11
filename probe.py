#!/usr/bin/env python3
"""MTI OpsVision - port checks run by GitHub Actions (no PC inside any network needed).

Reads the systems and ports from the secret MDC_TARGETS (the file mdc-targets.json downloaded from the dashboard),
tries a TCP connection to every port (same test as the old network-check .bat files), and writes the results to a
GitHub Gist (mdc-results.json). The dashboard reads that Gist while someone is signed in.

The job keeps running and repeats the round every INTERVAL seconds for LOOP_MINUTES minutes, so it does not depend on
GitHub's (often late or skipped) 5-minute timer: a new job is started every 30 minutes and takes over.

Environment: MDC_TARGETS (JSON text), GIST_ID, GIST_TOKEN, LOOP_MINUTES (default 0 = one round), DRY_RUN=1 (print only).
Only the standard library is used.
"""
import json, os, socket, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor


def tcp(host, port, timeout_ms):
    t0 = time.time()
    try:
        with socket.create_connection((host, int(port)), timeout=max(1.0, timeout_ms / 1000.0)):
            pass
        ms = int((time.time() - t0) * 1000)
        return ms <= timeout_ms, ms, '' if ms <= timeout_ms else 'too slow'
    except Exception as e:  # refused, timed out, unreachable, DNS error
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
        if not ok:  # a failed port is tried once more after one second, so a single lost packet is not an alarm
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
    miss = [k for k in ('GIST_ID', 'GIST_TOKEN') if not (os.environ.get(k) or '').strip()]
    if miss and not os.environ.get('DRY_RUN'):
        sys.exit('ERROR: repository secret(s) %s are empty or missing, so results cannot be saved to the Gist. '
                 'Add them in Settings > Secrets and variables > Actions > Repository secrets, then run the workflow again.' % ', '.join(miss))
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
            except Exception as e:  # keep going: one failed upload must not stop the loop
                hint = ''
                if getattr(e, 'code', 0) in (401, 403, 404):
                    hint = ' (check GIST_ID, and that GIST_TOKEN has the gist permission and belongs to the Gist owner)'
                print('  Gist update FAILED: %s%s' % (e, hint), flush=True)
                if loop_s == 0:
                    return 1
        wait = interval - (time.time() - t0)
        if time.time() + max(wait, 0) >= end:
            break
        time.sleep(max(1, wait))
    return 0


if __name__ == '__main__':
    sys.exit(main())
