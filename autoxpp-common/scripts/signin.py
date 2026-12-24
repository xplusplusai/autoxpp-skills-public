#!/usr/bin/env python3
"""Sign in on the Microsoft login page without showing the password to the caller.

Usage:
    python signin.py --role admin
    python signin.py --role test --env <env-name>
    python signin.py --role admin --session <playwright-cli session name>

Run it when the current tab of the open playwright-cli browser shows the
Microsoft login page. It handles the account, password and "Stay signed in?"
pages. Run it from the folder in which the browser was opened.

The account comes from ~/.autoxpp/ude-configs.json -> udeConfigs[].login
(adminUser / adminPassword or testUser / testPassword).

Output: exactly one line.
    SIGNED_IN role=<role> host=<host>
    ALREADY_SIGNED_IN host=<host>      the tab is on the environment, no login page
                                       (this does not say which account is signed in)
    FAILED: <reason>                   see REASONS

How the password stays out of the transcript: the browser fetches it from a
one-time address on this machine and types it itself. It is never a command
argument, never in the code that playwright-cli prints or logs, never written to
a file, and never in the output. It is typed only on a Microsoft login host.

Exit code: 0 = signed in, 1 = sign-in failed, 2 = could not start.
Standard library only.
"""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

CONFIG = os.path.expanduser('~/.autoxpp/ude-configs.json')

# The password is typed on these hosts only.
LOGIN_HOSTS = [
    'login.microsoftonline.com',
    'login.microsoftonline.us',
    'login.partner.microsoftonline.cn',
]

REASONS = {
    'config-missing': 'ude-configs.json not found',
    'config-unreadable': 'ude-configs.json is not valid JSON',
    'env-not-found': 'no such environment in ude-configs.json',
    'account-not-configured': 'user or password is empty for this role',
    'cli-not-found': 'playwright-cli or node is not installed',
    'browser-not-open': 'no open playwright-cli browser for this folder or session',
    'browser-error': 'playwright-cli did not return a result',
    'not-on-login-page': 'the current tab is not on a Microsoft login page',
    'user-rejected': 'the login page does not accept the account name',
    'password-rejected': 'the login page does not accept the password',
    'wrong-account-shown': 'the password page is for another account',
    'other-sign-in-page': 'the account is sent to a sign-in page that is not supported',
    'more-steps-needed': 'the login page asks for something else, for example MFA',
    'password-not-delivered': 'the browser could not fetch the password',
}

# Runs inside playwright-cli. It must return only fixed codes: error texts from
# Playwright can contain the value that was being typed.
PAGE_CODE = r"""async page => {
  const P = __PARAMS__;
  const hostOf = () => { const m = /^https:\/\/([^\/:?#]+)(?::\d+)?(?:[\/?#]|$)/i.exec(page.url()); return m ? m[1].toLowerCase() : ''; };
  const onLogin = () => P.loginHosts.includes(hostOf());
  const seen = async s => { try { return await page.locator(s).first().isVisible(); } catch (e) { return false; } };
  const textOf = async s => { try { return (await page.locator(s).first().textContent({ timeout: 1000 })) || ''; } catch (e) { return ''; } };
  const press = async s => { try { await page.locator(s).first().click({ timeout: 5000 }); return true; } catch (e) { return false; } };
  const PASS = 'input[name="passwd"]:not([aria-hidden="true"])', USER = 'input[name="loginfmt"]:not([aria-hidden="true"])', NEXT = '#idSIButton9';
  const wipe = async () => { try { if (await seen(PASS)) await page.locator(PASS).first().fill('', { timeout: 2000 }); } catch (e) {} };
  const end = async (code, host) => { await wipe(); return 'signin:' + code + ':' + (host || ''); };
  const rounds = Math.ceil(P.seconds * 2);

  let first = true, userSent = false, passSent = false, tilePicked = false, away = 0;
  for (let i = 0; i < rounds; i++) {
    if (!onLogin()) {
      const host = hostOf();
      away++;
      if (away >= 6) {
        if (P.homeHosts.includes(host)) return end(first ? 'already' : 'ok', host);
        if (first) return end('not-on-login-page');
        return passSent && host ? end('ok', host) : end('other-sign-in-page');
      }
      await page.waitForTimeout(500);
      continue;
    }
    first = false;
    away = 0;
    if (await seen('#usernameError')) return end('user-rejected');
    if (await seen('#passwordError')) return end('password-rejected');

    if (await seen(PASS)) {
      if (!passSent) {
        const shown = (await textOf('#displayName')).trim().toLowerCase();
        if (shown && shown !== P.user.toLowerCase()) return end('wrong-account-shown');
        let secret = null;
        try {
          const r = await page.request.get(P.url, { timeout: 10000 });
          if (r.ok()) secret = JSON.parse(await r.text()).p;
          await r.dispose();
        } catch (e) {}
        if (!secret) return end('password-not-delivered');
        if (!onLogin()) return end('other-sign-in-page');
        try { await page.locator(PASS).first().fill(secret, { timeout: 5000 }); } catch (e) { return end('more-steps-needed'); }
        secret = null;
        passSent = true;
        if (!(await press(NEXT))) return end('more-steps-needed');
      }
    } else if (await seen(USER)) {
      if (!userSent) {
        try { await page.locator(USER).first().fill(P.user, { timeout: 5000 }); } catch (e) { return end('more-steps-needed'); }
        userSent = true;
        await press(NEXT);
      }
    } else if (await seen('#KmsiCheckboxField') || await seen('#KmsiDescription')) {
      await press(NEXT);
    } else if (!tilePicked && await seen('#otherTile')) {
      tilePicked = true;
      const tile = '[data-test-id="' + P.user.toLowerCase().replace(/["\\]/g, '') + '"]';
      await press(await seen(tile) ? tile : '#otherTile');
    }
    await page.waitForTimeout(500);
  }
  return end(first ? 'not-on-login-page' : 'more-steps-needed');
}"""


class Stop(Exception):
    def __init__(self, reason, code=1):
        super().__init__(reason)
        self.reason, self.code = reason, code


def read_account(role, env_name):
    if not os.path.isfile(CONFIG):
        raise Stop('config-missing', 2)
    try:
        with open(CONFIG, 'r', encoding='utf-8-sig') as f:
            config = json.load(f)
        envs = [e for e in config.get('udeConfigs') or [] if isinstance(e, dict)]
    except (ValueError, OSError, AttributeError):
        raise Stop('config-unreadable', 2) from None
    name = env_name or config.get('activeEnv')
    env = next((e for e in envs if e.get('name') == name), None) if name else (envs[0] if envs else None)
    if env is None:
        raise Stop('env-not-found', 2)
    login = env.get('login') or {}
    user, password = login.get(f'{role}User') or '', login.get(f'{role}Password') or ''
    if not user or not password or '<REPLACE' in user or '<REPLACE' in password:
        raise Stop('account-not-configured', 2)
    hosts = {urlsplit(env.get(k) or '').hostname for k in ('foUrl', 'dataverseUrl')} - {None}
    return user, password, sorted(hosts)


def find_cli():
    """Command that starts playwright-cli without cmd.exe, which would change quotes."""
    found, node = shutil.which('playwright-cli'), shutil.which('node')
    if not found or not node:
        raise Stop('cli-not-found', 2)
    folder = os.path.dirname(found)
    for script in (os.path.join(folder, 'node_modules', '@playwright', 'cli', 'playwright-cli.js'),
                   os.path.realpath(found)):
        if script.endswith('.js') and os.path.isfile(script):
            return [node, script]
    raise Stop('cli-not-found', 2)


def serve_once(password):
    """Serve the password to the first request that knows the random path."""
    path = '/' + secrets.token_urlsafe(32)
    body = json.dumps({'p': password}).encode('utf-8')
    state = {'used': False}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if state['used'] or not secrets.compare_digest(self.path.encode(), path.encode()):
                self.send_error(404)
                return
            state['used'] = True
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_port}{path}'


def run(args):
    user, password, home_hosts = read_account(args.role, args.env)
    command = find_cli() + ([f'-s={args.session}'] if args.session else [])
    server, url = serve_once(password)
    try:
        params = {'user': user, 'url': url, 'loginHosts': LOGIN_HOSTS,
                  'homeHosts': home_hosts, 'seconds': args.timeout}
        code = PAGE_CODE.replace('__PARAMS__', json.dumps(params))
        done = subprocess.run(command + ['run-code', code], capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=args.timeout * 3 + 60)
    except subprocess.TimeoutExpired:
        raise Stop('browser-error') from None
    finally:
        server.shutdown()
    # The tool's own output is never passed on; only a known code is.
    output = done.stdout + done.stderr
    if 'is not open' in output:
        raise Stop('browser-not-open', 2)
    for line in output.splitlines():
        line = line.strip().strip('"')
        if line.startswith('signin:'):
            _, result, host = line.split(':', 2)
            if result == 'ok':
                return f'SIGNED_IN role={args.role} host={host}'
            if result == 'already':
                return f'ALREADY_SIGNED_IN host={host}'
            raise Stop(result if result in REASONS else 'browser-error')
    raise Stop('browser-error')


def main():
    parser = argparse.ArgumentParser(description='Sign in on the Microsoft login page of the open browser.')
    parser.add_argument('--role', required=True, choices=['admin', 'test'])
    parser.add_argument('--env', help='environment name (default: activeEnv)')
    parser.add_argument('--session', help='playwright-cli session name (default: the default session)')
    parser.add_argument('--timeout', type=int, default=60, help='seconds to wait for the pages (default 60)')
    args = parser.parse_args()
    try:
        print(run(args))
        return 0
    except Stop as e:
        print(f'FAILED: {e.reason} ({REASONS[e.reason]})')
        return e.code
    except Exception as e:  # a traceback could show the password
        print(f'FAILED: browser-error ({type(e).__name__})')
        return 1


if __name__ == '__main__':
    sys.exit(main())
