// Calls to the jobs API at api.samwichshop.com (docs/CLOUD.md stage 7), signed in as the current user.
import { getAccessToken, signIn } from './auth';

export const API_URL = 'https://api.samwichshop.com';

export type Status = 'new' | 'approved' | 'printing' | 'done' | 'failed' | 'rejected' | 'invalid';

export interface Filament {
	color?: string;
	type?: string;
	used_g?: number;
	slot?: number;
}

export interface Job {
	jobId: string;
	status: Status;
	createdAt: string;
	updatedAt?: string;
	name?: string;
	title?: string;
	originalFilename?: string;
	sender?: string;
	source?: string;
	printerModel?: string;
	printerVariant?: string;
	slicer?: string;
	plateCount?: number;
	printTime?: string;
	weightG?: number;
	materials?: string[];
	plates?: { index: number; filaments?: Filament[] }[];
	reasons?: string[];
	thumbnailUrl?: string | null;
}

export interface Me {
	username: string;
	groups: string[];
	isAdmin: boolean;
	mfa: boolean;
}

export interface Download {
	url: string;
	filename?: string;
	printerModel?: string;
	slicer?: string;
	name?: string;
	expiresIn: number;
}

// Same rules as the API (services/api/app.py MOVES); the API has the final say.
export const MOVES: Record<Status, Status[]> = {
	new: ['approved', 'rejected'],
	approved: ['printing', 'rejected', 'new'],
	printing: ['done', 'failed'],
	failed: ['approved', 'rejected'],
	rejected: ['new'],
	done: [],
	invalid: [],
};

export class ApiError extends Error {
	constructor(
		public status: number,
		message: string,
	) {
		super(message);
	}
}

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
	const token = await getAccessToken();
	if (!token) {
		await signIn();
		throw new ApiError(401, 'Signing in again...');
	}
	const res = await fetch(`${API_URL}${path}`, {
		method,
		headers: {
			Authorization: `Bearer ${token}`,
			...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
		},
		body: body !== undefined ? JSON.stringify(body) : undefined,
	});
	const data = await res.json().catch(() => ({}));
	if (res.status === 401) {
		await signIn();
		throw new ApiError(401, 'Your sign-in expired. Signing in again...');
	}
	if (!res.ok) throw new ApiError(res.status, data.message || `Request failed (${res.status})`);
	return data as T;
}

export const api = {
	me: () => call<Me>('GET', '/me'),
	jobs: (status: Status) => call<{ jobs: Job[]; more: boolean }>('GET', `/jobs?status=${status}`),
	setStatus: (id: string, to: Status, from: Status) =>
		call<{ status: Status }>('POST', `/jobs/${id}/status`, { status: to, from }),
	download: (id: string) => call<Download>('POST', `/jobs/${id}/download`),
};
