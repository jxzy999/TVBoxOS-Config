// Parse the reviewed offline snapshot. Untrusted source is data, never a Node module.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const {inflateSync} = require('node:zlib');
const {parse} = require('internal/deps/acorn/acorn/dist/acorn');

const SNAPSHOT = 'd58aeb09e9a0458a0898910cc393c0794c85f81ea9570d65b48b8ef107e71283';
const LIMIT = 2 * 1024 * 1024;
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

function source(base, folder, digest) {
    if (!/^[a-f0-9]{64}$/.test(digest)) throw Error('Invalid digest');
    const file = path.join(base, folder, digest);
    if (fs.statSync(file).size > LIMIT) throw Error('Oversize script');
    const bytes = fs.readFileSync(file);
    if (sha(bytes) !== digest) throw Error('Digest mismatch');
    return bytes;
}

function property(object, key) {
    if (object?.type !== 'ObjectExpression' ||
        object.properties.some(p => p.computed || p.type !== 'Property')) return;
    const match = object.properties.filter(p => (p.key.name ?? p.key.value) === key);
    if (match.length === 1 && match[0].kind === 'init') return match[0].value;
}

function literal(node) {
    if (node?.type === 'Literal' && typeof node.value === 'string') return node.value;
}

function binding(body, name) {
    const items = body.filter(s => s.type === 'VariableDeclaration')
        .flatMap(s => s.declarations).filter(d => d.id.name === name);
    return items.length === 1 ? items[0].init : undefined;
}

function pairs(names, ids) {
    if (!names?.length || names.length !== ids?.length ||
        [...names, ...ids].some(v => !v?.trim()) || new Set(ids).size !== ids.length) return 0;
    return ids.length;
}

function ruleCount(body) {
    const rule = binding(body, 'rule');
    const fields = key => literal(property(rule, key))?.split('&').map(v => v.trim());
    return pairs(fields('class_name'), fields('class_url'));
}

// This snapshot's standalone JS returns JSON.stringify({class: classes}) from home().
function homeCount(body) {
    const fn = body.find(n => n.type === 'FunctionDeclaration' && n.id.name === 'home');
    const statements = fn?.body.body;
    const call = statements?.find(n => n.type === 'ReturnStatement')?.argument;
    if (call?.type !== 'CallExpression' || call.callee.object?.name !== 'JSON' ||
        call.callee.property?.name !== 'stringify') return 0;
    const ref = property(call.arguments[0], 'class');
    if (ref?.type !== 'Identifier') return 0;
    const list = binding(statements, ref.name);
    if (list?.type !== 'ArrayExpression') return 0;
    const column = key => list.elements.map(obj => literal(property(obj, key)));
    return pairs(column('type_name'), column('type_id'));
}

function count(bytes, kind) {
    let status = kind === 'home' ? 'STATIC_HOME' : 'STATIC_RULE';
    try {
        if (kind === 'zlib') {
            const b64 = bytes.toString('utf8').trim();
            if (!/^[A-Za-z0-9+/]+={0,2}$/.test(b64)) throw Error('Invalid packed rule');
            bytes = inflateSync(Buffer.from(b64, 'base64'), {maxOutputLength: LIMIT});
            status = 'STATIC_RULE_ZLIB';
        }
        const text = new TextDecoder('utf8', {fatal: true}).decode(bytes);
        const {body} = parse(text, {ecmaVersion: 'latest', sourceType: 'module'});
        const groups = kind === 'home' ? homeCount(body) : ruleCount(body);
        return {status: groups ? status : 'NO_STATIC_MENU', groups};
    } catch {
        return {status: 'RULE_AST_ERROR', groups: 0};
    }
}

function run(base) {
    const rows = JSON.parse(fs.readFileSync(path.join(base, 'static.json'), 'utf8'));
    if (!Array.isArray(rows) || rows.some(r =>
        typeof r.id !== 'string' || !/^L[0-9]{2}-S[0-9]{3}$/.test(r.id) ||
        typeof r.digest !== 'string' || !['js', 'py'].includes(r.lang) ||
        (r.rule?.digest != null && typeof r.rule.digest !== 'string'))) throw Error('Invalid row');
    const manifest = rows.map(r => [r.id, r.digest, r.lang, r.rule?.digest ?? r.rule?.status ?? '-']
        .join(' ')).sort().join('\n');
    if (sha(manifest) !== SNAPSHOT) throw Error('Snapshot needs review');
    return rows.map(({id, digest, lang, rule}) => {
        const entry = source(base, 'deps', digest);
        let result;
        if (lang === 'py') result = {status: 'PYTHON_SKIPPED', groups: 0};
        else if (!rule) result = count(entry, 'home');
        else if (!rule.digest) result = {status: 'RULE_AST_ERROR', groups: 0};
        else result = count(source(base, 'checked', rule.digest), id === 'L13-S108' ? 'zlib' : 'rule');
        return {id, digest, ...result};
    });
}

if (require.main === module) {
    try {
        const rows = run(process.argv[2]);
        process.stdout.write(rows.map(r => JSON.stringify(r)).join('\n') + '\n');
    } catch {
        console.error('Check offline directory, reviewed snapshot and file hashes.');
        process.exitCode = 1;
    }
}
module.exports = {count, run};
