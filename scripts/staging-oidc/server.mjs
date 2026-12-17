// Loopback-only OIDC fixture for automated TLS staging. Never deploy this server.
import { createServer } from 'node:https';
import { createHash, generateKeyPairSync, randomBytes, timingSafeEqual } from 'node:crypto';
import { readFileSync } from 'node:fs';
import Provider from 'oidc-provider';

const { STAGE_ISSUER: issuer, STAGE_CALLBACK: callback, STAGE_CLIENT_SECRET: secret,
  STAGE_PASSWORD: password, STAGE_MEMBER_PASSWORD: memberPassword, STAGE_CERT: cert, STAGE_KEY: key } = process.env;
if (!issuer || !callback || !secret || !password || !memberPassword || !cert || !key) throw Error('Missing staging configuration');
const url = new URL(issuer);
if (url.protocol !== 'https:' || url.hostname !== '127.0.0.1') throw Error('Loopback HTTPS required');
const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
const jwk = { ...privateKey.export({ format: 'jwk' }), kid: 'staging', use: 'sig', alg: 'RS256' };
const provider = new Provider(issuer, {
  clients: [{ client_id: 'myhelper-staging', client_secret: secret, redirect_uris: [callback],
    response_types: ['code'], grant_types: ['authorization_code'], token_endpoint_auth_method: 'client_secret_basic' }],
  jwks: { keys: [jwk] }, cookies: { keys: [randomBytes(32).toString('base64url')] },
  features: { devInteractions: { enabled: false } }, pkce: { required: () => true },
  findAccount: async (_ctx, sub) => ['staging-user', 'staging-member'].includes(sub) ? {
    accountId: sub, claims: async () => ({ sub }),
  } : undefined,
});
const oidc = provider.callback();
const interactions = new Map();
const equal = (a, b) => timingSafeEqual(createHash('sha256').update(a || '').digest(),
  createHash('sha256').update(b || '').digest());

function reply(res, status, body) {
  res.writeHead(status, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
    'content-security-policy': "default-src 'none'; form-action 'self'; frame-ancestors 'none'", 'referrer-policy': 'no-referrer' });
  res.end(body);
}
async function handle(req, res) {
  const path = new URL(req.url, issuer).pathname;
  const match = /^\/interaction\/([A-Za-z0-9_-]+)$/.exec(path);
  if (!match) return oidc(req, res);
  const details = await provider.interactionDetails(req, res);
  if (details.uid !== match[1]) return reply(res, 400, 'Invalid interaction');
  const { uid, prompt, params, session, grantId } = details;
  if (req.method === 'GET') {
    for (const [id, item] of interactions) if (item.expires < Date.now()) interactions.delete(id);
    const csrf = randomBytes(32).toString('base64url');
    interactions.set(uid, { csrf, expires: Date.now() + 300000 });
    const fields = prompt.name === 'login' ? '<input name="username"><input type="password" name="password">' : '';
    return reply(res, 200, `<form method="post" action="/interaction/${uid}"><input type="hidden" name="csrf" value="${csrf}">${fields}<button>Continue</button></form>`);
  }
  if (req.method !== 'POST' || req.headers.origin !== issuer) return reply(res, 403, 'Invalid origin');
  let body = '';
  for await (const chunk of req) {
    body += chunk.toString();
    if (body.length > 4096) return reply(res, 413, 'Request too large');
  }
  const form = new URLSearchParams(body);
  const entry = interactions.get(uid);
  if (!entry || entry.expires < Date.now() || !equal(form.get('csrf'), entry.csrf)) return reply(res, 403, 'Invalid form');
  interactions.delete(uid);
  if (prompt.name === 'login') {
    const username = form.get('username');
    const valid = (equal(username, 'staging-user') && equal(form.get('password'), password)) ||
      (equal(username, 'staging-member') && equal(form.get('password'), memberPassword));
    if (!valid) return reply(res, 401, 'Invalid credentials');
    return provider.interactionFinished(req, res, { login: { accountId: username } }, { mergeWithLastSubmission: false });
  }
  if (prompt.name === 'consent') {
    const grant = grantId ? await provider.Grant.find(grantId) : new provider.Grant({ accountId: session.accountId, clientId: params.client_id });
    if (prompt.details.missingOIDCScope) grant.addOIDCScope(prompt.details.missingOIDCScope.join(' '));
    if (prompt.details.missingOIDCClaims) grant.addOIDCClaims(prompt.details.missingOIDCClaims);
    return provider.interactionFinished(req, res, { consent: { grantId: await grant.save() } }, { mergeWithLastSubmission: true });
  }
  return reply(res, 400, 'Unsupported interaction');
}
createServer({ cert: readFileSync(cert), key: readFileSync(key) }, (req, res) => {
  Promise.resolve(handle(req, res)).catch(() => { if (!res.headersSent) reply(res, 400, 'Interaction failed'); else res.end(); });
}).listen(Number(url.port), '127.0.0.1');
