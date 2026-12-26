// Parse only. The untrusted input is stdin text, never required or evaluated.
'use strict';
const {parse} = require('internal/deps/acorn/acorn/dist/acorn');
const input = require('node:fs').readFileSync(0, 'utf8');
const result = {imports:[], exports:[], functions:[]};
try {
    const {body} = parse(input, {ecmaVersion:'latest', sourceType:'module'});
    for (const node of body) {
        if (node.type === 'ImportDeclaration' || node.type.startsWith('Export') && node.source) {
            result.imports.push(node.source.value);
        }
        if (node.type === 'ExportDefaultDeclaration' && node.declaration.type === 'ObjectExpression') {
            for (const prop of node.declaration.properties) {
                if (prop.key && prop.key.name) result.exports.push(prop.key.name);
            }
        }
        if (node.type === 'FunctionDeclaration') result.functions.push(node.id.name);
    }
    process.stdout.write(JSON.stringify(result));
} catch {
    process.stdout.write(JSON.stringify({error:'AST_ERROR'}));
}
