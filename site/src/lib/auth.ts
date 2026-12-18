// Sign-in for samwichshop.com with Cognito managed login (docs/CLOUD.md stage 6).
//
// Flow ("authorization code + PKCE", the standard for browser apps):
// 1. signIn(): make a random one-time secret (the "verifier"), send its hash to the Cognito login page.
// 2. After password (+ MFA), Cognito sends the browser back to /auth/callback/?code=...
// 3. handleCallback(): swap that code + the original verifier for tokens. Only the browser that
//    started the sign-in knows the verifier, so a stolen code is useless.
// Tokens: id token = who you are (email, name, groups); access token = what the API (stage 7) and
// Cognito's account functions accept; refresh token = gets new ones for up to 7 days.
//
// Nothing here is secret: the client id and domain are public by design. The real protection is
// the API checking the token's signature and group (stage 7), never these pages.

export const AUTH_DOMAIN = 'https://auth.samwichshop.com';
export const CLIENT_ID = '5dua9cdgqdasgr7gdpkm65u1ae';
export const REGION = 'us-east-1';
const SCOPES = 'openid email profile aws.cognito.signin.user.admin';

const TOKENS_KEY = 'samwich.auth.tokens';
const PENDING_KEY = 'samwich.auth.pending';

interface Tokens {
	id_token: string;
	access_token: string;
	refresh_token?: string;
	expires_at: number; // ms since epoch
}

export interface User {
	email: string;
	name: string;
	groups: string[];
	isAdmin: boolean;
	signedInAt: Date | null; // when this sign-in started (password + MFA), not the last token refresh
}

const redirectUri = () => `${location.origin}/auth/callback/`;
const logoutUri = () => `${location.origin}/`;

function b64url(bytes: Uint8Array): string {
	let s = '';
	bytes.forEach((b) => (s += String.fromCharCode(b)));
	return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomString(): string {
	return b64url(crypto.getRandomValues(new Uint8Array(32)));
}

function decodeJwt(token: string): Record<string, unknown> {
	const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
	const bin = atob(part.padEnd(part.length + ((4 - (part.length % 4)) % 4), '='));
	const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
	return JSON.parse(new TextDecoder().decode(bytes));
}

/** Go to the Cognito sign-in page; come back to `returnTo` afterwards. */
export async function signIn(returnTo = location.pathname): Promise<void> {
	const verifier = randomString();
	const state = randomString();
	const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
	sessionStorage.setItem(PENDING_KEY, JSON.stringify({ verifier, state, returnTo }));
	const q = new URLSearchParams({
		client_id: CLIENT_ID,
		response_type: 'code',
		scope: SCOPES,
		redirect_uri: redirectUri(),
		state,
		code_challenge: b64url(new Uint8Array(hash)),
		code_challenge_method: 'S256',
	});
	location.assign(`${AUTH_DOMAIN}/oauth2/authorize?${q}`);
}

async function tokenRequest(body: Record<string, string>): Promise<Tokens> {
	const res = await fetch(`${AUTH_DOMAIN}/oauth2/token`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
		body: new URLSearchParams({ client_id: CLIENT_ID, ...body }),
	});
	if (!res.ok) throw new Error(`Sign-in failed (${res.status}): ${await res.text()}`);
	const t = await res.json();
	return {
		id_token: t.id_token,
		access_token: t.access_token,
		refresh_token: t.refresh_token ?? body.refresh_token,
		expires_at: Date.now() + (t.expires_in - 60) * 1000, // refresh a minute early
	};
}

/** On /auth/callback/: finish sign-in. Returns where to go next. */
export async function handleCallback(): Promise<string> {
	const params = new URLSearchParams(location.search);
	const error = params.get('error_description') || params.get('error');
	if (error) throw new Error(error);
	const pending = JSON.parse(sessionStorage.getItem(PENDING_KEY) || 'null');
	sessionStorage.removeItem(PENDING_KEY);
	if (!pending || params.get('state') !== pending.state) {
		throw new Error('This sign-in link was not started here (or it was already used). Please sign in again.');
	}
	const tokens = await tokenRequest({
		grant_type: 'authorization_code',
		code: params.get('code') || '',
		redirect_uri: redirectUri(),
		code_verifier: pending.verifier,
	});
	localStorage.setItem(TOKENS_KEY, JSON.stringify(tokens));
	// Only same-site paths, so the callback can't be used to bounce someone to another site.
	return typeof pending.returnTo === 'string' && pending.returnTo.startsWith('/') && !pending.returnTo.startsWith('//')
		? pending.returnTo
		: '/admin/';
}

/** Current tokens, refreshed if they have expired; null if signed out. */
async function getTokens(): Promise<Tokens | null> {
	const saved: Tokens | null = JSON.parse(localStorage.getItem(TOKENS_KEY) || 'null');
	if (!saved) return null;
	if (Date.now() < saved.expires_at) return saved;
	if (!saved.refresh_token) return clear();
	try {
		const fresh = await tokenRequest({ grant_type: 'refresh_token', refresh_token: saved.refresh_token });
		localStorage.setItem(TOKENS_KEY, JSON.stringify(fresh));
		return fresh;
	} catch {
		return clear(); // refresh token expired or revoked: sign in again
	}
}

function clear(): null {
	localStorage.removeItem(TOKENS_KEY);
	return null;
}

export async function getUser(): Promise<User | null> {
	const t = await getTokens();
	if (!t) return null;
	const c = decodeJwt(t.id_token);
	const groups = (c['cognito:groups'] as string[] | undefined) ?? [];
	return {
		email: String(c.email ?? ''),
		name: String(c.given_name ?? c.email ?? ''),
		groups,
		isAdmin: groups.includes('admins'),
		signedInAt: typeof c.auth_time === 'number' ? new Date(c.auth_time * 1000) : null,
	};
}

/** Get fresh tokens now (e.g. after changing your name, so the id token shows it). */
export async function refreshSession(): Promise<void> {
	const saved: Tokens | null = JSON.parse(localStorage.getItem(TOKENS_KEY) || 'null');
	if (!saved?.refresh_token) return;
	const fresh = await tokenRequest({ grant_type: 'refresh_token', refresh_token: saved.refresh_token });
	localStorage.setItem(TOKENS_KEY, JSON.stringify(fresh));
}

export async function getAccessToken(): Promise<string | null> {
	return (await getTokens())?.access_token ?? null;
}

/** Sign out here and at Cognito (so the next sign-in asks for the password again). */
export async function signOut(): Promise<void> {
	const saved: Tokens | null = JSON.parse(localStorage.getItem(TOKENS_KEY) || 'null');
	clear();
	if (saved?.refresh_token) {
		// Revoke the refresh token so it can't be used even if it was copied somewhere.
		await fetch(`${AUTH_DOMAIN}/oauth2/revoke`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
			body: new URLSearchParams({ token: saved.refresh_token, client_id: CLIENT_ID }),
		}).catch(() => undefined);
	}
	const q = new URLSearchParams({ client_id: CLIENT_ID, logout_uri: logoutUri() });
	location.assign(`${AUTH_DOMAIN}/logout?${q}`);
}

/** Call a Cognito account function as the signed-in user (needs the access token). */
export async function cognitoCall<T = Record<string, unknown>>(action: string, body: Record<string, unknown>): Promise<T> {
	const res = await fetch(`https://cognito-idp.${REGION}.amazonaws.com/`, {
		method: 'POST',
		headers: {
			'Content-Type': 'application/x-amz-json-1.1',
			'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}`,
		},
		body: JSON.stringify(body),
	});
	const data = await res.json().catch(() => ({}));
	if (!res.ok) throw new Error(data.message || data.__type || `${action} failed (${res.status})`);
	return data as T;
}
