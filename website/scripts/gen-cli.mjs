// Writes src/data/cli.json from the real `cidx --help` output, so the CLI
// reference on the site cannot drift from the code. CI runs this and fails
// if the committed file differs (.github/workflows/website.yml).
//
// Usage: node scripts/gen-cli.mjs [--cidx <cidx executable>]

import { spawnSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const at = process.argv.indexOf('--cidx');
const cidx = at === -1 ? 'cidx' : process.argv[at + 1];

function help(argv) {
	// argparse wraps to the terminal width; pin it so the output is stable
	const result = spawnSync(cidx, [...argv, '--help'], {
		encoding: 'utf8',
		env: { ...process.env, COLUMNS: '80', NO_COLOR: '1' },
	});
	if (result.status !== 0) throw new Error(`cidx ${argv.join(' ')} --help failed: ${result.stderr}`);
	return result.stdout.replace(/\r\n/g, '\n').trimEnd();
}

const top = help([]);
const listed = top.match(/\{([a-z,]+)\}/);
if (!listed) throw new Error('could not find the subcommand list in `cidx --help`');

const commands = listed[1].split(',').map((name) => {
	const text = help([name]);
	const summary = top.match(new RegExp(`^ {4}${name} +(.+(?:\\n {20,}.+)*)`, 'm'));
	return {
		name,
		summary: summary ? summary[1].replace(/\s+/g, ' ') : '',
		help: text,
	};
});

const out = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src', 'data', 'cli.json');
writeFileSync(out, JSON.stringify({ help: top, commands }, null, '\t') + '\n');
console.log(`wrote ${commands.length} commands: ${commands.map((command) => command.name).join(', ')}`);
