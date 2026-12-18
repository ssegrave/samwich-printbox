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

export interface UploadForm {
	url: string;
	fields: Record<string, string>;
	key: string;
	maxBytes: number;
}

/** Send the file straight to S3 with the one-time form; onProgress gets 0..1. */
export function sendToS3(form: UploadForm, file: File, onProgress: (p: number) => void): Promise<void> {
	return new Promise((resolve, reject) => {
		const data = new FormData();
		for (const [k, v] of Object.entries(form.fields)) data.append(k, v);
		data.append('file', file); // must be last
		const xhr = new XMLHttpRequest(); // (fetch can't report upload progress)
		xhr.open('POST', form.url);
		xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
		xhr.onload = () =>
			xhr.status >= 200 && xhr.status < 300
				? resolve()
				: reject(new Error(`Upload failed (${xhr.status}). ${/<Message>(.*?)<\/Message>/.exec(xhr.responseText)?.[1] ?? ''}`));
		xhr.onerror = () => reject(new Error('Upload failed: network error.'));
		xhr.send(data);
	});
}

/** Stage 9.2: is the caller's current network allowed to reach the P1S? */
export interface Network {
	ip: string;
	allowed: boolean;
	allowedUntil: string | null;
	mine: { ip: string; expires: string | null } | null;
	days: number;
	host: string;
}

export const api = {
	network: () => call<Network>('GET', '/network'),
	allowNetwork: () => call<Network>('POST', '/network'),
	uploadForm: (filename: string, size: number) => call<UploadForm>('POST', '/uploads', { filename, size }),
	myUploads: () => call<{ jobs: Job[] }>('GET', '/uploads'),
	me: () => call<Me>('GET', '/me'),
	jobs: (status: Status) => call<{ jobs: Job[]; more: boolean }>('GET', `/jobs?status=${status}`),
	setStatus: (id: string, to: Status, from: Status) =>
		call<{ status: Status }>('POST', `/jobs/${id}/status`, { status: to, from }),
	download: (id: string) => call<Download>('POST', `/jobs/${id}/download`),
};
