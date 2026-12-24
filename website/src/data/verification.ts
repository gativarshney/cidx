// Numbers copied from docs/verification.md in this repository, which records
// the commands that produced them. Do not edit a value here without changing
// that file first: the site only repeats what the record states. Each group
// carries the date its section of the record was measured.

export const SOURCE = 'docs/verification.md';

/** Tokens are estimates everywhere on this site: characters divided by 4. */
export const TOKEN_NOTE = 'Tokens are estimated as characters / 4.';

export const django = {
	machine: 'one Windows 11 laptop, Python 3.13.7',
	repository: 'django/django',
	commit: '2b30f6255b5ef84afbd827993643d52ef2c0963a',
	files: 3043,
	symbols: 76166,
	refs: 206801,
};

export const indexing = {
	measured: '2026-09-16',
	coldWarmCacheSeconds: 30.5, // `cidx index`, empty cache, warm OS file cache
	coldColdCacheSeconds: [67.8, 97.2], // same, cold OS file cache (two runs)
	reindexSeconds: [28.6, 49.5], // `cidx index` again over the populated index (range of three runs)
	serveFromEmptySeconds: 123, // `cidx serve` from an empty cache until every file is present
	checkSeconds: [23.7, 58.6, 58.8],
};

export const saves = {
	measured: '2026-09-16',
	isolatedSeconds: 0.33,
	backToBackP50Seconds: 1.77, // 10 back-to-back saves through the real watcher
	backToBackP95Seconds: 1.82,
	resolveSeconds: [1.4, 1.6], // the whole-index reference resolution after each save
};

export const TARGET_QUERY_MS = 50;

/** p95 over 60 samples each, library path. */
export const queries = [
	{ name: 'outline_file', p95: 0.3, measured: '2026-09-16' },
	{ name: 'find_references', p95: 37.8, measured: '2026-12-23' },
	{ name: 'find_definition', p95: 41.8, measured: '2026-12-23' },
	{ name: 'repo_map', p95: 134.7, measured: '2026-09-16' },
	{ name: 'search_symbols', p95: 136.0, measured: '2026-12-23' },
];

/** Reading a definition: the cited line span against the whole file. */
export const spans = {
	measured: '2026-12-23',
	definitions: 11868, // Django's non-test Python functions, methods, and classes
	spanMedianTokens: 72,
	fileMedianTokens: 4168,
	example: {
		name: 'Model.save',
		path: 'django/db/models/base.py',
		start: 847,
		end: 915,
		fileLines: 2592,
		spanTokens: 680,
		fileTokens: 25000,
	},
};

/** The same question asked with ripgrep 14.1.1 and with cidx. Output size only. */
export const comparison = {
	measured: '2026-10-10',
	rows: [
		{
			question: 'Where is Model.save defined?',
			kind: 'a common name',
			grep: { command: 'rg -n -w save .', lines: 1899, tokens: 39445 },
			cidx: { command: 'cidx query Model.save', lines: 1, tokens: 36 },
		},
		{
			question: 'Who uses get_object_or_404?',
			kind: 'a unique name',
			grep: { command: 'rg -n -w get_object_or_404 .', lines: 59, tokens: 1429 },
			cidx: { command: 'cidx query get_object_or_404 --references', lines: 15, tokens: 411 },
		},
	],
	// a definition that is an assignment, which a def/class search cannot see
	assignment: {
		name: 'reverse_lazy',
		grepCommand: 'rg -n "^\\s*(def|class) reverse_lazy\\b" .',
		grepLines: 0,
		cidxRow: 'reverse_lazy  const  django/urls/base.py:111',
	},
	// where grep is the better tool
	grepWins: { name: 'get_user_model', defSearchTokens: 15 },
	// method calls: cidx matches by name and says so
	methodCalls: { name: 'Model.save', nameMatches: 959, resolved: 0 },
	// one run of each over the repository; cidx includes Python startup
	speed: { rgMs: 219, cidxMs: 266 },
};

/** `total_matches` before 0.1.0a3 (the fetched page) and now (the true count). */
export const totals = {
	measured: '2026-12-23',
	rows: [
		{ call: 'find_references("Model.save")', before: 200, now: 959 },
		{ call: 'find_definition("get")', before: 50, now: 54 },
		{ call: 'search_symbols("get")', before: 469, now: 4338 },
		{ call: 'repo_map()', before: 50, now: 3043 },
	],
};

/** Names and paths written the way agents write them, sent to the real server. */
export const inputs = { measured: '2026-12-23', calls: 24, failedBefore: 14, failedNow: 0 };

export const tests = { count: 314, measured: '2026-12-23' };

export const claudeCode = { version: '2.1.355', os: 'Windows', measured: '2026-12-23' };
